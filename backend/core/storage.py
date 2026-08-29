"""Storage interface for slide pyramids.

Phase 1 implements the filesystem backend only. The S3/MinIO backend arrives
later; the point of the interface now is that nothing above it needs to know
which one is in use. ``settings.STORAGE_BACKEND`` selects.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from django.conf import settings


class FilesystemStorage:
    """Pyramids live under ``settings.TILE_ROOT / <slide_id>``."""

    def __init__(self, root: Path | None = None):
        self.root = Path(root or settings.TILE_ROOT)

    def slide_dir(self, slide_id) -> Path:
        return self.root / str(slide_id)

    def prepare(self, slide_id, *, force: bool = False) -> Path:
        """Create a clean directory for a slide's pyramid and return it."""
        target = self.slide_dir(slide_id)
        if target.exists():
            if not force:
                raise FileExistsError(
                    f"{target} already exists; pass force=True to overwrite"
                )
            shutil.rmtree(target)
        target.mkdir(parents=True)
        return target

    def discard(self, slide_id) -> None:
        """Remove a slide's pyramid entirely (cleanup after a failed ingest)."""
        target = self.slide_dir(slide_id)
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)

    def exists(self, slide_id) -> bool:
        return self.slide_dir(slide_id).exists()


def get_storage() -> FilesystemStorage:
    backend = getattr(settings, "STORAGE_BACKEND", "filesystem")
    if backend == "filesystem":
        return FilesystemStorage()
    raise NotImplementedError(
        f"STORAGE_BACKEND={backend!r} is not implemented yet (Phase 1 is "
        f"filesystem-only)"
    )
