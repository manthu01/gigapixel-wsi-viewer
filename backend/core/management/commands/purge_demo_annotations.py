"""Delete public-demo visitor annotations older than a cutoff.

    python manage.py purge_demo_annotations            # default: 24h
    python manage.py purge_demo_annotations --hours 6 --dry-run

Only rows with an ``owner_sid`` (drawn by a demo visitor) are touched; seeded
annotations (``owner_sid`` NULL) are never deleted. Meant to run nightly.
"""
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import Annotation


class Command(BaseCommand):
    help = "Delete demo-visitor annotations older than --hours (default 24)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--hours", type=float, default=settings.DEMO_ANNOTATION_TTL_HOURS
        )
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, hours: float, dry_run: bool, **options):
        cutoff = timezone.now() - timedelta(hours=hours)
        qs = Annotation.objects.filter(owner_sid__isnull=False, created_at__lt=cutoff)
        if dry_run:
            self.stdout.write(f"would delete {qs.count()} visitor annotations older than {hours}h")
            return
        deleted, _ = qs.delete()
        self.stdout.write(f"deleted {deleted} visitor annotations older than {hours}h")
