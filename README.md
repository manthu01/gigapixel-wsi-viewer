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
| 1 | Offline ingestion (`manage.py ingest`) | ⬜ |
| 2 | Tile server (naive) + OpenSeadragon check | ⬜ |
| 3 | Custom canvas viewer | ⬜ |
| 4 | Async ingestion + WebSocket progress | ⬜ |
| 5 | Annotations | ⬜ |
| 6 | Performance (3 tile-serving impls, benchmarks) | ⬜ |
| 7 | Finish — README, decision log, demo GIF | ⬜ |

---

## Running it (Phase 0)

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
