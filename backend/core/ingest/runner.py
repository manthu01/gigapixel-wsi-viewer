"""Ingestion orchestration.

Shared by the ``ingest`` management command (Phase 1) and the Celery task
(Phase 4). Given a source path, produce a verified pyramid and a ``ready``
``Slide`` row — or a ``failed`` row and no orphan files.
"""
from __future__ import annotations

import resource
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..models import Slide
from ..storage import get_storage
from . import pyramid
from .backends import get_backend
from .probe import probe
from .thumbnail import generate_thumbnail
from .verify import verify_pyramid

ProgressFn = Callable[[float], None]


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


def ingest_source(
    source_path: str,
    *,
    name: str | None = None,
    backend_name: str = "vips-dzsave",
    tile_size: int = 256,
    overlap: int = 1,
    quality: int = 85,
    force: bool = False,
    progress: ProgressFn | None = None,
) -> IngestResult:
    src = Path(source_path)
    if not src.is_file():
        raise FileNotFoundError(source_path)

    backend = get_backend(backend_name)
    storage = get_storage()

    meta = probe(str(src))
    mx = pyramid.max_level(meta.width, meta.height)
    expected = pyramid.total_tiles(meta.width, meta.height, tile_size)

    slide = Slide.objects.create(
        name=name or src.stem,
        source_path=str(src),
        width=meta.width,
        height=meta.height,
        max_level=mx,
        tile_size=tile_size,
        overlap=overlap,
        tile_format="jpeg",
        mpp_x=meta.mpp_x,
        mpp_y=meta.mpp_y,
        objective=meta.objective,
        backend=backend.name,
        status=Slide.Status.PROCESSING,
    )

    started = time.monotonic()
    try:
        out_dir = storage.prepare(slide.id, force=force)
        slide.tile_root = str(out_dir)
        slide.save(update_fields=["tile_root"])

        def _progress(p: float) -> None:
            slide.progress = p
            slide.save(update_fields=["progress"])
            if progress:
                progress(p)

        result = backend.generate(
            str(src),
            out_dir,
            tile_size=tile_size,
            overlap=overlap,
            quality=quality,
            progress=_progress,
        )

        report = verify_pyramid(result.dzi_path, result.files_dir)
        if not report.ok:
            raise PyramidIncomplete(report)

        generate_thumbnail(str(src), out_dir / "thumbnail.jpg")

        seconds = time.monotonic() - started
        rss = peak_rss_mb()

        slide.status = Slide.Status.READY
        slide.progress = 1.0
        slide.tile_count = report.found_tiles
        slide.ingest_seconds = seconds
        slide.peak_rss_mb = rss
        slide.error = ""
        slide.save()

        return IngestResult(
            slide=slide,
            tile_count=report.found_tiles,
            expected_tiles=report.expected_tiles,
            seconds=seconds,
            peak_rss_mb=rss,
        )

    except Exception as exc:
        # A failed ingest must not leave tens of thousands of orphan tiles
        # (SPEC.md 5.4) or a lying "processing" row.
        storage.discard(slide.id)
        slide.status = Slide.Status.FAILED
        slide.progress = 0.0
        slide.error = f"{type(exc).__name__}: {exc}"
        slide.tile_root = ""
        slide.save()
        raise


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
