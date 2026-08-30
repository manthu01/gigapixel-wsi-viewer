"""Ingestion orchestration.

Shared by the ``ingest`` management command (Phase 1) and the Celery task
(Phase 4). Given a ``Slide`` row and a source path, produce a verified pyramid
and a ``ready`` row — or a ``failed`` row and no orphan files.

``run_ingest_for_slide`` is the core: it operates on an existing row and is
**idempotent** — a Celery retry after a hard worker kill wipes any partial
pyramid and starts clean (SPEC.md 5.4 / 9).
"""
from __future__ import annotations

import resource
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from django.utils import timezone

from ..models import Slide
from ..storage import get_storage
from . import pyramid
from .backends import get_backend
from .probe import probe
from .thumbnail import generate_thumbnail
from .verify import verify_pyramid

ProgressFn = Callable[[float], None]

# Don't hammer Postgres / the WebSocket with a write per libvips eval tick.
_PROGRESS_STEP = 0.02


def peak_rss_mb() -> float:
    """Peak resident set size of this process so far, in MiB.

    ``ru_maxrss`` is in KiB on Linux (the container platform). This is a
    high-water mark for the whole process, so read it once at the end.
    """
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


@dataclass
class IngestResult:
    slide: Slide
    tile_count: int
    expected_tiles: int
    seconds: float
    peak_rss_mb: float


def run_ingest_for_slide(
    slide_id,
    *,
    quality: int = 85,
    task_id: str | None = None,
    progress: ProgressFn | None = None,
) -> IngestResult:
    """Ingest the source referenced by an existing ``Slide`` row.

    Reads ``tile_size`` / ``overlap`` / ``backend`` / ``source_path`` from the
    row. Safe to re-run: any partial pyramid from a previous attempt is wiped.
    """
    slide = Slide.objects.get(pk=slide_id)
    src = Path(slide.source_path)
    if not src.is_file():
        _fail(slide, FileNotFoundError(slide.source_path))
        raise FileNotFoundError(slide.source_path)

    backend = get_backend(slide.backend)
    storage = get_storage()

    slide.status = Slide.Status.PROCESSING
    slide.progress = 0.0
    slide.error = ""
    if task_id:
        slide.task_id = task_id
    slide.save(update_fields=["status", "progress", "error", "task_id"])

    started = time.monotonic()
    try:
        meta = probe(str(src))
        mx = pyramid.max_level(meta.width, meta.height)
        expected = pyramid.total_tiles(meta.width, meta.height, slide.tile_size)

        Slide.objects.filter(pk=slide.id).update(
            width=meta.width,
            height=meta.height,
            max_level=mx,
            mpp_x=meta.mpp_x,
            mpp_y=meta.mpp_y,
            objective=meta.objective,
        )

        # force=True: a retry must not build on top of a half-written pyramid.
        out_dir = storage.prepare(slide.id, force=True)
        Slide.objects.filter(pk=slide.id).update(tile_root=str(out_dir))

        last_reported = [0.0]

        def _progress(p: float) -> None:
            if p - last_reported[0] >= _PROGRESS_STEP or p >= 1.0:
                last_reported[0] = p
                # `updated_at` explicitly: QuerySet.update() skips auto_now, and
                # the stuck-ingest janitor keys off updated_at to tell a live
                # ingest from an abandoned one.
                Slide.objects.filter(pk=slide.id).update(
                    progress=p, updated_at=timezone.now()
                )
                if progress:
                    progress(p)

        result = backend.generate(
            str(src),
            out_dir,
            tile_size=slide.tile_size,
            overlap=slide.overlap,
            quality=quality,
            progress=_progress,
        )

        report = verify_pyramid(result.dzi_path, result.files_dir)
        if not report.ok:
            raise PyramidIncomplete(report)

        generate_thumbnail(str(src), out_dir / "thumbnail.jpg")

        seconds = time.monotonic() - started
        rss = peak_rss_mb()

        Slide.objects.filter(pk=slide.id).update(
            status=Slide.Status.READY,
            progress=1.0,
            tile_count=report.found_tiles,
            ingest_seconds=seconds,
            peak_rss_mb=rss,
            error="",
        )
        slide.refresh_from_db()
        return IngestResult(
            slide=slide,
            tile_count=report.found_tiles,
            expected_tiles=report.expected_tiles,
            seconds=seconds,
            peak_rss_mb=rss,
        )

    except Exception as exc:
        _fail(slide, exc)
        raise


def _fail(slide: Slide, exc: BaseException) -> None:
    """A failed ingest must not leave tens of thousands of orphan tiles
    (SPEC.md 5.4) or a lying "processing" row."""
    get_storage().discard(slide.id)
    Slide.objects.filter(pk=slide.id).update(
        status=Slide.Status.FAILED,
        progress=0.0,
        error=f"{type(exc).__name__}: {exc}",
        tile_root="",
    )


def ingest_source(
    source_path: str,
    *,
    name: str | None = None,
    backend_name: str = "vips-dzsave",
    tile_size: int = 256,
    overlap: int = 1,
    quality: int = 85,
    progress: ProgressFn | None = None,
) -> IngestResult:
    """Create a ``Slide`` row for a local file and ingest it synchronously.

    Used by the ``ingest`` management command. The async path (upload endpoint +
    Celery) creates the row itself and calls ``run_ingest_for_slide``.
    """
    src = Path(source_path)
    if not src.is_file():
        raise FileNotFoundError(source_path)

    backend = get_backend(backend_name)
    slide = Slide.objects.create(
        name=name or src.stem,
        source_path=str(src),
        tile_size=tile_size,
        overlap=overlap,
        tile_format="jpeg",
        backend=backend.name,
        status=Slide.Status.PENDING,
    )
    return run_ingest_for_slide(slide.id, quality=quality, progress=progress)


class PyramidIncomplete(RuntimeError):
    def __init__(self, report):
        self.report = report
        detail = []
        if report.missing:
            detail.append(
                f"{len(report.missing)} missing tiles "
                f"(e.g. {report.missing[:5]})"
            )
        if report.dimension_mismatches:
            detail.append(
                f"{len(report.dimension_mismatches)} dimension mismatches "
                f"(e.g. {report.dimension_mismatches[0]})"
            )
        super().__init__("; ".join(detail) or "pyramid verification failed")
