from rest_framework import serializers

from .models import Slide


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
