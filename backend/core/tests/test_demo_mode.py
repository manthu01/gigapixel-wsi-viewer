"""Public demo mode (DEPLOY_DEMO_SPEC.md Phase 1).

Uploads, slide deletes and retries are refused; annotations are scoped to the
anonymous ``wsi_sid`` cookie, capped per visitor, throttled, and purged.
"""
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from core.models import Annotation, Slide

# Throttle counters live in the cache; keep them per-test and off the dev Redis.
LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

SID_A = "a" * 32
SID_B = "b" * 32


def _poly(x=0):
    return {
        "kind": "polygon",
        "geometry": {"type": "Polygon", "coordinates": [[[x, 0], [x + 10, 0], [x + 5, 10]]]},
    }


def _visitor(sid: str | None = None) -> APIClient:
    c = APIClient()
    if sid:
        c.cookies["wsi_sid"] = sid
    return c


class _DemoBase(APITestCase):
    def setUp(self):
        self._ctx = override_settings(DEMO_MODE=True, CACHES=LOCMEM)
        self._ctx.enable()
        self.addCleanup(self._ctx.disable)
        from django.core.cache import cache

        cache.clear()
        self.slide = Slide.objects.create(
            name="demo", source_path="/x", width=46000, height=32914, max_level=16,
            status=Slide.Status.READY,
        )
        self.url = f"/api/slides/{self.slide.id}/annotations/"


class DemoSlideLockdownTests(_DemoBase):
    def test_upload_is_403_with_the_demo_message(self):
        with mock.patch("core.views.ingest_slide.delay") as delay:
            r = self.client.post(
                "/api/slides/", {"file": SimpleUploadedFile("CMU-1.svs", b"\x00" * 64)}
            )
        self.assertEqual(r.status_code, 403)
        self.assertIn("Uploads are disabled in the public demo", r.data["detail"])
        delay.assert_not_called()
        self.assertEqual(Slide.objects.count(), 1)  # only the setUp slide

    def test_slide_delete_is_403_and_keeps_the_slide(self):
        r = self.client.delete(f"/api/slides/{self.slide.id}/")
        self.assertEqual(r.status_code, 403)
        self.assertTrue(Slide.objects.filter(pk=self.slide.id).exists())

    def test_retry_is_403(self):
        Slide.objects.filter(pk=self.slide.id).update(status=Slide.Status.FAILED)
        with mock.patch("core.views.ingest_slide.delay") as delay:
            r = self.client.post(f"/api/slides/{self.slide.id}/retry/")
        self.assertEqual(r.status_code, 403)
        delay.assert_not_called()

    def test_reads_still_work(self):
        self.assertEqual(self.client.get("/api/slides/").status_code, 200)
        self.assertEqual(self.client.get(f"/api/slides/{self.slide.id}/").status_code, 200)

    def test_config_reports_demo_mode_and_issues_the_cookie(self):
        r = self.client.get("/api/config/")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data["demoMode"])
        self.assertEqual(r.data["annotationCap"], 50)
        cookie = r.cookies["wsi_sid"]
        self.assertRegex(cookie.value, r"^[0-9a-f]{32}$")
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")

    def test_tiles_never_carry_the_cookie(self):
        # A public, immutable response with Set-Cookie could be cached and
        # replayed to another visitor; the cookie is issued lazily so it isn't.
        r = self.client.get(f"/api/slides/{self.slide.id}/tiles/0/0_0.jpg")
        self.assertNotIn("wsi_sid", r.cookies)


class DemoAnnotationScopingTests(_DemoBase):
    def test_visitor_a_cannot_see_visitor_b_annotations(self):
        a, b = _visitor(SID_A), _visitor(SID_B)
        ra = a.post(self.url, _poly(0), format="json")
        rb = b.post(self.url, _poly(100), format="json")
        self.assertEqual(ra.status_code, 201)
        self.assertEqual(rb.status_code, 201)

        seen_by_a = {x["id"] for x in a.get(self.url).data}
        seen_by_b = {x["id"] for x in b.get(self.url).data}
        self.assertEqual(seen_by_a, {ra.data["id"]})
        self.assertEqual(seen_by_b, {rb.data["id"]})

        # Owner stored server-side, never sent to the client.
        self.assertEqual(Annotation.objects.get(pk=ra.data["id"]).owner_sid, SID_A)
        self.assertNotIn("owner_sid", ra.data)
        self.assertTrue(ra.data["editable"])

    def test_other_visitors_annotation_is_404_for_read_and_write(self):
        mine = _visitor(SID_A).post(self.url, _poly(), format="json").data
        b = _visitor(SID_B)
        detail = f"/api/annotations/{mine['id']}/"
        self.assertEqual(b.get(detail).status_code, 404)
        self.assertEqual(b.patch(detail, {"label": "x"}, format="json").status_code, 404)
        self.assertEqual(b.delete(detail).status_code, 404)
        self.assertTrue(Annotation.objects.filter(pk=mine["id"]).exists())

    def test_owner_can_edit_and_delete_their_own(self):
        a = _visitor(SID_A)
        mine = a.post(self.url, _poly(), format="json").data
        detail = f"/api/annotations/{mine['id']}/"
        self.assertEqual(a.patch(detail, {"label": "mine"}, format="json").status_code, 200)
        self.assertEqual(a.delete(detail).status_code, 204)

    def test_seeded_annotations_are_visible_to_all_and_read_only(self):
        seeded = Annotation.objects.create(slide=self.slide, **_poly(500))  # no owner
        for sid in (SID_A, SID_B):
            c = _visitor(sid)
            listed = c.get(self.url).data
            self.assertEqual([x["id"] for x in listed], [str(seeded.id)])
            self.assertFalse(listed[0]["editable"])
            detail = f"/api/annotations/{seeded.id}/"
            self.assertEqual(c.patch(detail, {"label": "x"}, format="json").status_code, 403)
            self.assertEqual(c.delete(detail).status_code, 403)
        self.assertTrue(Annotation.objects.filter(pk=seeded.id).exists())

    def test_first_write_without_a_cookie_gets_one_and_owns_the_shape(self):
        c = _visitor()
        r = c.post(self.url, _poly(), format="json")
        self.assertEqual(r.status_code, 201)
        sid = r.cookies["wsi_sid"].value
        self.assertEqual(Annotation.objects.get(pk=r.data["id"]).owner_sid, sid)
        # APIClient keeps the cookie, so the same visitor sees it next time.
        self.assertEqual(len(c.get(self.url).data), 1)

    def test_forged_malformed_cookie_is_replaced(self):
        c = _visitor("not-a-sid")
        r = c.post(self.url, _poly(), format="json")
        self.assertEqual(r.status_code, 201)
        self.assertNotEqual(Annotation.objects.get(pk=r.data["id"]).owner_sid, "not-a-sid")

    def test_cap_of_50_per_visitor(self):
        Annotation.objects.bulk_create(
            [Annotation(slide=self.slide, owner_sid=SID_A, **_poly(i)) for i in range(50)]
        )
        r = _visitor(SID_A).post(self.url, _poly(), format="json")
        self.assertEqual(r.status_code, 403)
        self.assertIn("limit", r.data["detail"])
        # The cap is per visitor, not global.
        self.assertEqual(_visitor(SID_B).post(self.url, _poly(), format="json").status_code, 201)


class DemoThrottleTests(_DemoBase):
    @override_settings(ANNOTATION_CREATE_RATE="3/min")
    def test_annotation_creates_are_rate_limited_per_ip(self):
        a, b = _visitor(SID_A), _visitor(SID_B)
        for i in range(3):
            self.assertEqual(a.post(self.url, _poly(i), format="json").status_code, 201)
        # Same IP (both test clients are 127.0.0.1): new cookie doesn't reset it.
        self.assertEqual(b.post(self.url, _poly(9), format="json").status_code, 429)

    @override_settings(ANNOTATION_CREATE_RATE="1/min")
    def test_reads_and_tiles_are_not_throttled(self):
        a = _visitor(SID_A)
        a.post(self.url, _poly(), format="json")
        for _ in range(20):
            self.assertEqual(a.get(self.url).status_code, 200)
            self.assertNotEqual(
                a.get(f"/api/slides/{self.slide.id}/tiles/16/0_0.jpg").status_code, 429
            )

    @override_settings(ANNOTATION_EDIT_RATE="2/min")
    def test_edits_are_rate_limited(self):
        a = _visitor(SID_A)
        mine = a.post(self.url, _poly(), format="json").data
        detail = f"/api/annotations/{mine['id']}/"
        self.assertEqual(a.patch(detail, {"label": "1"}, format="json").status_code, 200)
        self.assertEqual(a.patch(detail, {"label": "2"}, format="json").status_code, 200)
        self.assertEqual(a.patch(detail, {"label": "3"}, format="json").status_code, 429)


class PurgeDemoAnnotationsTests(_DemoBase):
    def test_deletes_only_visitor_annotations_older_than_24h(self):
        old_visitor = Annotation.objects.create(slide=self.slide, owner_sid=SID_A, **_poly(0))
        new_visitor = Annotation.objects.create(slide=self.slide, owner_sid=SID_A, **_poly(1))
        old_seeded = Annotation.objects.create(slide=self.slide, **_poly(2))
        two_days_ago = timezone.now() - timedelta(hours=48)
        Annotation.objects.filter(pk__in=[old_visitor.pk, old_seeded.pk]).update(
            created_at=two_days_ago
        )

        out = StringIO()
        call_command("purge_demo_annotations", stdout=out)

        remaining = set(Annotation.objects.values_list("pk", flat=True))
        self.assertEqual(remaining, {new_visitor.pk, old_seeded.pk})
        self.assertIn("deleted 1", out.getvalue())

    def test_dry_run_deletes_nothing(self):
        a = Annotation.objects.create(slide=self.slide, owner_sid=SID_A, **_poly())
        Annotation.objects.filter(pk=a.pk).update(created_at=timezone.now() - timedelta(days=3))
        out = StringIO()
        call_command("purge_demo_annotations", "--dry-run", stdout=out)
        self.assertTrue(Annotation.objects.filter(pk=a.pk).exists())
        self.assertIn("would delete 1", out.getvalue())


@override_settings(DEMO_MODE=False, CACHES=LOCMEM)
class NonDemoModeUnchangedTests(APITestCase):
    def test_no_cookie_no_scoping_everything_editable(self):
        slide = Slide.objects.create(name="s", source_path="/x", status=Slide.Status.READY)
        url = f"/api/slides/{slide.id}/annotations/"
        r = _visitor(SID_A).post(url, _poly(), format="json")
        self.assertEqual(r.status_code, 201)
        self.assertNotIn("wsi_sid", r.cookies)
        self.assertIsNone(Annotation.objects.get(pk=r.data["id"]).owner_sid)
        listed = _visitor(SID_B).get(url).data
        self.assertEqual(len(listed), 1)
        self.assertTrue(listed[0]["editable"])
        cfg = self.client.get("/api/config/").data
        self.assertFalse(cfg["demoMode"])
        self.assertIsNone(cfg["annotationCap"])
