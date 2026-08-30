from rest_framework import serializers

from .ingest.backends import list_backends
from .models import Slide


class SlideUploadSerializer(serializers.Serializer):
    """Multipart slide upload. `file` is the source image; ingestion is async."""

    file = serializers.FileField(write_only=True)
    name = serializers.CharField(required=False, allow_blank=True, max_length=255)
    backend = serializers.ChoiceField(
        choices=list_backends(), default="vips-dzsave", required=False
    )
    tile_size = serializers.IntegerField(default=256, min_value=64, max_value=1024)
    overlap = serializers.IntegerField(default=1, min_value=0, max_value=8)


class SlideSerializer(serializers.ModelSerializer):
    """Everything the viewer needs to bootstrap in one call (SPEC.md 5.2).

    Field names are camelCase on the wire to match the pyramid descriptor in the
    spec and the conventions of the TypeScript client.
    """

    maxLevel = serializers.IntegerField(source="max_level", read_only=True)
    tileSize = serializers.IntegerField(source="tile_size", read_only=True)
    format = serializers.CharField(source="tile_format", read_only=True)
    mppX = serializers.FloatField(source="mpp_x", read_only=True)
    mppY = serializers.FloatField(source="mpp_y", read_only=True)
    tileUrlTemplate = serializers.SerializerMethodField()
    dziUrl = serializers.SerializerMethodField()
    thumbnailUrl = serializers.SerializerMethodField()

    class Meta:
        model = Slide
        fields = [
            "id",
            "name",
            "status",
            "progress",
            "error",
            "width",
            "height",
            "maxLevel",
            "tileSize",
            "overlap",
            "format",
            "mppX",
            "mppY",
            "objective",
            "backend",
            "tile_count",
            "ingest_seconds",
            "peak_rss_mb",
            "created_at",
            "tileUrlTemplate",
            "dziUrl",
            "thumbnailUrl",
        ]

    def _base(self, obj) -> str:
        return f"/api/slides/{obj.id}"

    def get_tileUrlTemplate(self, obj) -> str:
        return f"{self._base(obj)}/tiles/{{level}}/{{col}}_{{row}}.jpg"

    def get_dziUrl(self, obj) -> str:
        return f"{self._base(obj)}/slide.dzi"

    def get_thumbnailUrl(self, obj) -> str:
        return f"{self._base(obj)}/thumbnail.jpg"
