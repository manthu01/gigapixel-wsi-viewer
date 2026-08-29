"""Read source-image metadata without decoding the pixels.

Tries OpenSlide first (it exposes real microscopy metadata — microns per pixel,
objective power — for ``.svs``/``.ndpi``/``.mrxs`` and generic tiled TIFFs),
then falls back to a libvips header read for anything else.

**Level convention boundary.** OpenSlide's level 0 is full resolution. We only
read level 0 here and hand its dimensions upward as full-res ``width`` /
``height``; the DZI level numbering (level 0 = 1px) is applied everywhere above
this function. This is the one place the two conventions meet — see SPEC.md 4.2.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ProbeResult:
    width: int
    height: int
    mpp_x: float | None
    mpp_y: float | None
    objective: float | None
    reader: str  # "openslide" | "libvips"


def _try_openslide(path: str) -> ProbeResult | None:
    try:
        import openslide
    except ImportError:
        return None
    try:
        slide = openslide.OpenSlide(path)
    except Exception:
        # Not a format OpenSlide recognises. Fall through to libvips.
        return None
    try:
        width, height = slide.dimensions  # full-res, OpenSlide level 0
        props = slide.properties

        def _float(key: str) -> float | None:
            raw = props.get(key)
            try:
                return float(raw) if raw is not None else None
            except (TypeError, ValueError):
                return None

        return ProbeResult(
            width=width,
            height=height,
            mpp_x=_float(openslide.PROPERTY_NAME_MPP_X),
            mpp_y=_float(openslide.PROPERTY_NAME_MPP_Y),
            objective=_float(openslide.PROPERTY_NAME_OBJECTIVE_POWER),
            reader="openslide",
        )
    finally:
        slide.close()


def _try_libvips(path: str) -> ProbeResult:
    import pyvips

    # access="sequential" would be wrong here — we only want the header. The
    # default random-access open still does not decode pixels for a header read.
    image = pyvips.Image.new_from_file(path)
    width, height = image.width, image.height

    # libvips reports resolution in pixels/mm when the file carries it. Convert
    # to microns per pixel: 1 mm = 1000 microns, so mpp = 1000 / (px per mm).
    def _mpp(res: float | None) -> float | None:
        if res and res > 0:
            return 1000.0 / res
        return None

    xres = image.get("xres") if image.get_typeof("xres") else None
    yres = image.get("yres") if image.get_typeof("yres") else None

    return ProbeResult(
        width=width,
        height=height,
        mpp_x=_mpp(xres),
        mpp_y=_mpp(yres),
        objective=None,
        reader="libvips",
    )


def probe(path: str) -> ProbeResult:
    return _try_openslide(path) or _try_libvips(path)
