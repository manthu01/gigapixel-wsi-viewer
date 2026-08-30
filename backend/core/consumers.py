"""WebSocket: live ingestion status for one slide.

    WS /ws/slides/<id>/status/

On connect the consumer sends the slide's current serialized state, then
forwards every `slide.status` message published to the group by the ingestion
task. Read-only; the client sends nothing.
"""
from __future__ import annotations

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from .models import Slide
from .realtime import slide_group
from .serializers import SlideSerializer


class SlideStatusConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self) -> None:
        self.slide_id = self.scope["url_route"]["kwargs"]["slide_id"]
        self.group = slide_group(self.slide_id)
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()

        state = await self._slide_state()
        if state is None:
            await self.send_json({"error": "not found"})
            await self.close()
            return
        await self.send_json(state)

    async def disconnect(self, code: int) -> None:
        if hasattr(self, "group"):
            await self.channel_layer.group_discard(self.group, self.channel_name)

    async def slide_status(self, event: dict) -> None:
        await self.send_json(event["payload"])

    @database_sync_to_async
    def _slide_state(self) -> dict | None:
        slide = Slide.objects.filter(pk=self.slide_id).first()
        return SlideSerializer(slide).data if slide else None
