"""The three tile-serving implementations (SPEC.md 5.3 / Phase 6).

naive  — DB per request, streams bytes
cached — Redis-cached metadata, no Postgres, ETag + 304, immutable
xaccel — bodiless 200 + X-Accel-Redirect for nginx to serve

All three must agree on 404 behaviour: an out-of-grid or unknown tile is a
fast empty ``404`` with ``Cache-Control: no-store``.
"""
import tempfile
from pathlib import Path

import pyvips
from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APITestCase

from core import tileserve
from core.ingest import runner
from core.models import Slide


def _tiny_tiff(path: Path, w: int = 700, h: int = 500) -> None:
    pyvips.Image.worley(w, h, cell_size=64).colourspace("srgb").tiffsave(
        str(path), tile=True, pyramid=True, compression="jpeg"
    )


class TileServeTests(APITestCase):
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
        cache.clear()
        self.addCleanup(cache.clear)
        self.slide = runner.ingest_source(str(src), name="ts-fixture").slide
        self.mx = self.slide.max_level

    def _url(self, level, col, row, impl):
        return f"/api/slides/{self.slide.id}/tiles/{level}/{col}_{row}.jpg?impl={impl}"

    # --- each impl serves a real tile ---
    def test_naive_serves_bytes(self):
        r = self.client.get(self._url(self.mx, 0, 0, "naive"))
        self.assertEqual(r.status_code, 200)
        body = b"".join(r.streaming_content)
        self.assertTrue(body.startswith(b"\xff\xd8"))  # JPEG SOI
        self.assertIn("immutable", r["Cache-Control"])

    def test_cached_serves_bytes_with_etag(self):
        r = self.client.get(self._url(self.mx, 0, 0, "cached"))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(b"".join(r.streaming_content).startswith(b"\xff\xd8"))
        self.assertIn("immutable", r["Cache-Control"])
        self.assertTrue(r["ETag"])

    def test_cached_metadata_is_reused_without_a_query(self):
        self.client.get(self._url(self.mx, 0, 0, "cached"))
        with self.assertNumQueries(0):
            r = self.client.get(self._url(self.mx, 1, 0, "cached"))
        self.assertEqual(r.status_code, 200)

    def test_cached_honours_if_none_match_with_304(self):
        first = self.client.get(self._url(self.mx, 0, 0, "cached"))
        etag = first["ETag"]
        r = self.client.get(
            self._url(self.mx, 0, 0, "cached"), HTTP_IF_NONE_MATCH=etag
        )
        self.assertEqual(r.status_code, 304)
        self.assertEqual(r.content, b"")

    def test_xaccel_returns_bodiless_redirect(self):
        r = self.client.get(self._url(self.mx, 0, 0, "xaccel"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b"")
        self.assertEqual(
            r["X-Accel-Redirect"],
            f"/internal/tiles/{self.slide.id}/slide_files/{self.mx}/0_0.jpg",
        )
        self.assertIn("immutable", r["Cache-Control"])
        self.assertTrue(r["ETag"])

    # --- 404 behaviour, all impls ---
    def test_out_of_grid_tile_is_fast_404(self):
        for impl in tileserve.VALID_IMPLS:
            r = self.client.get(self._url(3, 9999, 9999, impl))
            self.assertEqual(r.status_code, 404, impl)
            self.assertEqual(r["Cache-Control"], "no-store", impl)
            body = (
                b"".join(r.streaming_content)
                if getattr(r, "streaming", False)
                else r.content
            )
            self.assertEqual(body, b"", impl)

    def test_unready_slide_is_404_for_all_impls(self):
        Slide.objects.filter(pk=self.slide.id).update(
            status=Slide.Status.PROCESSING
        )
        tileserve.invalidate(self.slide.id)
        for impl in tileserve.VALID_IMPLS:
            r = self.client.get(self._url(self.mx, 0, 0, impl))
            self.assertEqual(r.status_code, 404, impl)

    def test_delete_invalidates_cached_metadata(self):
        self.client.get(self._url(self.mx, 0, 0, "cached"))
        self.assertIsNotNone(tileserve.slide_meta(str(self.slide.id)))
        self.client.delete(f"/api/slides/{self.slide.id}/")
        self.assertIsNone(cache.get(f"tilemeta:{self.slide.id}"))
