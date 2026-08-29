"""Deep Zoom pyramid geometry.

Pure functions, no I/O. This is the math from SPEC.md 4.3, implemented as
written rather than pulled from a library, because the level convention and the
tile-grid arithmetic are exactly the parts that have to be understood rather
than trusted.

Convention (DZI, not OpenSlide):

* Level 0 is a single 1x1 pixel.
* ``max_level`` is full resolution.
* ``max_level = ceil(log2(max(W, H)))``.
* Going down one level halves each dimension (rounding up).

Everything that crosses the API boundary uses this convention.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


def max_level(width: int, height: int) -> int:
    """Highest pyramid level for a ``width`` x ``height`` full-res image.

    ``ceil(log2(max(W, H)))`` — the number of halvings needed to shrink the
    larger dimension to a single pixel.
    """
    if width < 1 or height < 1:
        raise ValueError(f"degenerate image size: {width}x{height}")
    longest = max(width, height)
    if longest == 1:
        return 0
    return math.ceil(math.log2(longest))


def level_scale(level: int, mx: int) -> int:
    """Divisor from full-res pixels to level-``level`` pixels: ``2^(max_level - level)``."""
    if not 0 <= level <= mx:
        raise ValueError(f"level {level} out of range [0, {mx}]")
    return 1 << (mx - level)


def level_size(width: int, height: int, level: int, mx: int | None = None) -> tuple[int, int]:
    """Pixel dimensions of the image at ``level``."""
    if mx is None:
        mx = max_level(width, height)
    scale = level_scale(level, mx)
    return math.ceil(width / scale), math.ceil(height / scale)


def tile_grid(
    width: int, height: int, level: int, tile_size: int = 256, mx: int | None = None
) -> tuple[int, int]:
    """Number of (columns, rows) of tiles at ``level``."""
    w_l, h_l = level_size(width, height, level, mx)
    return math.ceil(w_l / tile_size), math.ceil(h_l / tile_size)


@dataclass(frozen=True)
class TileBounds:
    """Pixel rectangle a tile occupies, in its own level's coordinate space.

    ``content_*`` is the region without overlap (what the viewer ultimately
    shows); ``stored_*`` includes the overlap skirt that libvips writes and that
    the viewer crops back off. For an interior tile with overlap 1 the stored
    size is ``(tile_size + 2) x (tile_size + 2)``; edge tiles are smaller
    because there is no neighbour to overlap into.
    """

    level: int
    col: int
    row: int
    content_x0: int
    content_y0: int
    content_x1: int
    content_y1: int
    stored_x0: int
    stored_y0: int
    stored_x1: int
    stored_y1: int

    @property
    def stored_width(self) -> int:
        return self.stored_x1 - self.stored_x0

    @property
    def stored_height(self) -> int:
        return self.stored_y1 - self.stored_y0


def tile_bounds(
    width: int,
    height: int,
    level: int,
    col: int,
    row: int,
    tile_size: int = 256,
    overlap: int = 1,
    mx: int | None = None,
) -> TileBounds:
    """Bounds of tile ``(col, row)`` at ``level``.

    Overlap expands the tile by ``overlap`` pixels on every side that has a
    neighbour — so not past the level edges, and not on the top/left of the
    (0, 0) tile.
    """
    if mx is None:
        mx = max_level(width, height)
    w_l, h_l = level_size(width, height, level, mx)
    cols, rows = tile_grid(width, height, level, tile_size, mx)
    if not (0 <= col < cols and 0 <= row < rows):
        raise ValueError(
            f"tile ({col}, {row}) out of grid {cols}x{rows} at level {level}"
        )

    cx0 = col * tile_size
    cy0 = row * tile_size
    cx1 = min(cx0 + tile_size, w_l)
    cy1 = min(cy0 + tile_size, h_l)

    sx0 = max(cx0 - overlap, 0) if col > 0 else cx0
    sy0 = max(cy0 - overlap, 0) if row > 0 else cy0
    sx1 = min(cx1 + overlap, w_l) if col < cols - 1 else cx1
    sy1 = min(cy1 + overlap, h_l) if row < rows - 1 else cy1

    return TileBounds(
        level, col, row, cx0, cy0, cx1, cy1, sx0, sy0, sx1, sy1
    )


def total_tiles(width: int, height: int, tile_size: int = 256) -> int:
    """Exact tile count across all levels 0..max_level.

    Roughly ``(4/3) * W * H / tile_size^2`` but computed level by level so it is
    exact, which is what the completeness check needs.
    """
    mx = max_level(width, height)
    return sum(
        cols * rows
        for level in range(mx + 1)
        for cols, rows in [tile_grid(width, height, level, tile_size, mx)]
    )


def iter_tiles(width: int, height: int, tile_size: int = 256):
    """Yield ``(level, col, row)`` for every tile the pyramid should contain."""
    mx = max_level(width, height)
    for level in range(mx + 1):
        cols, rows = tile_grid(width, height, level, tile_size, mx)
        for row in range(rows):
            for col in range(cols):
                yield level, col, row
