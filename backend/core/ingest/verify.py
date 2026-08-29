"""Pyramid completeness check.

SPEC.md 4.4: after generating, assert that every tile the math says should
exist actually exists, and that a sample of tiles decode to the dimensions the
geometry predicts. A pyramid with a hole in it produces a viewer bug that looks
like a rendering bug, so this runs on every ingest, not just in tests.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from . import pyramid

_DZI_NS = "{http://schemas.microsoft.com/deepzoom/2008}"


@dataclass
class DziDescriptor:
    width: int
    height: int
    tile_size: int
    overlap: int
    fmt: str


@dataclass
class VerifyReport:
    expected_tiles: int
    found_tiles: int
    missing: list[tuple[int, int, int]] = field(default_factory=list)
    extra: list[tuple[int, int, int]] = field(default_factory=list)
    sampled: list[str] = field(default_factory=list)
    dimension_mismatches: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.missing and not self.dimension_mismatches


def read_dzi(dzi_path: Path) -> DziDescriptor:
    root = ET.parse(dzi_path).getroot()
    size = root.find(f"{_DZI_NS}Size")
    if size is None:  # namespace-less fallback
        size = root.find("Size")
    assert size is not None, f"no <Size> in {dzi_path}"
    return DziDescriptor(
        width=int(size.get("Width")),
        height=int(size.get("Height")),
        tile_size=int(root.get("TileSize")),
        overlap=int(root.get("Overlap")),
        fmt=root.get("Format", "jpeg"),
    )


def verify_pyramid(
    dzi_path: Path, files_dir: Path, *, sample_per_level: int = 3
) -> VerifyReport:
    dz = read_dzi(dzi_path)
    W, H, T = dz.width, dz.height, dz.tile_size
    mx = pyramid.max_level(W, H)

    expected: set[tuple[int, int, int]] = set(pyramid.iter_tiles(W, H, T))

    # libvips writes ".jpeg" for a ".jpg" suffix request; accept either.
    found: set[tuple[int, int, int]] = set()
    for level_dir in sorted(p for p in files_dir.iterdir() if p.is_dir()):
        try:
            level = int(level_dir.name)
        except ValueError:
            continue
        for tile in level_dir.iterdir():
            stem = tile.stem  # "col_row"
            if "_" not in stem:
                continue
            col_s, _, row_s = stem.partition("_")
            try:
                found.add((level, int(col_s), int(row_s)))
            except ValueError:
                continue

    report = VerifyReport(
        expected_tiles=len(expected),
        found_tiles=len(found),
        missing=sorted(expected - found),
        extra=sorted(found - expected),
    )

    # Decode a spread of tiles and check stored dimensions against the geometry.
    try:
        import pyvips
    except ImportError:
        pyvips = None

    if pyvips is not None:
        for level in range(mx + 1):
            cols, rows = pyramid.tile_grid(W, H, level, T, mx)
            picks = {
                (0, 0),
                (cols - 1, rows - 1),
                (cols // 2, rows // 2),
            }
            for col, row in list(picks)[:sample_per_level]:
                path = _find_tile(files_dir, level, col, row)
                if path is None:
                    continue
                report.sampled.append(f"{level}/{col}_{row}")
                tb = pyramid.tile_bounds(W, H, level, col, row, T, dz.overlap, mx)
                img = pyvips.Image.new_from_file(str(path))
                if (img.width, img.height) != (tb.stored_width, tb.stored_height):
                    report.dimension_mismatches.append(
                        f"{level}/{col}_{row}: file is {img.width}x{img.height}, "
                        f"geometry predicts {tb.stored_width}x{tb.stored_height}"
                    )

    return report


def _find_tile(files_dir: Path, level: int, col: int, row: int) -> Path | None:
    for suffix in (".jpeg", ".jpg", ".png", ".webp"):
        candidate = files_dir / str(level) / f"{col}_{row}{suffix}"
        if candidate.exists():
            return candidate
    return None
