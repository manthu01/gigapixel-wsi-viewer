"""Slide thumbnail generation.

Written once at ingest time from the source image (libvips ``thumbnail`` is
shrink-on-load, so this stays cheap even for a gigapixel source) and stored
next to the pyramid. The API resizes this down further on request.
"""
from __future__ import annotations

from pathlib import Path

STORED_MAX_DIM = 1024


def _fit(width: int, height: int, max_dim: int) -> int:
    """Target box size that shrinks the longest side to ``max_dim`` and never
    enlarges (so a small source is left alone)."""
    return min(max_dim, max(width, height))


def generate_thumbnail(
    source_path: str, out_path: Path, *, max_dim: int = STORED_MAX_DIM, quality: int = 85
) -> Path:
    import pyvips

    header = pyvips.Image.new_from_file(source_path, access="sequential")
    target = _fit(header.width, header.height, max_dim)

    # NB: no `size="down"` — on a pyramidal TIFF that option makes libvips'
    # thumbnail pick a tiny pyramid page. `_fit` already prevents enlargement.
    img = pyvips.Image.thumbnail(source_path, target, height=target)
    if img.hasalpha():
        img = img.flatten(background=255)
    if img.interpretation not in ("srgb", "rgb"):
        img = img.colourspace("srgb")
    img.write_to_file(str(out_path), Q=quality, strip=True)
    return out_path


def resize_jpeg(data: bytes, max_dim: int, *, quality: int = 85) -> bytes:
    """Shrink an in-memory JPEG so its longest side is <= ``max_dim``."""
    import pyvips

    img = pyvips.Image.new_from_buffer(data, "")
    target = _fit(img.width, img.height, max_dim)
    img = pyvips.Image.thumbnail_image(img, target, height=target)
    return img.write_to_buffer(".jpg", Q=quality, strip=True)
