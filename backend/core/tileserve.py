"""Tile serving — the three escalating implementations from SPEC.md 5.3.

A tile request must be fast and must not touch Postgres. The three
implementations, in the order the spec lays them out and Phase 6 benchmarks:

1. ``naive``  — a Django view opens the file and returns ``FileResponse``, with
   one DB round-trip per request. The Phase 2 baseline.
2. ``cached`` — the ``Slide`` row is cached in Redis so the view never queries
   Postgres; out-of-grid tiles are rejected from the pyramid math with no disk
   access; ``Cache-Control: immutable`` + an ``ETag`` (so a revalidating proxy
   gets a bodiless ``304``). Django still streams the bytes.
3. ``xaccel`` — Django validates and authorizes, then returns an empty response
   with ``X-Accel-Redirect``; nginx serves the bytes from disk with
   ``sendfile()`` and the file never enters Python.

Which one the canonical ``/tiles/`` endpoint uses is ``settings.TILE_SERVING``
(default ``xaccel``); the benchmark harness overrides it per request with
``?impl=naive|cached|xaccel`` so all three can be measured against one running
stack.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.http import FileResponse, HttpResponse

from .ingest import pyramid
from .models import Slide

VALID_IMPLS = ("naive", "cached", "xaccel")

_NO_STORE = "no-store"
_IMMUTABLE = "public, max-age=31536000, immutable"

_META_TTL = getattr(settings, "TILE_META_CACHE_TTL", 300)


# --------------------------------------------------------------------------
# Cached slide metadata (implementations 2 and 3)
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class SlideMeta:
    """The handful of fields a tile request needs — small enough to keep in
    Redis and never go back to Postgres for."""

    id: str
    tile_root: str
    width: int
    height: int
    max_level: int
    tile_size: int


def _meta_key(slide_id: str) -> str:
    return f"tilemeta:{slide_id}"


def slide_meta(slide_id: str, *, use_cache: bool = True) -> SlideMeta | None:
    """Metadata for a *ready* slide, from Redis if warm else one indexed query.

    Only ready slides are cached, and a miss falls through to Postgres, so a
    slide that has just finished ingesting is picked up on its first request
    with no invalidation needed. The stale case — a deleted or re-queued slide
    whose positive entry outlives it — is handled by ``invalidate()`` at those
    call sites.
    """
    if use_cache:
        hit = cache.get(_meta_key(slide_id))
        if hit is not None:
            return hit

    row = (
        Slide.objects.filter(pk=slide_id, status=Slide.Status.READY)
        .values("id", "tile_root", "width", "height", "max_level", "tile_size")
        .first()
    )
    if row is None or not row["tile_root"]:
        return None

    meta = SlideMeta(
        id=str(row["id"]),
        tile_root=row["tile_root"],
        width=row["width"],
        height=row["height"],
        max_level=row["max_level"],
        tile_size=row["tile_size"],
    )
    if use_cache:
        cache.set(_meta_key(slide_id), meta, _META_TTL)
    return meta


def invalidate(slide_id) -> None:
    """Drop the cached metadata for a slide — call on delete and on re-ingest."""
    cache.delete(_meta_key(str(slide_id)))


# --------------------------------------------------------------------------
# Responses
# --------------------------------------------------------------------------
def _fast_404() -> HttpResponse:
    # SPEC.md 5.3: the viewer legitimately asks for tiles that do not exist
    # (grid edges, level races). Empty body, cheap, never an exception path.
    resp = HttpResponse(status=404)
    resp["Cache-Control"] = _NO_STORE
    return resp


def _not_modified(etag: str) -> HttpResponse:
    resp = HttpResponse(status=304)
    resp["ETag"] = etag
    resp["Cache-Control"] = _IMMUTABLE
    return resp


def _tile_etag(meta: SlideMeta, level: int, col: int, row: int) -> str:
    # Tiles are content-addressed by (slide, level, col, row) and never change,
    # so a deterministic tag needs nothing off disk.
    return f'"{meta.id}.{level}.{col}.{row}"'


def _in_grid(meta: SlideMeta, level: int, col: int, row: int) -> bool:
    if not 0 <= level <= meta.max_level:
        return False
    cols, rows = pyramid.tile_grid(
        meta.width, meta.height, level, meta.tile_size, meta.max_level
    )
    return 0 <= col < cols and 0 <= row < rows


def _tile_path(tile_root: str, level: int, col: int, row: int) -> Path:
    return Path(tile_root) / "slide_files" / str(level) / f"{col}_{row}.jpg"


# --------------------------------------------------------------------------
# The three implementations
# --------------------------------------------------------------------------
def _serve_naive(slide_id: str, level: int, col: int, row: int) -> HttpResponse:
    slide = (
        Slide.objects.filter(pk=slide_id, status=Slide.Status.READY)
        .only("tile_root")
        .first()
    )
    if slide is None or not slide.tile_root:
        return _fast_404()
    try:
        fh = _tile_path(slide.tile_root, level, col, row).open("rb")
    except (FileNotFoundError, NotADirectoryError):
        return _fast_404()
    resp = FileResponse(fh, content_type="image/jpeg")
    resp["Cache-Control"] = _IMMUTABLE
    return resp


def _serve_cached(
    meta: SlideMeta, level: int, col: int, row: int, etag: str
) -> HttpResponse:
    try:
        fh = _tile_path(meta.tile_root, level, col, row).open("rb")
    except (FileNotFoundError, NotADirectoryError):
        return _fast_404()
    resp = FileResponse(fh, content_type="image/jpeg")
    resp["Cache-Control"] = _IMMUTABLE
    resp["ETag"] = etag
    return resp


def _serve_xaccel(
    meta: SlideMeta, level: int, col: int, row: int, etag: str
) -> HttpResponse:
    # nginx maps /internal/tiles/ -> /data/slides/ (see nginx/nginx.conf) and
    # serves the file with sendfile(); Python is done here. Directly (no nginx
    # in front) this is a bodiless 200 carrying the redirect header.
    resp = HttpResponse(status=200, content_type="image/jpeg")
    resp["X-Accel-Redirect"] = (
        f"/internal/tiles/{meta.id}/slide_files/{level}/{col}_{row}.jpg"
    )
    resp["Cache-Control"] = _IMMUTABLE
    resp["ETag"] = etag
    return resp


def serve_tile(
    request, slide_id: str, level: int, col: int, row: int, impl: str
) -> HttpResponse:
    if impl == "naive":
        return _serve_naive(slide_id, level, col, row)

    meta = slide_meta(slide_id)
    if meta is None or not _in_grid(meta, level, col, row):
        return _fast_404()

    etag = _tile_etag(meta, level, col, row)
    if_none_match = request.headers.get("If-None-Match", "")
    if etag in (t.strip() for t in if_none_match.split(",")):
        return _not_modified(etag)

    if impl == "xaccel":
        return _serve_xaccel(meta, level, col, row, etag)
    return _serve_cached(meta, level, col, row, etag)
