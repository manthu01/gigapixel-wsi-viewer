from rest_framework import serializers

from .geometry import GeometryError, validate_geometry
from .ingest.backends import list_backends
from .middleware import visitor_sid
from .models import Annotation, Slide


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
    attributionUrl = serializers.URLField(source="attribution_url", read_only=True)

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
            "attribution",
            "attributionUrl",
        ]

    def _base(self, obj) -> str:
        return f"/api/slides/{obj.id}"

    def get_tileUrlTemplate(self, obj) -> str:
        return f"{self._base(obj)}/tiles/{{level}}/{{col}}_{{row}}.jpg"

    def get_dziUrl(self, obj) -> str:
        return f"{self._base(obj)}/slide.dzi"

    def get_thumbnailUrl(self, obj) -> str:
        return f"{self._base(obj)}/thumbnail.jpg"


class AnnotationSerializer(serializers.ModelSerializer):
    """Annotation geometry is always level-0 image pixels (SPEC.md 5.1)."""

    bbox = serializers.SerializerMethodField()
    # False for annotations this visitor may not change: in DEMO_MODE, the
    # seeded ones (another visitor's are never listed at all).
    editable = serializers.SerializerMethodField()

    class Meta:
        model = Annotation
        fields = [
            "id",
            "slide",
            "kind",
            "geometry",
            "label",
            "color",
            "notes",
            "bbox",
            "editable",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "slide", "bbox", "editable", "created_at", "updated_at"]

    def get_bbox(self, obj) -> list[float]:
        return [obj.bbox_x0, obj.bbox_y0, obj.bbox_x1, obj.bbox_y1]

    def get_editable(self, obj) -> bool:
        request = self.context.get("request")
        sid = visitor_sid(request) if request is not None else None
        if sid is None:
            return True  # not demo mode
        return obj.owner_sid == sid

    def validate(self, attrs):
        kind = attrs.get("kind") or getattr(self.instance, "kind", None)
        geometry = attrs.get("geometry")
        if geometry is not None:
            try:
                attrs["geometry"] = validate_geometry(kind, geometry)
            except GeometryError as exc:
                raise serializers.ValidationError({"geometry": str(exc)})
        return attrs
