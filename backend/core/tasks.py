"""Celery ingestion task (SPEC.md 5.4).

- Runs on the dedicated ``ingest`` queue so a minutes-long slide does not starve
  short tasks.
- ``acks_late`` + ``reject_on_worker_lost``: if the worker is hard-killed
  mid-ingest, the task is redelivered. ``run_ingest_for_slide`` is idempotent —
  it wipes any partial pyramid and restarts — so a redelivery cannot produce a
  pyramid with holes.
- Publishes progress and terminal state over the WebSocket group as it goes.
"""
from __future__ import annotations

import logging

from celery import shared_task
from celery.signals import worker_ready

from .ingest.runner import run_ingest_for_slide
from .models import Slide
from .realtime import publish_slide_status
from .serializers import SlideSerializer

log = logging.getLogger(__name__)


def _push(slide_id) -> None:
    try:
        slide = Slide.objects.get(pk=slide_id)
    except Slide.DoesNotExist:
        return
    publish_slide_status(slide_id, SlideSerializer(slide).data)


@shared_task(
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    queue="ingest",
)
def ingest_slide(self, slide_id: str) -> dict:
    # A stale redelivery (Redis visibility timeout) of a task whose slide was
    # already finished by a later re-dispatch: do nothing, don't rebuild.
    slide = Slide.objects.filter(pk=slide_id).first()
    if slide is None:
        return {"slide_id": slide_id, "skipped": "deleted"}
    if slide.status == Slide.Status.READY and slide.task_id not in ("", self.request.id):
        return {"slide_id": slide_id, "skipped": "already ready"}

    def on_progress(_p: float) -> None:
        _push(slide_id)

    try:
        result = run_ingest_for_slide(
            slide_id, task_id=self.request.id, progress=on_progress
        )
    finally:
        _push(slide_id)  # terminal state: ready or failed

    return {
        "slide_id": str(result.slide.id),
        "tiles": result.tile_count,
        "seconds": result.seconds,
    }


@worker_ready.connect
def _requeue_stuck_ingests(sender=None, **_kwargs):
    """When a worker starts, re-dispatch slides left mid-ingest by a crashed or
    hard-killed worker (SPEC.md 5.4/9). Redis does not redeliver an unacked task
    promptly, so a `processing` row would otherwise hang forever. Re-ingestion
    is idempotent — the partial pyramid is wiped and rebuilt.

    A live ingest writes `progress` every couple of percent, so `updated_at`
    keeps moving; only rows that have been frozen for a while are treated as
    abandoned. (This assumes the single-worker dev topology.)
    """
    from datetime import timedelta

    from django.utils import timezone

    cutoff = timezone.now() - timedelta(seconds=45)
    stuck = list(
        Slide.objects.filter(
            status__in=[Slide.Status.PENDING, Slide.Status.PROCESSING],
            updated_at__lt=cutoff,
        )
    )
    for slide in stuck:
        log.warning("requeuing stuck ingest for slide %s (%s)", slide.id, slide.status)
        task = ingest_slide.delay(str(slide.id))
        Slide.objects.filter(pk=slide.id).update(
            task_id=task.id, status=Slide.Status.PENDING, progress=0.0
        )
