from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("slides", views.SlideViewSet, basename="slide")

urlpatterns = [
    path("health/", views.health, name="health"),
    path("config/", views.app_config, name="app-config"),
    # Binary endpoints — listed before the router so the tile/thumbnail/dzi
    # paths are matched ahead of the generic slides/<pk>/ detail route.
    path("slides/<uuid:slide_id>/slide.dzi", views.slide_dzi, name="slide-dzi"),
    path(
        "slides/<uuid:slide_id>/thumbnail.jpg",
        views.thumbnail,
        name="slide-thumbnail",
    ),
    # Canonical tile URL (SPEC.md 5.2).
    path(
        "slides/<uuid:slide_id>/tiles/<int:level>/<int:col>_<int:row>.jpg",
        views.tile,
        name="slide-tile",
    ),
    # DZI _files alias, so OpenSeadragon pointed straight at slide.dzi resolves
    # tiles without a custom tile source.
    path(
        "slides/<uuid:slide_id>/slide_files/<int:level>/<int:col>_<int:row>.jpg",
        views.tile,
        name="slide-tile-dzi",
    ),
    # Annotations (SPEC.md 5.2).
    path(
        "slides/<uuid:slide_id>/annotations/",
        views.SlideAnnotationsView.as_view(),
        name="slide-annotations",
    ),
    path(
        "annotations/<uuid:pk>/",
        views.AnnotationDetailView.as_view(),
        name="annotation-detail",
    ),
    path("", include(router.urls)),
]
