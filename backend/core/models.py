import uuid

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
