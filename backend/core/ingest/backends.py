"""Pyramid generation backends.

One interface, so ingestion does not care how the tiles get written. Phase 1
ships the libvips ``dzsave`` backend. SPEC.md 4.5 suggests a second, hand-written
backend (read the source in strips, downsample by 2, cut and write tiles) behind
this same interface as a config flag — that is a follow-up, not part of getting
Phase 1 verifiable.
"""
from __future__ import annotations

import abc
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

ProgressFn = Callable[[float], None]


@dataclass
class PyramidResult:
    dzi_path: Path
    files_dir: Path
    tile_format: str


class PyramidBackend(abc.ABC):
    name: str

    @abc.abstractmethod
    def generate(
        self,
        source_path: str,
        out_dir: Path,
        *,
        tile_size: int,
        overlap: int,
        quality: int,
        progress: ProgressFn | None = None,
    ) -> PyramidResult:
        ...


class VipsDzsaveBackend(PyramidBackend):
    """libvips ``dzsave``, DZI layout.

    ``access="sequential"`` is the flag that matters: it tells libvips to stream
    the source top-to-bottom instead of random-accessing it, which is what keeps
    peak memory flat regardless of input size (SPEC.md 4.4, 9). If RSS grows with
    input size, something upstream is forcing a full decode.
    """

    name = "vips-dzsave"

    def generate(
        self,
        source_path: str,
        out_dir: Path,
        *,
        tile_size: int,
        overlap: int,
        quality: int,
        progress: ProgressFn | None = None,
    ) -> PyramidResult:
        import pyvips

        image = pyvips.Image.new_from_file(source_path, access="sequential")

        # Tissue scans are photographic — sRGB is what the viewer expects. A
        # greyscale or CMYK source would otherwise write tiles the browser
        # renders wrong.
        if image.interpretation not in ("srgb", "rgb"):
            image = image.colourspace("srgb")

        if progress is not None:
            image.set_progress(True)

            def _eval(_img, prog):
                progress(min(prog.percent / 100.0, 1.0))

            image.signal_connect("eval", _eval)

        # dzsave("<dir>/slide") writes "<dir>/slide.dzi" + "<dir>/slide_files/".
        basename = out_dir / "slide"
        image.dzsave(
            str(basename),
            layout="dz",
            suffix=f".jpg[Q={quality},strip]",
            tile_size=tile_size,
            overlap=overlap,
            depth="onepixel",
        )

        return PyramidResult(
            dzi_path=out_dir / "slide.dzi",
            files_dir=out_dir / "slide_files",
            tile_format="jpeg",
        )


_BACKENDS = {b.name: b for b in [VipsDzsaveBackend()]}


def get_backend(name: str) -> PyramidBackend:
    try:
        return _BACKENDS[name]
    except KeyError:
        raise ValueError(
            f"unknown pyramid backend {name!r}; have {sorted(_BACKENDS)}"
        )


def list_backends() -> list[str]:
    return sorted(_BACKENDS)
