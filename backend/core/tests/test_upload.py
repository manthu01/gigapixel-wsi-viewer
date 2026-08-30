"""Async ingestion: upload endpoint, retry, stale-redelivery guard (SPEC.md 5.4)."""
import tempfile
from pathlib import Path
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.test import APITestCase

from core.models import Slide


@override_settings()
class UploadEndpointTests(APITestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._ctx = override_settings(UPLOAD_ROOT=self._tmp.name)
        self._ctx.enable()
        self.addCleanup(self._ctx.disable)

    def test_upload_creates_pending_row_and_dispatches_ingest(self):
        upload = SimpleUploadedFile("CMU-1.svs", b"\x00" * 4096)
        with mock.patch("core.views.ingest_slide.delay") as delay:
            delay.return_value = mock.Mock(id="task-123")
            r = self.client.post("/api/slides/", {"file": upload, "name": "CMU-1"})

        self.assertEqual(r.status_code, 202)
        self.assertEqual(r.data["status"], "pending")
        slide = Slide.objects.get(pk=r.data["id"])
        self.assertEqual(slide.status, Slide.Status.PENDING)
        self.assertEqual(slide.task_id, "task-123")
        # file streamed to <UPLOAD_ROOT>/<id>/CMU-1.svs
        saved = Path(self._tmp.name) / str(slide.id) / "CMU-1.svs"
        self.assertTrue(saved.is_file())
        self.assertEqual(saved.read_bytes(), b"\x00" * 4096)
        delay.assert_called_once_with(str(slide.id))

    def test_upload_defaults_name_to_filename_stem(self):
        with mock.patch("core.views.ingest_slide.delay") as delay:
            delay.return_value = mock.Mock(id="t")
            r = self.client.post(
                "/api/slides/", {"file": SimpleUploadedFile("slide-42.tif", b"x")}
            )
        self.assertEqual(Slide.objects.get(pk=r.data["id"]).name, "slide-42")

    def test_retry_redispatches_a_failed_slide(self):
        slide = Slide.objects.create(
            name="broken", source_path="/nope", status=Slide.Status.FAILED,
            error="boom",
        )
        with mock.patch("core.views.ingest_slide.delay") as delay:
            delay.return_value = mock.Mock(id="retry-task")
            r = self.client.post(f"/api/slides/{slide.id}/retry/")
        self.assertEqual(r.status_code, 202)
        slide.refresh_from_db()
        self.assertEqual(slide.status, Slide.Status.PENDING)
        self.assertEqual(slide.task_id, "retry-task")
        self.assertEqual(slide.error, "")

    def test_retry_conflicts_while_processing(self):
        slide = Slide.objects.create(
            name="busy", source_path="/x", status=Slide.Status.PROCESSING,
        )
        with mock.patch("core.views.ingest_slide.delay"):
            r = self.client.post(f"/api/slides/{slide.id}/retry/")
        self.assertEqual(r.status_code, 409)

    def test_delete_removes_the_upload_directory(self):
        slide = Slide.objects.create(name="d", source_path="/x")
        updir = Path(self._tmp.name) / str(slide.id)
        updir.mkdir()
        (updir / "src.tif").write_bytes(b"x")
        r = self.client.delete(f"/api/slides/{slide.id}/")
        self.assertEqual(r.status_code, 204)
        self.assertFalse(updir.exists())


class StaleRedeliveryGuardTests(APITestCase):
    def test_task_skips_a_slide_already_finished_by_a_later_dispatch(self):
        from core.tasks import ingest_slide

        slide = Slide.objects.create(
            name="done", source_path="/x", status=Slide.Status.READY,
            task_id="the-redispatch-task",
        )
        # A stale redelivery arrives with the ORIGINAL task id.
        with mock.patch("core.tasks.run_ingest_for_slide") as run:
            result = ingest_slide.apply(
                args=[str(slide.id)], task_id="original-crashed-task"
            ).get()
        run.assert_not_called()
        self.assertEqual(result["skipped"], "already ready")
