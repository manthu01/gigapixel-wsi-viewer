from django.urls import path

from . import consumers

websocket_urlpatterns = [
    path("ws/slides/<uuid:slide_id>/status/", consumers.SlideStatusConsumer.as_asgi()),
]
