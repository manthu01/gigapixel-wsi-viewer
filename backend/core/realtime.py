"""Publish slide status to the WebSocket channel group.

The ingestion task runs in a Celery worker (sync context); the channel layer is
async, so calls go through ``async_to_sync``. The consumer in ``consumers.py``
listens on group ``slide.<id>`` and forwards to connected clients.
"""
from __future__ import annotations

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer


def slide_group(slide_id) -> str:
    return f"slide.{slide_id}"


def publish_slide_status(slide_id, payload: dict) -> None:
    layer = get_channel_layer()
    if layer is None:  # channels not configured (e.g. some tests)
        return
    async_to_sync(layer.group_send)(
        slide_group(slide_id),
        {"type": "slide.status", "payload": payload},
    )
