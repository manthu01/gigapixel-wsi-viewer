# Gigapixel Whole-Slide Image Viewer

A Django + React system that ingests multi-gigabyte pathology slides, converts
them into a Deep Zoom tile pyramid, serves tiles over a REST API, and renders
them in a custom canvas-based deep-zoom viewer with polygon annotations.

See [`SPEC.md`](./SPEC.md) for the full design. This README tracks build status,
decisions, and how to run it.

---

## Status

| Phase | What | State |
|---|---|---|
| 0 | Scaffolding — Docker Compose, health check, Vite dev server | ✅ done |
| 1 | Offline ingestion (`manage.py ingest`) | ✅ done |
| 2 | Tile server (naive) + OpenSeadragon check | ⬜ |
| 3 | Custom canvas viewer | ⬜ |
| 4 | Async ingestion + WebSocket progress | ⬜ |
| 5 | Annotations | ⬜ |
| 6 | Performance (3 tile-serving impls, benchmarks) | ⬜ |
| 7 | Finish — README, decision log, demo GIF | ⬜ |

---

## Running it

Prerequisites: Docker Desktop.

```bash
cp .env.example .env
docker compose up --build
```

Then:

| URL | What |
|---|---|
| http://localhost:8080 | App (Vite via nginx) — shows backend health |
| http://localhost:8080/api/health/ | Health check JSON |
| http://localhost:8000/api/health/ | Health check, direct to Django |
| http://localhost:9001 | MinIO console (`minioadmin` / `minioadmin`) |

**Phase 0 is done when** `docker compose up` brings the stack up, the `web`
container reports healthy, `GET /api/health/` returns `{"status": "ok", ...}`
with `database`, `redis`, `libvips`, and `openslide` all `ok`, and the app page
renders that same table.

### Ingesting a slide (Phase 1)

```bash
# Synthetic ~1.5 gigapixel fixture (no download needed), then ingest it:
docker compose exec web python manage.py make_fixture --out /data/slides/fixture.tif
docker compose exec web python manage.py ingest /data/slides/fixture.tif --name CMU-1-synthetic

# Or a real WSI you've copied into the slide volume:
docker compose exec web python manage.py ingest /data/slides/CMU-1.svs
```

`make_fixture` defaults to 60000×40000; pass `--width/--height` to change it. The
pyramid lands in `/data/slides/<slide-id>/` (`slide.dzi` + `slide_files/`), and
the `Slide` row records dimensions, mpp, tile count, ingest time and peak RSS.

**Phase 1 is done when** `ingest` on a ≥1 gigapixel input writes the full tile
pyramid to disk, `verify_pyramid` confirms every tile the geometry predicts
exists (and a sample decode to the predicted dimensions), and peak RSS stays
flat and well under 1 GiB regardless of input size.

Run the geometry tests with:

```bash
docker compose exec web python manage.py test core.tests
```

### Services

| Service | Port | Role |
|---|---|---|
| `nginx` | 8080 | Reverse proxy: `/api/` → Django, everything else → Vite. Serves tiles from disk via `X-Accel-Redirect` (Phase 6). |
| `web` | 8000 | Django + DRF (dev server). |
| `worker` | — | Celery worker, queues `default` + `ingest`. |
| `frontend` | 5173 | Vite dev server. |
| `postgres` | 5432 | Database. |
| `redis` | 6379 | Celery broker + Django cache + Channels layer. |
| `minio` | 9000 / 9001 | S3-compatible object storage (used when `STORAGE_BACKEND=s3`). |

---

## Decision log

Entries are added as decisions are made. Format: what, alternatives, why.

### D1 — libvips installed as an OS package in the backend image

**Decided:** `apt-get install libvips42 libvips-tools libopenslide0` in
`backend/Dockerfile`, on top of `python:3.12-slim`.
**Alternatives:** a `pip`-only install of `pyvips`; a fat base image that bundles
libvips.
**Why:** `pyvips` is a binding over the libvips C library — `pip install pyvips`
succeeds without it and then fails at import time at runtime (SPEC §9).
Installing the OS package makes the failure a build-time one. `libvips-tools`
gives the `vips` CLI for sanity checks; `libopenslide0` is needed by
`openslide-python` for `.svs`/`.ndpi`/`.mrxs`.

### D2 — nginx fronts both API and app on a single port

**Decided:** nginx on `:8080` proxies `/api/` to Django and everything else to
the Vite dev server (including the HMR WebSocket).
**Alternatives:** hit Vite (`:5173`) and Django (`:8000`) directly and rely on
Vite's dev proxy; CORS between origins.
**Why:** one origin in the browser, no CORS in normal use, and the
`/internal/tiles/` `X-Accel-Redirect` location that Phase 6 needs already exists
in the same server block. Vite's own `/api` proxy is kept as a fallback for
hitting `:5173` directly.

### D3 — Redis is broker, cache, and channel layer

**Decided:** one Redis instance backs Celery, Django's cache, and Django
Channels.
**Alternatives:** separate Redis instances or databases per concern; RabbitMQ
for Celery.
**Why:** dev simplicity. The three uses have tiny footprints at this scale and
splitting them adds containers without benefit. Revisit if load testing in
Phase 6 shows contention.

### D4 — Storage behind a `STORAGE_BACKEND` flag, filesystem in dev

**Decided:** `STORAGE_BACKEND=filesystem` writes the pyramid to a shared Docker
volume (`slide_data` at `/data/slides`), mounted into `web`, `worker`, and
`nginx`. `s3` (MinIO) is the alternative path.
**Alternatives:** MinIO-only everywhere; filesystem-only.
**Why:** the filesystem path keeps `X-Accel-Redirect` + `sendfile` on the table
for Phase 6 and makes local debugging a matter of `ls`. The S3 path proves the
design survives object storage. Both sit behind one interface.

### D5 — DZI level convention everywhere; convert only at the probe boundary

**Decided:** every stored dimension and every level number uses the DZI
convention — level 0 is a single pixel, `max_level = ceil(log2(max(W, H)))` is
full resolution.
**Alternatives:** OpenSlide's convention (level 0 = full res, levels shrink);
carrying both and converting per call site.
**Why:** SPEC §4.2. OpenSlide inverts this, and mixing the two produces a viewer
that works perfectly except zoom is backwards. `core/ingest/probe.py` is the one
place the conventions meet: it reads OpenSlide level 0 and hands its dimensions
up as full-res `width`/`height`; nothing above it sees the OpenSlide numbering.

### D6 — Pyramid geometry is hand-written, not a library call

**Decided:** `core/ingest/pyramid.py` implements the level/tile/overlap math from
SPEC §4.3 as pure functions with a property-tested suite (`core/tests/`).
**Alternatives:** read the grid back out of libvips' `.dzi` and trust it.
**Why:** the geometry is reused by the completeness check now and the viewer's
visible-tile-set and progressive-fallback code later, and it is exactly the part
the project is meant to demonstrate understanding of. libvips still generates the
tiles; `verify_pyramid` cross-checks libvips' output against this math on every
ingest, so a disagreement surfaces immediately.

### D7 — `dzsave` backend now, hand-written backend behind the same interface later

**Decided:** `PyramidBackend` interface with one implementation
(`VipsDzsaveBackend`) selected per-slide via `Slide.backend`.
**Alternatives:** call `dzsave` directly with no seam.
**Why:** SPEC §4.5 wants a second backend that reads the source in strips,
downsamples by 2, and writes tiles by hand — to have something concrete to say
about where libvips spends its time. The interface is in place so that lands as
an additive change; it is a follow-up, not a Phase 1 blocker.

### D8 — `access="sequential"` and peak-RSS reporting on every ingest

**Decided:** the dzsave backend opens the source with `access="sequential"`, and
`ingest` prints peak RSS (`ru_maxrss`) and warns if it crosses 1 GiB.
**Alternatives:** default random-access open; trust that memory is fine.
**Why:** SPEC §4.4/§9 — sequential access is what keeps memory flat regardless
of input size; if RSS grows with the image, something upstream is forcing a full
decode. Printing it makes the regression visible instead of an OOM weeks later.
