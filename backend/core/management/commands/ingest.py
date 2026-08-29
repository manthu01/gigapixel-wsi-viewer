"""``python manage.py ingest <path>`` — offline pyramid generation.

Phase 1: no API, no queue. Probe the source, generate the DZI pyramid, verify
completeness, write the ``Slide`` row. Prints ingest time, tile count, and peak
RSS so the Phase 1 done-when ("peak RSS flat and under ~1 GB") is checkable.
"""
from __future__ import annotations

import sys
import time

from django.core.management.base import BaseCommand, CommandError

from core.ingest.runner import ingest_source


class Command(BaseCommand):
    help = "Ingest a slide image into a DZI tile pyramid."

    def add_arguments(self, parser):
        parser.add_argument("path", help="Path to the source image (.svs/.tif/...)")
        parser.add_argument("--name", default=None, help="Slide name (default: filename)")
        parser.add_argument("--backend", default="vips-dzsave")
        parser.add_argument("--tile-size", type=int, default=256)
        parser.add_argument("--overlap", type=int, default=1)
        parser.add_argument("--quality", type=int, default=85)
        parser.add_argument(
            "--force",
            action="store_true",
            help="Overwrite an existing pyramid directory for this slide.",
        )

    def handle(self, *args, **opts):
        path = opts["path"]
        self.stdout.write(f"Probing {path} ...")

        last = [0.0]

        def progress(p: float) -> None:
            if p >= 1.0 > last[0] or (p < 1.0 and p - last[0] >= 0.05):
                last[0] = p
                self.stdout.write(f"  {p * 100:5.1f}%")

        started = time.monotonic()
        try:
            result = ingest_source(
                path,
                name=opts["name"],
                backend_name=opts["backend"],
                tile_size=opts["tile_size"],
                overlap=opts["overlap"],
                quality=opts["quality"],
                force=opts["force"],
                progress=progress,
            )
        except FileNotFoundError as exc:
            raise CommandError(f"no such file: {exc}")
        except Exception as exc:  # noqa: BLE001 - surface everything to the operator
            raise CommandError(f"ingest failed: {type(exc).__name__}: {exc}")

        s = result.slide
        wall = time.monotonic() - started
        self.stdout.write(self.style.SUCCESS(f"\nSlide {s.id} — {s.name}"))
        self.stdout.write(f"  source        {s.source_path}")
        self.stdout.write(f"  dimensions    {s.width} x {s.height}  (max level {s.max_level})")
        self.stdout.write(
            f"  mpp           {s.mpp_x} x {s.mpp_y}"
            + (f"   objective {s.objective}x" if s.objective else "")
        )
        self.stdout.write(f"  tiles         {result.tile_count}  (expected {result.expected_tiles})")
        self.stdout.write(f"  tile_root     {s.tile_root}")
        self.stdout.write(f"  ingest time   {result.seconds:.1f}s  (wall {wall:.1f}s)")
        self.stdout.write(f"  peak RSS      {result.peak_rss_mb:.0f} MiB")

        if result.peak_rss_mb > 1024:
            self.stdout.write(
                self.style.WARNING(
                    "  peak RSS exceeded 1 GiB — check that the backend streams "
                    "the source (access='sequential')."
                )
            )
