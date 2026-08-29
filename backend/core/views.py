"""API views.

Phase 2: metadata + a **naive** tile server — a Django view opens the file and
returns it, with a DB query per tile. SPEC.md 5.3 calls this out as the starting
point of a three-step progression (cached metadata, then nginx X-Accel-Redirect)
that Phase 6 benchmarks. Do not optimise it here; the progression is the point.
"""
from __future__ import annotations

from pathlib import Path

from django.core.cache import cache
from django.db import connection
from django.http import FileResponse, HttpResponse
from rest_framework import mixins, viewsets
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .ingest.thumbnail import STORED_MAX_DIM, resize_jpeg
from .models import Slide
from .serializers import SlideSerializer
from .storage import get_storage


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

    def perform_destroy(self, instance: Slide) -> None:
        # Drop the pyramid from disk along with the row.
        get_storage().discard(instance.id)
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
    slide = _ready_slide(slide_id)
    if slide is None:
        return _fast_404()

    # libvips writes ".jpg"; the canonical API path also uses ".jpg".
    path = (
        Path(slide.tile_root)
        / "slide_files"
        / str(level)
        / f"{col}_{row}.jpg"
    )
    try:
        fh = path.open("rb")
    except (FileNotFoundError, NotADirectoryError):
        return _fast_404()

    resp = FileResponse(fh, content_type="image/jpeg")
    resp["Cache-Control"] = _IMMUTABLE
    return resp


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
