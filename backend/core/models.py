import uuid

from django.conf import settings
from django.db import models


class Slide(models.Model):
    """A whole-slide image and its tile pyramid.

    Dimensions and pyramid parameters use the DZI convention throughout:
    level 0 is a 1x1 pixel image and ``max_level`` is full resolution. The
    OpenSlide convention (level 0 = full res) is converted away at the probe
    boundary and never stored here. See SPEC.md 4.2.
    """

    class Status(models.TextChoices):
        PENDING = "pending"
        PROCESSING = "processing"
        READY = "ready"
        FAILED = "failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    source_path = models.CharField(max_length=1024)
    tile_root = models.CharField(max_length=1024, blank=True)

    # Full-resolution pixel dimensions (DZI max level).
    width = models.IntegerField(null=True)
    height = models.IntegerField(null=True)
    max_level = models.IntegerField(null=True)
    tile_size = models.IntegerField(default=256)
    overlap = models.IntegerField(default=1)
    tile_format = models.CharField(max_length=8, default="jpeg")

    mpp_x = models.FloatField(null=True)  # microns per pixel
    mpp_y = models.FloatField(null=True)
    objective = models.FloatField(null=True)  # e.g. 40.0

    backend = models.CharField(max_length=32, default="vips-dzsave")

    # Credit for the source image, shown on the slide card and in the viewer
    # (e.g. the OpenSlide test slide in the public demo). Blank = none needed.
    attribution = models.CharField(max_length=255, blank=True)
    attribution_url = models.URLField(blank=True)

    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    progress = models.FloatField(default=0.0)  # 0..1
    error = models.TextField(blank=True)
    task_id = models.CharField(max_length=64, blank=True)

    tile_count = models.IntegerField(null=True)
    ingest_seconds = models.FloatField(null=True)
    peak_rss_mb = models.FloatField(null=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.name} ({self.status})"


class Annotation(models.Model):
    """A shape drawn on a slide.

    **Geometry is stored in full-resolution (DZI level-0 / max-level) image
    pixel coordinates — never screen coordinates and never level-relative
    coordinates.** This is the single most important invariant in the project:
    a shape drawn at zoom level 12 must land on the same nucleus at level 16 and
    after a refresh. If a zoom level is ever stored next to a coordinate, that
    is a bug. See SPEC.md 5.1.

    ``geometry`` is GeoJSON-shaped:
      polygon / polyline : {"type": "Polygon"|"LineString", "coordinates": [[[x, y], ...]]}
      rectangle / ellipse: {"type": "Rectangle"|"Ellipse", "coordinates": [[x0, y0], [x1, y1]]}
      point              : {"type": "Point", "coordinates": [x, y]}

    ``bbox_*`` is derived from ``geometry`` on save and indexed so the list
    endpoint's ``?bbox=`` filter is a cheap query, not a full scan.
    """

    class Kind(models.TextChoices):
        POLYGON = "polygon"
        RECTANGLE = "rectangle"
        ELLIPSE = "ellipse"
        POINT = "point"
        POLYLINE = "polyline"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    slide = models.ForeignKey(
        Slide, related_name="annotations", on_delete=models.CASCADE
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)
    geometry = models.JSONField()  # ALWAYS level-0 image coordinates
    label = models.CharField(max_length=128, blank=True)
    color = models.CharField(max_length=9, default="#22D3EE")
    notes = models.TextField(blank=True)

    bbox_x0 = models.FloatField(default=0.0)
    bbox_y0 = models.FloatField(default=0.0)
    bbox_x1 = models.FloatField(default=0.0)
    bbox_y1 = models.FloatField(default=0.0)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    # Public demo only: the anonymous ``wsi_sid`` cookie of the visitor who drew
    # it. NULL = seeded / not demo-scoped, visible to everyone and read-only in
    # DEMO_MODE. ``purge_demo_annotations`` deletes old non-NULL rows.
    owner_sid = models.CharField(max_length=64, null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["slide", "kind"]),
            models.Index(fields=["slide", "bbox_x0", "bbox_x1"]),
        ]

    def recompute_bbox(self) -> None:
        coords = _flatten_coords(self.geometry.get("coordinates", []))
        if not coords:
            return
        xs = [c[0] for c in coords]
        ys = [c[1] for c in coords]
        self.bbox_x0, self.bbox_x1 = min(xs), max(xs)
        self.bbox_y0, self.bbox_y1 = min(ys), max(ys)

    def save(self, *args, **kwargs):
        self.recompute_bbox()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.kind} on {self.slide_id}"


def _flatten_coords(node) -> list[list[float]]:
    """GeoJSON coordinates nest to different depths by type; walk to the [x, y] pairs."""
    if not isinstance(node, list):
        return []
    if len(node) == 2 and all(isinstance(v, (int, float)) for v in node):
        return [node]
    out: list[list[float]] = []
    for child in node:
        out.extend(_flatten_coords(child))
    return out
