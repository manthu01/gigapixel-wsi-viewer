"""Annotations: geometry invariant, bbox filter, CRUD (SPEC.md 5.1/5.2)."""
from rest_framework.test import APITestCase

from core.models import Annotation, Slide


class AnnotationApiTests(APITestCase):
    def setUp(self):
        self.slide = Slide.objects.create(
            name="s", source_path="/x", width=46000, height=32914, max_level=16,
            status=Slide.Status.READY,
        )
        self.url = f"/api/slides/{self.slide.id}/annotations/"

    def _poly(self, pts, **extra):
        return {
            "kind": "polygon",
            "geometry": {"type": "Polygon", "coordinates": [pts]},
            **extra,
        }

    def test_create_stores_geometry_verbatim_in_level0_coords(self):
        pts = [[12043, 8891], [12100, 8930], [12000, 9000]]
        r = self.client.post(self.url, self._poly(pts, label="n"), format="json")
        self.assertEqual(r.status_code, 201)
        a = Annotation.objects.get(pk=r.data["id"])
        self.assertEqual(a.geometry["coordinates"][0], [[12043.0, 8891.0], [12100.0, 8930.0], [12000.0, 9000.0]])
        self.assertEqual(a.slide_id, self.slide.id)
        # bbox derived and stored
        self.assertEqual(r.data["bbox"], [12000.0, 8891.0, 12100.0, 9000.0])

    def test_rectangle_corners_are_normalised(self):
        r = self.client.post(
            self.url,
            {"kind": "rectangle", "geometry": {"type": "Rectangle", "coordinates": [[20000, 15000], [19000, 14000]]}},
            format="json",
        )
        self.assertEqual(r.status_code, 201)
        self.assertEqual(
            r.data["geometry"]["coordinates"], [[19000.0, 14000.0], [20000.0, 15000.0]]
        )

    def test_polygon_needs_three_points(self):
        r = self.client.post(self.url, self._poly([[1, 2], [3, 4]]), format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("geometry", r.data)

    def test_non_finite_coordinate_rejected(self):
        r = self.client.post(
            self.url,
            {"kind": "point", "geometry": {"type": "Point", "coordinates": [1, "nan"]}},
            format="json",
        )
        self.assertEqual(r.status_code, 400)

    def test_bbox_filter_matches_only_overlapping(self):
        self.client.post(self.url, self._poly([[100, 100], [200, 100], [150, 200]]), format="json")
        self.client.post(self.url, self._poly([[30000, 20000], [31000, 20000], [30500, 21000]]), format="json")

        near = self.client.get(self.url, {"bbox": "0,0,500,500"})
        self.assertEqual(len(near.data), 1)
        far = self.client.get(self.url, {"bbox": "40000,40000,41000,41000"})
        self.assertEqual(len(far.data), 0)
        both = self.client.get(self.url, {"bbox": "0,0,32914,32914"})
        self.assertEqual(len(both.data), 2)

    def test_patch_updates_geometry_and_recomputes_bbox(self):
        a = self.client.post(self.url, self._poly([[0, 0], [10, 0], [5, 10]]), format="json").data
        r = self.client.patch(
            f"/api/annotations/{a['id']}/",
            {"geometry": {"type": "Polygon", "coordinates": [[[500, 500], [700, 500], [600, 900]]]}, "label": "moved"},
            format="json",
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["label"], "moved")
        self.assertEqual(r.data["bbox"], [500.0, 500.0, 700.0, 900.0])

    def test_delete(self):
        a = self.client.post(self.url, self._poly([[0, 0], [10, 0], [5, 10]]), format="json").data
        r = self.client.delete(f"/api/annotations/{a['id']}/")
        self.assertEqual(r.status_code, 204)
        self.assertFalse(Annotation.objects.filter(pk=a["id"]).exists())

    def test_annotations_are_scoped_to_their_slide(self):
        other = Slide.objects.create(name="o", source_path="/y", status=Slide.Status.READY)
        self.client.post(self.url, self._poly([[0, 0], [10, 0], [5, 10]]), format="json")
        r = self.client.get(f"/api/slides/{other.id}/annotations/")
        self.assertEqual(len(r.data), 0)

    def test_list_is_not_paginated(self):
        for i in range(30):
            self.client.post(self.url, self._poly([[i, 0], [i + 5, 0], [i, 5]]), format="json")
        r = self.client.get(self.url)
        self.assertIsInstance(r.data, list)
        self.assertEqual(len(r.data), 30)
