"""API surface: metadata, tiles, thumbnail, delete (SPEC.md 5.2/5.3)."""
import tempfile
from pathlib import Path

import pyvips
from django.test import override_settings
from rest_framework.test import APITestCase

from core.ingest import runner
from core.models import Slide


def _tiny_tiff(path: Path, w: int = 700, h: int = 500) -> None:
    pyvips.Image.worley(w, h, cell_size=64).colourspace("srgb").tiffsave(
        str(path), tile=True, pyramid=True, compression="jpeg"
    )


class ApiTests(APITestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        (root / "slides").mkdir()
        src = root / "src.tif"
        _tiny_tiff(src)
        self._ctx = override_settings(TILE_ROOT=str(root / "slides"))
        self._ctx.enable()
        self.addCleanup(self._ctx.disable)
        self.slide = runner.ingest_source(str(src), name="api-fixture").slide

    def test_list_is_paginated_and_camelcase(self):
        r = self.client.get("/api/slides/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("results", r.data)
        row = r.data["results"][0]
        self.assertEqual(row["maxLevel"], self.slide.max_level)
        self.assertTrue(row["tileUrlTemplate"].endswith("/tiles/{level}/{col}_{row}.jpg"))

    def test_detail_bootstraps_the_viewer(self):
        r = self.client.get(f"/api/slides/{self.slide.id}/")
        self.assertEqual(r.status_code, 200)
        for key in ("width", "height", "maxLevel", "tileSize", "overlap", "dziUrl"):
            self.assertIn(key, r.data)

    def test_dzi_descriptor_served(self):
        r = self.client.get(f"/api/slides/{self.slide.id}/slide.dzi")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"<Image", b"".join(r.streaming_content))

    def test_tile_served_with_immutable_cache(self):
        r = self.client.get(
            f"/api/slides/{self.slide.id}/tiles/{self.slide.max_level}/0_0.jpg?impl=cached"
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "image/jpeg")
        self.assertIn("immutable", r["Cache-Control"])

    def test_missing_tile_is_a_fast_empty_404(self):
        r = self.client.get(f"/api/slides/{self.slide.id}/tiles/5/9999_9999.jpg")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r["Cache-Control"], "no-store")
        body = b"".join(r.streaming_content) if r.streaming else r.content
        self.assertEqual(body, b"")

    def test_tile_for_unknown_slide_is_404(self):
        r = self.client.get(
            "/api/slides/00000000-0000-0000-0000-000000000000/tiles/0/0_0.jpg"
        )
        self.assertEqual(r.status_code, 404)

    def test_tile_for_unready_slide_is_404(self):
        self.slide.status = Slide.Status.PROCESSING
        self.slide.save(update_fields=["status"])
        r = self.client.get(f"/api/slides/{self.slide.id}/tiles/{self.slide.max_level}/0_0.jpg")
        self.assertEqual(r.status_code, 404)

    def test_thumbnail_full_and_resized(self):
        full = self.client.get(f"/api/slides/{self.slide.id}/thumbnail.jpg")
        self.assertEqual(full.status_code, 200)
        small = self.client.get(f"/api/slides/{self.slide.id}/thumbnail.jpg?max=64")
        self.assertEqual(small.status_code, 200)
        small_body = small.content
        img = pyvips.Image.new_from_buffer(small_body, "")
        self.assertLessEqual(max(img.width, img.height), 64)

    def test_delete_removes_row_and_pyramid(self):
        tile_root = Path(self.slide.tile_root)
        self.assertTrue(tile_root.exists())
        r = self.client.delete(f"/api/slides/{self.slide.id}/")
        self.assertEqual(r.status_code, 204)
        self.assertFalse(Slide.objects.filter(pk=self.slide.id).exists())
        self.assertFalse(tile_root.exists())
