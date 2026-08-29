"""Ingestion orchestration: failure cleanup and idempotency (SPEC.md 5.4)."""
import tempfile
from pathlib import Path
from unittest import mock

import pyvips
from django.test import TestCase, override_settings

from core.ingest import runner
from core.models import Slide


def _tiny_tiff(path: Path, w: int = 900, h: int = 700) -> None:
    img = pyvips.Image.worley(w, h, cell_size=64).colourspace("srgb")
    img.tiffsave(str(path), tile=True, pyramid=True, compression="jpeg")


class IngestCleanupTests(TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tile_root = Path(self._tmp.name) / "slides"
        self.tile_root.mkdir(parents=True)
        self.src = Path(self._tmp.name) / "src.tif"
        _tiny_tiff(self.src)
        self._ctx = override_settings(TILE_ROOT=str(self.tile_root))
        self._ctx.enable()
        self.addCleanup(self._ctx.disable)
        self.addCleanup(self._tmp.cleanup)

    def test_successful_ingest_writes_ready_row_and_pyramid(self):
        result = runner.ingest_source(str(self.src), name="ok")
        slide = result.slide
        self.assertEqual(slide.status, Slide.Status.READY)
        self.assertEqual(slide.progress, 1.0)
        self.assertEqual(result.tile_count, result.expected_tiles)
        self.assertTrue((self.tile_root / str(slide.id) / "slide.dzi").exists())
        self.assertLess(result.peak_rss_mb, 1024)

    def test_failed_generation_leaves_failed_row_and_no_orphan_tiles(self):
        boom = mock.Mock(side_effect=RuntimeError("dzsave exploded"))
        with mock.patch.object(runner, "get_backend") as gb:
            gb.return_value.name = "vips-dzsave"
            gb.return_value.generate = boom
            with self.assertRaises(RuntimeError):
                runner.ingest_source(str(self.src), name="doomed")

        slide = Slide.objects.get(name="doomed")
        self.assertEqual(slide.status, Slide.Status.FAILED)
        self.assertIn("dzsave exploded", slide.error)
        self.assertEqual(slide.tile_root, "")
        # No leftover tile directory for this slide.
        self.assertFalse((self.tile_root / str(slide.id)).exists())

    def test_force_reingest_overwrites_a_half_written_pyramid(self):
        first = runner.ingest_source(str(self.src), name="v1")
        target = self.tile_root / str(first.slide.id)
        # Simulate a crashed run: garbage left in the slide's directory.
        (target / "slide_files" / "99").mkdir(parents=True, exist_ok=True)
        (target / "slide_files" / "99" / "0_0.jpg").write_bytes(b"junk")

        storage = runner.get_storage()
        with self.assertRaises(FileExistsError):
            storage.prepare(first.slide.id, force=False)
        cleaned = storage.prepare(first.slide.id, force=True)
        self.assertTrue(cleaned.exists())
        self.assertEqual(list(cleaned.iterdir()), [])
