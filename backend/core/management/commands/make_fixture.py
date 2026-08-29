"""``python manage.py make_fixture`` — synthetic gigapixel test image.

SPEC.md 3, Option B: a procedural image written as a tiled pyramidal TIFF, so a
reviewer can clone the repo and run the whole pipeline without downloading a
170 MB slide. Reproducible and arbitrarily large.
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
            f"Generating {w} x {h} ({gp:.2f} gigapixel) Worley-noise TIFF ..."
        )

        base = pyvips.Image.worley(w, h, cell_size=opts["cell_size"])
        base = base.colourspace("srgb")
        base.tiffsave(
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
