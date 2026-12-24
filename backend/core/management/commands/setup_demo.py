"""``python manage.py setup_demo`` — load the public demo's slides and examples.

One-off admin step on the server (DEPLOY_DEMO_SPEC.md Phase 3); safe to re-run.

    docker compose -f docker-compose.prod.yml --env-file .env.prod \\
        exec web python manage.py setup_demo

1. Gets each source in ``core.demo_content``: generates the synthetic
   fixtures, downloads CMU-1.svs and checks its SHA-256.
2. Creates the Slide rows and queues the ingests on Celery, the same path an
   upload takes, so a visitor with the page open sees live progress over the
   WebSocket. ``--sync`` runs them in this process instead (no worker needed).
3. Waits, then seeds the example annotations (no owner: visible to everyone,
   read-only, never purged).
4. Reports how much disk the pyramids use and how much is left.

Slides already ``ready`` are left alone unless ``--rebuild``; seeded
annotations are only added to a slide that has none unless ``--reseed``.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import time
import urllib.request
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from core.demo_content import DEMO_SLIDES, DemoSlide, shape_geometry
from core.geometry import validate_geometry
from core.models import Annotation, Slide
from core.tasks import ingest_slide

GiB = 1024**3
# Three pyramids come to well under this; warn before starting if it's tight.
MIN_FREE_BYTES = 5 * GiB


class Command(BaseCommand):
    help = "Ingest the public demo's slides and seed example annotations."

    def add_arguments(self, parser):
        parser.add_argument("--only", nargs="+", metavar="KEY",
                            choices=[s.key for s in DEMO_SLIDES],
                            help="Just these slides (default: all)")
        parser.add_argument("--skip-download", action="store_true",
                            help="Leave out slides that must be downloaded (CMU-1)")
        parser.add_argument("--sync", action="store_true",
                            help="Ingest in this process instead of on the Celery worker")
        parser.add_argument("--rebuild", action="store_true",
                            help="Re-ingest slides that are already ready")
        parser.add_argument("--reseed", action="store_true",
                            help="Replace the seeded annotations")
        parser.add_argument("--timeout", type=int, default=3600,
                            help="Seconds to wait for queued ingests (default 3600)")

    def handle(self, *args, **opts):
        specs = [s for s in DEMO_SLIDES if not opts["only"] or s.key in opts["only"]]
        if opts["skip_download"]:
            specs = [s for s in specs if s.url is None]
        if not specs:
            raise CommandError("nothing to do")

        self._check_free_space()
        src_dir = Path(settings.UPLOAD_ROOT) / "demo"
        src_dir.mkdir(parents=True, exist_ok=True)

        # 1. Sources, and which slides need (re)ingesting.
        to_ingest: list[tuple[DemoSlide, Path]] = []
        for spec in specs:
            existing = Slide.objects.filter(name=spec.name).first()
            if existing and existing.status == Slide.Status.READY and not opts["rebuild"]:
                self.stdout.write(f"= {spec.key}: already ready")
                self._sync_credit(existing, spec)
                continue
            to_ingest.append((spec, self._ensure_source(spec, src_dir)))

        # 2. Rows in reverse display order (the list is newest first), then
        #    dispatch.
        slide_ids = []
        for spec, path in reversed(to_ingest):
            slide = self._upsert_row(spec, path)
            slide_ids.append(slide.id)
            if opts["sync"]:
                self.stdout.write(f"> {spec.key}: ingesting in-process ...")
                ingest_slide.apply(args=(str(slide.id),))
            else:
                # The row is already committed (autocommit), so the worker
                # can't pick the task up before the row exists.
                ingest_slide.delay(str(slide.id))
                self.stdout.write(f"> {spec.key}: queued on the ingest worker")

        if slide_ids and not opts["sync"]:
            self._wait(slide_ids, opts["timeout"])

        # 3. Seed.
        failed = []
        for spec in specs:
            slide = Slide.objects.filter(name=spec.name).first()
            if slide is None or slide.status != Slide.Status.READY:
                failed.append(spec.key)
                err = slide.error if slide else "no row"
                self.stdout.write(self.style.ERROR(f"! {spec.key}: not ready ({err})"))
                continue
            self._seed(slide, spec, reseed=opts["reseed"])

        # 4. Disk.
        self._report_disk(specs)
        if failed:
            raise CommandError(f"not ready: {', '.join(failed)} — re-run setup_demo to retry")
        self.stdout.write(self.style.SUCCESS("Demo content ready."))

    # ------------------------------------------------------------------ sources
    def _ensure_source(self, spec: DemoSlide, src_dir: Path) -> Path:
        path = src_dir / spec.filename
        if spec.fixture is not None:
            if path.is_file():
                self.stdout.write(f"= {spec.key}: fixture exists ({path})")
            else:
                self.stdout.write(f"> {spec.key}: generating fixture (can take minutes) ...")
                call_command("make_fixture", out=str(path), stdout=self.stdout, **spec.fixture)
            return path

        if path.is_file() and _sha256(path) == spec.sha256:
            self.stdout.write(f"= {spec.key}: download present, checksum ok")
            return path
        self.stdout.write(f"> {spec.key}: downloading {spec.url}")
        part = path.with_suffix(path.suffix + ".part")
        req = urllib.request.Request(spec.url, headers={"User-Agent": "wsi-viewer-setup"})
        digest = hashlib.sha256()
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done, shown = 0, -1
            while chunk := r.read(1 << 20):
                f.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                pct = int(done * 100 / total) if total else -1
                if total and pct // 10 != shown:
                    shown = pct // 10
                    self.stdout.write(f"  {pct:3d}%  {done / 2**20:.0f} MiB")
        if digest.hexdigest() != spec.sha256:
            part.unlink(missing_ok=True)
            raise CommandError(
                f"{spec.key}: checksum mismatch (got {digest.hexdigest()}, "
                f"expected {spec.sha256}) — download discarded"
            )
        os.replace(part, path)
        return path

    # --------------------------------------------------------------------- rows
    def _upsert_row(self, spec: DemoSlide, path: Path) -> Slide:
        slide = Slide.objects.filter(name=spec.name).first() or Slide(name=spec.name)
        slide.source_path = str(path)
        slide.status = Slide.Status.PENDING
        slide.progress = 0.0
        slide.error = ""
        slide.task_id = ""
        slide.attribution = spec.attribution
        slide.attribution_url = spec.attribution_url
        slide.save()
        return slide

    def _sync_credit(self, slide: Slide, spec: DemoSlide) -> None:
        if (slide.attribution, slide.attribution_url) != (spec.attribution, spec.attribution_url):
            slide.attribution = spec.attribution
            slide.attribution_url = spec.attribution_url
            slide.save(update_fields=["attribution", "attribution_url", "updated_at"])

    def _wait(self, slide_ids, timeout: int) -> None:
        self.stdout.write("Waiting for the ingest worker (open the site to watch progress) ...")
        deadline = time.monotonic() + timeout
        last = {}
        while time.monotonic() < deadline:
            rows = list(Slide.objects.filter(pk__in=slide_ids).values("name", "status", "progress"))
            for r in rows:
                state = (r["status"], int(r["progress"] * 10))
                if last.get(r["name"]) != state:
                    last[r["name"]] = state
                    self.stdout.write(f"  {r['status']:<10} {r['progress'] * 100:5.1f}%  {r['name']}")
            if all(r["status"] in (Slide.Status.READY, Slide.Status.FAILED) for r in rows):
                return
            time.sleep(2)
        raise CommandError(
            f"timed out after {timeout}s — is the worker running? "
            "(docker compose ... logs worker). Ingests keep going; re-run to seed."
        )

    # --------------------------------------------------------------------- seed
    def _seed(self, slide: Slide, spec: DemoSlide, *, reseed: bool) -> None:
        seeded = Annotation.objects.filter(slide=slide, owner_sid__isnull=True)
        if reseed:
            seeded.delete()
        elif seeded.exists():
            self.stdout.write(f"= {spec.key}: {seeded.count()} example annotations already there")
            return
        for kind, label, color, notes, points in spec.annotations:
            geometry = validate_geometry(kind, shape_geometry(kind, points, slide.width, slide.height))
            Annotation.objects.create(
                slide=slide, kind=kind, geometry=geometry, label=label, color=color, notes=notes
            )
        self.stdout.write(f"+ {spec.key}: seeded {len(spec.annotations)} example annotations")

    # --------------------------------------------------------------------- disk
    def _check_free_space(self) -> None:
        root = Path(settings.TILE_ROOT)
        root.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(root).free
        if free < MIN_FREE_BYTES:
            self.stdout.write(self.style.WARNING(
                f"Only {free / GiB:.1f} GiB free on {root}; the demo needs a few GiB."
            ))

    def _report_disk(self, specs) -> None:
        self.stdout.write("\nDisk:")
        total = 0
        for spec in specs:
            slide = Slide.objects.filter(name=spec.name).first()
            if slide and slide.tile_root:
                size = _tree_size(Path(slide.tile_root))
                total += size
                self.stdout.write(f"  {size / 2**20:8.0f} MiB  pyramid  {spec.name}")
        sources = _tree_size(Path(settings.UPLOAD_ROOT) / "demo")
        self.stdout.write(f"  {sources / 2**20:8.0f} MiB  sources  {Path(settings.UPLOAD_ROOT) / 'demo'}")
        usage = shutil.disk_usage(settings.TILE_ROOT)
        self.stdout.write(
            f"  {(total + sources) / GiB:8.2f} GiB  total demo content; "
            f"{usage.free / GiB:.1f} GiB free of {usage.total / GiB:.1f} GiB"
        )


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _tree_size(root: Path) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, name))
            except OSError:
                pass
    return total
