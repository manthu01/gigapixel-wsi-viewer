"""API views.

Phase 2: metadata + a **naive** tile server — a Django view opens the file and
returns it, with a DB query per tile. SPEC.md 5.3 calls this out as the starting
point of a three-step progression (cached metadata, then nginx X-Accel-Redirect)
that Phase 6 benchmarks. Do not optimise it here; the progression is the point.
"""
from __future__ import annotations

import uuid
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.db.models import Q
from django.http import FileResponse, HttpResponse
from rest_framework import generics, mixins, status, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from .ingest.thumbnail import STORED_MAX_DIM, resize_jpeg
from .middleware import visitor_sid
from .models import Annotation, Slide
from .serializers import (
    AnnotationSerializer,
    SlideSerializer,
    SlideUploadSerializer,
)
from .storage import get_storage
from .tasks import ingest_slide
from .throttles import AnnotationCreateThrottle, AnnotationEditThrottle
from . import tileserve

DEMO_UPLOADS_DISABLED = (
    "Uploads are disabled in the public demo — run locally to ingest your own slides"
)
DEMO_SLIDES_READ_ONLY = "Demo slides can't be deleted or re-ingested in the public demo"
DEMO_ANNOTATION_READ_ONLY = "Seeded annotations are read-only in the public demo"


# --------------------------------------------------------------------------
# Health
# --------------------------------------------------------------------------
def _check_database() -> tuple[bool, str]:
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        return True, "ok"
    except Exception as exc:  # pragma: no cover - failure path
        return False, f"{type(exc).__name__}: {exc}"


def _check_redis() -> tuple[bool, str]:
    try:
        cache.set("healthcheck", "1", timeout=5)
        return (cache.get("healthcheck") == "1"), "ok"
    except Exception as exc:  # pragma: no cover - failure path
        return False, f"{type(exc).__name__}: {exc}"


def _check_libvips() -> tuple[bool, str]:
    try:
        import pyvips

        version = f"{pyvips.version(0)}.{pyvips.version(1)}.{pyvips.version(2)}"
        return True, f"libvips {version}"
    except Exception as exc:  # pragma: no cover - failure path
        return False, f"{type(exc).__name__}: {exc}"


def _check_openslide() -> tuple[bool, str]:
    try:
        import openslide

        return True, openslide.__library_version__
    except Exception as exc:  # pragma: no cover - failure path
        return False, f"{type(exc).__name__}: {exc}"


@api_view(["GET"])
def health(request):
    checks = {
        "database": _check_database(),
        "redis": _check_redis(),
        "libvips": _check_libvips(),
        "openslide": _check_openslide(),
    }
    healthy = all(ok for ok, _ in checks.values())
    body = {
        "status": "ok" if healthy else "degraded",
        "checks": {
            name: {"ok": ok, "detail": detail}
            for name, (ok, detail) in checks.items()
        },
    }
    return Response(body, status=200 if healthy else 503)


@api_view(["GET"])
def app_config(request):
    """GET /api/config/ — what the frontend needs to know before rendering.

    In DEMO_MODE this also issues the visitor's ``wsi_sid`` cookie, so it is in
    place before the first annotation write.
    """
    visitor_sid(request)
    demo = settings.DEMO_MODE
    return Response(
        {
            "demoMode": demo,
            "sourceUrl": settings.DEMO_SOURCE_URL,
            "annotationCap": settings.DEMO_ANNOTATION_CAP if demo else None,
            "uploadsDisabledMessage": DEMO_UPLOADS_DISABLED if demo else None,
        }
    )


# --------------------------------------------------------------------------
# Slides
# --------------------------------------------------------------------------
class SlideViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    queryset = Slide.objects.all()
    serializer_class = SlideSerializer
    parser_classes = [MultiPartParser, FormParser]

    def create(self, request, *args, **kwargs):
        """Upload a slide. The file is streamed to disk, a `pending` row is
        created, and ingestion is dispatched to the Celery `ingest` queue.
        Returns 202 with the slide; progress arrives over the status WebSocket.
        """
        # Checked before request.data is touched, so a refused upload body is
        # never parsed or written anywhere.
        if settings.DEMO_MODE:
            raise PermissionDenied(DEMO_UPLOADS_DISABLED)
        form = SlideUploadSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        upload = form.validated_data["file"]

        slide_id = uuid.uuid4()
        dest_dir = Path(settings.UPLOAD_ROOT) / str(slide_id)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / Path(upload.name).name
        with dest.open("wb") as fh:
            for chunk in upload.chunks():
                fh.write(chunk)

        slide = Slide.objects.create(
            id=slide_id,
            name=form.validated_data.get("name") or Path(upload.name).stem,
            source_path=str(dest),
            tile_size=form.validated_data["tile_size"],
            overlap=form.validated_data["overlap"],
            tile_format="jpeg",
            backend=form.validated_data["backend"],
            status=Slide.Status.PENDING,
        )
        task = ingest_slide.delay(str(slide.id))
        Slide.objects.filter(pk=slide.id).update(task_id=task.id)
        slide.task_id = task.id

        return Response(
            SlideSerializer(slide).data, status=status.HTTP_202_ACCEPTED
        )

    @staticmethod
    def _reingest(slide: Slide):
        # Drop any cached "ready" metadata before the row leaves that state.
        tileserve.invalidate(slide.id)
        task = ingest_slide.delay(str(slide.id))
        Slide.objects.filter(pk=slide.id).update(
            task_id=task.id, status=Slide.Status.PENDING, error=""
        )

    @action(detail=True, methods=["post"])
    def retry(self, request, *args, **kwargs):
        """POST /api/slides/{id}/retry/ — re-dispatch a failed ingest."""
        if settings.DEMO_MODE:
            raise PermissionDenied(DEMO_SLIDES_READ_ONLY)
        slide = self.get_object()
        if slide.status == Slide.Status.PROCESSING:
            return Response(
                {"detail": "already processing"}, status=status.HTTP_409_CONFLICT
            )
        self._reingest(slide)
        slide.refresh_from_db()
        return Response(SlideSerializer(slide).data, status=status.HTTP_202_ACCEPTED)

    def destroy(self, request, *args, **kwargs):
        if settings.DEMO_MODE:
            raise PermissionDenied(DEMO_SLIDES_READ_ONLY)
        return super().destroy(request, *args, **kwargs)

    def perform_destroy(self, instance: Slide) -> None:
        # Drop the pyramid and the original upload from disk with the row.
        tileserve.invalidate(instance.id)
        get_storage().discard(instance.id)
        upload_dir = Path(settings.UPLOAD_ROOT) / str(instance.id)
        if upload_dir.exists():
            import shutil

            shutil.rmtree(upload_dir, ignore_errors=True)
        instance.delete()


# --------------------------------------------------------------------------
# Binary: dzi descriptor, tiles, thumbnail
# --------------------------------------------------------------------------
_NO_STORE = "no-store"
_IMMUTABLE = "public, max-age=31536000, immutable"


def _ready_slide(slide_id: str) -> Slide | None:
    # Naive: one DB round-trip per request. Phase 6 caches this in Redis.
    return Slide.objects.filter(pk=slide_id, status=Slide.Status.READY).first()


def _fast_404() -> HttpResponse:
    # SPEC.md 5.3: the viewer legitimately requests tiles that do not exist
    # (grid edges, level races). Return an empty body, cheaply, and do not let
    # this become an exception/logging hot path.
    resp = HttpResponse(status=404)
    resp["Cache-Control"] = _NO_STORE
    return resp


def slide_dzi(request, slide_id):
    slide = _ready_slide(slide_id)
    if slide is None:
        return _fast_404()
    path = Path(slide.tile_root) / "slide.dzi"
    if not path.is_file():
        return _fast_404()
    resp = FileResponse(path.open("rb"), content_type="application/xml")
    resp["Cache-Control"] = "public, max-age=300"
    return resp


def tile(request, slide_id, level: int, col: int, row: int):
    """A tile. Which of the three SPEC.md 5.3 implementations serves it is
    ``settings.TILE_SERVING`` by default; the Phase 6 benchmark harness picks
    per request with ``?impl=naive|cached|xaccel``."""
    impl = request.GET.get("impl") or settings.TILE_SERVING
    if impl not in tileserve.VALID_IMPLS:
        impl = "xaccel"
    return tileserve.serve_tile(request, str(slide_id), level, col, row, impl)


def thumbnail(request, slide_id):
    slide = _ready_slide(slide_id)
    if slide is None:
        return _fast_404()

    path = Path(slide.tile_root) / "thumbnail.jpg"
    if not path.is_file():
        return _fast_404()

    try:
        max_dim = int(request.GET.get("max", STORED_MAX_DIM))
    except ValueError:
        max_dim = STORED_MAX_DIM
    max_dim = max(16, min(max_dim, STORED_MAX_DIM))

    if max_dim >= STORED_MAX_DIM:
        resp = FileResponse(path.open("rb"), content_type="image/jpeg")
        resp["Cache-Control"] = _IMMUTABLE
        return resp

    key = f"thumb:{slide.id}:{max_dim}"
    body = cache.get(key)
    if body is None:
        body = resize_jpeg(path.read_bytes(), max_dim)
        cache.set(key, body, timeout=3600)
    resp = HttpResponse(body, content_type="image/jpeg")
    resp["Cache-Control"] = _IMMUTABLE
    return resp


# --------------------------------------------------------------------------
# Annotations (SPEC.md 5.2) — geometry is always level-0 image coordinates
# --------------------------------------------------------------------------
def _visible_annotations(request):
    """Every annotation outside DEMO_MODE; in it, the seeded ones (no owner)
    plus the requesting visitor's own."""
    qs = Annotation.objects.all()
    sid = visitor_sid(request)
    if sid is not None:
        qs = qs.filter(Q(owner_sid__isnull=True) | Q(owner_sid=sid))
    return qs


class OwnsAnnotationInDemo(BasePermission):
    """DEMO_MODE: a visitor may change only the annotations they drew."""

    message = DEMO_ANNOTATION_READ_ONLY

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS:
            return True
        sid = visitor_sid(request)
        return sid is None or obj.owner_sid == sid


class SlideAnnotationsView(generics.ListCreateAPIView):
    serializer_class = AnnotationSerializer
    throttle_classes = [AnnotationCreateThrottle]
    # The viewer wants every annotation in view at once, not pages.
    pagination_class = None

    def _slide(self) -> Slide:
        slide = Slide.objects.filter(pk=self.kwargs["slide_id"]).first()
        if slide is None:
            raise NotFound("slide not found")
        return slide

    def get_queryset(self):
        qs = _visible_annotations(self.request).filter(slide_id=self.kwargs["slide_id"])
        bbox = self.request.query_params.get("bbox")
        if bbox:
            try:
                x0, y0, x1, y1 = (float(v) for v in bbox.split(","))
            except ValueError:
                raise NotFound("bbox must be x0,y0,x1,y1")
            # keep annotations whose bounding box overlaps the query box
            qs = qs.filter(
                bbox_x0__lte=x1,
                bbox_x1__gte=x0,
                bbox_y0__lte=y1,
                bbox_y1__gte=y0,
            )
        return qs

    def perform_create(self, serializer):
        slide = self._slide()
        sid = visitor_sid(self.request)
        if sid is not None:
            cap = settings.DEMO_ANNOTATION_CAP
            if Annotation.objects.filter(owner_sid=sid).count() >= cap:
                raise PermissionDenied(
                    f"Annotation limit reached ({cap} per visitor in the public demo)"
                    " — delete some, or run locally for unlimited annotations"
                )
        serializer.save(slide=slide, owner_sid=sid)


class AnnotationDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = AnnotationSerializer
    permission_classes = [OwnsAnnotationInDemo]
    throttle_classes = [AnnotationEditThrottle]

    def get_queryset(self):
        # Another visitor's annotation is a 404, not a 403: don't confirm it exists.
        return _visible_annotations(self.request)
