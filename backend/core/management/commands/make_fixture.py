"""``python manage.py make_fixture`` — synthetic gigapixel test image.

SPEC.md 3, Option B: a procedural image written as a tiled pyramidal TIFF, so a
reviewer can clone the repo and run the whole pipeline without downloading a
170 MB slide. Reproducible and arbitrarily large.

``--stain he`` layers a few octaves of Worley noise and maps them to an
H&E-ish palette (pink stroma, purple nuclei) so a zoom actually reveals nested
structure — this is what the README demo GIF is recorded against.
"""
from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Generate a synthetic pyramidal TIFF fixture with pyvips."

    def add_arguments(self, parser):
        parser.add_argument("--width", type=int, default=60000)
        parser.add_argument("--height", type=int, default=40000)
        parser.add_argument("--cell-size", type=int, default=512)
        parser.add_argument("--quality", type=int, default=85)
        parser.add_argument(
            "--stain",
            choices=["plain", "he"],
            default="plain",
            help="plain Worley noise, or an H&E-tinted multi-octave field",
        )
        parser.add_argument(
            "--out",
            default="/data/slides/fixture.tif",
            help="Output path (default: /data/slides/fixture.tif)",
        )

    def handle(self, *args, **opts):
        import pyvips

        w, h = opts["width"], opts["height"]
        out = Path(opts["out"])
        out.parent.mkdir(parents=True, exist_ok=True)

        gp = (w * h) / 1e9
        self.stdout.write(
            f"Generating {w} x {h} ({gp:.2f} gigapixel) {opts['stain']} TIFF ..."
        )

        if opts["stain"] == "he":
            image = _he_field(pyvips, w, h)
        else:
            image = pyvips.Image.worley(w, h, cell_size=opts["cell_size"])
            image = image.colourspace("srgb")

        image.tiffsave(
            str(out),
            tile=True,
            pyramid=True,
            compression="jpeg",
            Q=opts["quality"],
            bigtiff=True,
        )

        size_mb = out.stat().st_size / (1024 * 1024)
        self.stdout.write(
            self.style.SUCCESS(f"Wrote {out}  ({size_mb:.0f} MiB)")
        )
        self.stdout.write(f"Ingest it with:  python manage.py ingest {out}")


def _he_field(pyvips, w: int, h: int):
    """Multi-octave Worley noise mapped to an H&E-ish palette."""

    def octave(cell: int):
        im = pyvips.Image.worley(w, h, cell_size=cell)
        lo, hi = im.min(), im.max()
        return (im - lo) / (hi - lo)  # -> 0..1

    coarse = octave(2048)
    mid = octave(512)
    fine = octave(150)

    lum = 0.6 * coarse + 0.32 * mid + 0.08 * fine
    lo, hi = lum.min(), lum.max()
    lum = ((lum - lo) / (hi - lo)) ** 0.7  # bias toward the pale end

    # dark haematoxylin nuclei: the fine octave dips, but only inside the
    # denser regions the mid octave marks as tissue -> clustered cellularity
    # with clear stromal gaps, rather than a uniform speckle
    nuclei = ((fine < 0.12) & (mid > 0.4)) / 255.0  # -> 0.0 / 1.0
    lum = lum * (1 - 0.7 * nuclei)

    # low lum -> dark purple nuclei, high lum -> pale eosin pink
    r = 120 + 128 * lum
    g = 72 + 150 * lum
    b = 140 + 100 * lum
    return r.bandjoin([g, b]).cast("uchar").copy(interpretation="srgb")
