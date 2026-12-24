"""``setup_demo`` (DEPLOY_DEMO_SPEC.md Phase 3).

Fixture generation, the CMU-1 download and the pyramid build are mocked; what's
tested is the orchestration: idempotency, display order, seeding, credits and
checksum handling.
"""
import io
import tempfile
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from core.demo_content import DEMO_SLIDES
from core.models import Annotation, Slide

CMD = "core.management.commands.setup_demo"


def _fake_ingest(args):
    """Stand-in for ingest_slide.apply: mark the row ready with real-ish dims."""
    Slide.objects.filter(pk=args[0]).update(
        status=Slide.Status.READY, progress=1.0, width=46000, height=32914, max_level=16
    )


class SetupDemoTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        ctx = override_settings(TILE_ROOT=self.root / "slides", UPLOAD_ROOT=self.root / "uploads")
        ctx.enable()
        self.addCleanup(ctx.disable)

        def fake_source(_self, spec, src_dir):
            p = src_dir / spec.filename
            p.write_bytes(b"x")
            return p

        for target, kw in (
            (f"{CMD}.Command._ensure_source", {"autospec": True, "side_effect": fake_source}),
            (f"{CMD}.ingest_slide.apply", {"side_effect": _fake_ingest}),
            (f"{CMD}.ingest_slide.delay", {}),
        ):
            p = mock.patch(target, **kw)
            self.addCleanup(p.stop)
            setattr(self, target.rsplit(".", 1)[-1], p.start())

    def run_cmd(self, *args):
        out = io.StringIO()
        call_command("setup_demo", "--sync", *args, stdout=out)
        return out.getvalue()

    def test_ingests_every_demo_slide_and_seeds_unowned_read_only_examples(self):
        self.run_cmd()
        self.assertEqual(Slide.objects.count(), len(DEMO_SLIDES))
        for spec in DEMO_SLIDES:
            slide = Slide.objects.get(name=spec.name)
            self.assertEqual(slide.status, Slide.Status.READY)
            anns = Annotation.objects.filter(slide=slide)
            self.assertEqual(anns.count(), len(spec.annotations))
            self.assertFalse(anns.exclude(owner_sid__isnull=True).exists())
            # Fractions became level-0 pixels inside the slide.
            for a in anns:
                self.assertTrue(0 <= a.bbox_x0 <= a.bbox_x1 <= slide.width)
                self.assertTrue(0 <= a.bbox_y0 <= a.bbox_y1 <= slide.height)

    def test_list_order_matches_demo_content_order(self):
        self.run_cmd()
        self.assertEqual(
            list(Slide.objects.values_list("name", flat=True)),  # newest first
            [s.name for s in DEMO_SLIDES],
        )

    def test_real_slide_is_credited(self):
        self.run_cmd()
        cmu = Slide.objects.get(name=DEMO_SLIDES[0].name)
        self.assertIn("OpenSlide", cmu.attribution)
        self.assertIn("CC0", cmu.attribution)
        self.assertTrue(cmu.attribution_url.startswith("https://openslide.cs.cmu.edu/"))

    def test_rerun_is_a_no_op(self):
        self.run_cmd()
        n_ann = Annotation.objects.count()
        self.apply.reset_mock()
        out = self.run_cmd()
        self.apply.assert_not_called()
        self.assertEqual(Annotation.objects.count(), n_ann)
        self.assertIn("already ready", out)

    def test_reseed_replaces_examples_but_keeps_visitor_annotations(self):
        self.run_cmd()
        slide = Slide.objects.get(name=DEMO_SLIDES[1].name)
        visitor = Annotation.objects.create(
            slide=slide, kind="point", geometry={"type": "Point", "coordinates": [1, 1]},
            owner_sid="a" * 32,
        )
        before = set(Annotation.objects.filter(owner_sid__isnull=True).values_list("pk", flat=True))
        self.run_cmd("--reseed")
        after = set(Annotation.objects.filter(owner_sid__isnull=True).values_list("pk", flat=True))
        self.assertEqual(len(after), len(before))
        self.assertFalse(before & after)
        self.assertTrue(Annotation.objects.filter(pk=visitor.pk).exists())

    def test_skip_download_leaves_out_cmu1(self):
        self.run_cmd("--skip-download")
        self.assertFalse(Slide.objects.filter(name=DEMO_SLIDES[0].name).exists())
        self.assertEqual(Slide.objects.count(), len(DEMO_SLIDES) - 1)

    def test_failed_ingest_is_reported_and_retried_on_rerun(self):
        def fail(args):
            Slide.objects.filter(pk=args[0]).update(status=Slide.Status.FAILED, error="boom")

        self.apply.side_effect = fail
        with self.assertRaisesRegex(CommandError, "not ready"):
            self.run_cmd("--only", "synthetic-he")
        self.apply.side_effect = _fake_ingest
        self.run_cmd("--only", "synthetic-he")
        self.assertEqual(Slide.objects.filter(name=DEMO_SLIDES[1].name).count(), 1)
        self.assertEqual(Slide.objects.get(name=DEMO_SLIDES[1].name).status, Slide.Status.READY)

    def test_queues_on_celery_without_sync(self):
        def finish_later(sid):
            _fake_ingest((sid,))

        self.delay.side_effect = finish_later
        call_command("setup_demo", "--only", "synthetic-1p5gp", stdout=io.StringIO())
        self.delay.assert_called_once()
        self.apply.assert_not_called()


class DownloadChecksumTests(TestCase):
    def test_mismatched_download_is_discarded(self):
        from core.management.commands.setup_demo import Command

        with tempfile.TemporaryDirectory() as tmp:
            resp = mock.MagicMock()
            resp.__enter__.return_value = resp
            resp.headers = {"Content-Length": "3"}
            resp.read.side_effect = [b"bad", b""]
            with mock.patch(f"{CMD}.urllib.request.urlopen", return_value=resp):
                cmd = Command(stdout=io.StringIO())
                with self.assertRaisesRegex(CommandError, "checksum mismatch"):
                    cmd._ensure_source(DEMO_SLIDES[0], Path(tmp))
            self.assertEqual(list(Path(tmp).iterdir()), [])
