# Gigapixel Whole-Slide Image Viewer

A Django + React system that ingests multi-gigabyte pathology slides, converts
them into a Deep Zoom tile pyramid, serves tiles over a REST API, and renders
them in a custom canvas-based deep-zoom viewer with polygon annotations.

![The custom viewer: deep-zoom from slide overview to full resolution and back, with the live pyramid inspector (right) and minimap (left) tracking every tile fetch](docs/demo.gif)

<sub>Recorded against a synthetic H&E-tinted fixture — see [Running it](#running-it). The pyramid inspector bar per level shows the active level, tiles cached, and tiles in flight; no frame goes blank during a zoom because missing tiles fall back to a scaled ancestor.</sub>

See [`SPEC.md`](./SPEC.md) for the full design. This README tracks build status,
decisions, and how to run it.

---

## The problem

A whole-slide image is a microscope slide scanned at ~40×: roughly
100,000 × 80,000 pixels, about 8 gigapixels, 24 GB uncompressed — and the browser
that has to display it has a few hundred megabytes to work with. The resolution
is the same one web maps use: precompute a pyramid of downsampled levels, cut
each level into 256 px tiles, and fetch only the tiles visible in the current
viewport at the current zoom. Every hard part of this project — building the
pyramid without ever holding the whole image, serving a tile in single-digit
milliseconds, and keeping the viewer at 60 fps with no blank frames during a
zoom — follows from that one constraint.

## Architecture

Two paths through the same stack. The **ingestion path** is minutes long and
runs off the request cycle; the **read path** runs per frame and never touches
Postgres.

```
INGESTION PATH  (async, minutes — off the request cycle)

   browser          Django API          Redis queue        Celery worker
  ┌─────────┐  POST  ┌───────────┐  enqueue  ┌───────┐  pull  ┌────────────┐
  │  drop   │───────▶│ /api/slides│─────────▶│ ingest│───────▶│  probe +   │
  │  file   │  202 ◀─│  (pending) │          │  job  │        │  dzsave    │
  └─────────┘        └───────────┘           └───────┘        └─────┬──────┘
       ▲                                                           │ pyvips, streaming,
       │  progress %          ┌──────────────────┐                 │ access="sequential"
       └─────────────────────▶│ Django Channels  │◀── publish ─────┤
          WS .../status/      │ (Redis layer)    │                 ▼
                              └──────────────────┘        ┌────────────────┐
                                                          │  DZI pyramid   │
   Postgres ◀── Slide row (dims, mpp, tile_count) ────────│  /data/slides  │
                                                          └────────────────┘

READ PATH  (per frame — never touches Postgres)

   canvas viewer                                    nginx           Django
  ┌────────────┐                                  ┌───────┐      (gunicorn +
  │ viewport   │  GET /api/slides/{id}/  ───────▶ │       │───▶   uvicorn)
  │  in a ref  │      (once, to bootstrap)        │ :8080 │       │  validate,
  │            │                                  │ :8443 │       │  Redis meta,
  │ rAF loop   │  GET .../tiles/{l}/{c}_{r}.jpg   │ HTTP/2│◀──────┤  grid check
  │ LRU cache  │ ───────────────────────────────▶ │       │   empty 200 +
  │  (~600)    │                                  │       │   X-Accel-Redirect
  └────────────┘  ◀───── tile bytes (sendfile) ───│intern.│───▶ /data/slides
       ▲                                          └───────┘
       └── GET /api/slides/{id}/annotations/?bbox=…  ──▶ Postgres (JSONB, level-0 coords)
```

The three tile-serving implementations (`naive` → `cached` → `xaccel`) all sit
on the read path and are switchable per request; see
[Performance](#performance-phase-6).

---

## Status

| Phase | What | State |
|---|---|---|
| 0 | Scaffolding — Docker Compose, health check, Vite dev server | ✅ done |
| 1 | Offline ingestion (`manage.py ingest`) | ✅ done |
| 2 | Tile server (naive) + OpenSeadragon check | ✅ done |
| 3 | Custom canvas viewer | ✅ done |
| 4 | Async ingestion + WebSocket progress | ✅ done |
| 5 | Annotations | ✅ done |
| 6 | Performance (3 tile-serving impls, benchmarks) | ✅ done |
| 7 | Finish — README, decision log, demo GIF, deployment notes | ✅ done |

**Public demo** ([`DEPLOY_DEMO_SPEC.md`](./DEPLOY_DEMO_SPEC.md)):

| Phase | What | State |
|---|---|---|
| 1 | `DEMO_MODE` — uploads off, per-visitor annotations, write throttling | ✅ done |
| 2 | `docker-compose.prod.yml` behind the shared Caddy proxy | ✅ done, verified locally (amd64 + arm64 image) |
| 3 | Demo content — `setup_demo`, seeded examples, slide credits | ✅ done, verified locally (3 slides, 0.7 GiB, ~13 min) |
| 4 | Performance on the live URL (k6, Lighthouse) | ⏳ needs the VM + domain |
| 5 | README live-demo link | ⏳ once deployed |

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
# Synthetic fixture, no download needed. 46000×32914 ≈ 1.5 GP matches the
# benchmark slide below; the default (60000×40000, 2.4 GP) also works.
docker compose exec web python manage.py make_fixture \
  --width 46000 --height 32914 --out /data/slides/fixture.tif
docker compose exec web python manage.py ingest /data/slides/fixture.tif --name CMU-1-synthetic

# The slide in the demo GIF: an H&E-tinted multi-octave field (structure at
# every zoom). Slower to generate (~5 min at this size).
docker compose exec web python manage.py make_fixture \
  --stain he --width 32000 --height 24000 --out /data/slides/demo.tif
docker compose exec web python manage.py ingest /data/slides/demo.tif --name demo-slide

# Or a real WSI you've copied into the slide volume:
docker compose exec web python manage.py ingest /data/slides/CMU-1.svs
```

`make_fixture` defaults to a plain 60000×40000 Worley field; pass
`--width/--height`, or `--stain he` for the tissue-like palette. The pyramid
lands in `/data/slides/<slide-id>/` (`slide.dzi` + `slide_files/`), and the
`Slide` row records dimensions, mpp, tile count, ingest time and peak RSS.
Ingesting the 1.5 GP fixture takes ~30 s on the machine in
[Numbers](#numbers). Once it is `ready`, open http://localhost:8080 and click
it.

**Phase 1 is done when** `ingest` on a ≥1 gigapixel input writes the full tile
pyramid to disk, `verify_pyramid` confirms every tile the geometry predicts
exists (and a sample decode to the predicted dimensions), and peak RSS stays
flat and well under 1 GiB regardless of input size.

Run the tests with:

```bash
docker compose exec web python manage.py test core.tests
```

### Viewing a slide (Phase 2)

Open http://localhost:8080 and click a slide. It opens in **OpenSeadragon** —
the reference viewer, pointed straight at our `slide.dzi`. This proves the
pyramid and the tile server are correct before the custom canvas viewer
(Phase 3) is written, so a later viewer bug is known to be in the viewer.

API surface (SPEC.md 5.2):

| Endpoint | Purpose |
|---|---|
| `GET /api/slides/` | list, paginated |
| `GET /api/slides/{id}/` | metadata + pyramid descriptor (one call bootstraps the viewer) |
| `DELETE /api/slides/{id}/` | drop row + pyramid from disk |
| `GET /api/slides/{id}/slide.dzi` | Deep Zoom descriptor |
| `GET /api/slides/{id}/tiles/{level}/{col}_{row}.jpg` | a tile (canonical URL) |
| `GET /api/slides/{id}/thumbnail.jpg?max=512` | thumbnail, resized down on request |

**Phase 2 is done when** OpenSeadragon can pan and zoom a gigapixel slide from
full-slide overview to full resolution, served entirely by our endpoints.
Verified end to end against the 1.5 gigapixel fixture: OSD resolves tiles from
level 8 (overview) through level 16 (full res), all `200`; missing tiles return
a fast empty `404`.

### The custom viewer (Phase 3)

OpenSeadragon is gone. `frontend/src/viewer/` is a hand-written Canvas 2D
deep-zoom viewer built in the order SPEC.md 6 prescribes — each piece depends on
the last:

| Module | Role |
|---|---|
| `coords.ts` | image / level / screen conversions, pure functions, round-trip property-tested (`coords.test.ts`) |
| `levels.ts` | `ceil(maxLevel + log2(scale))` level selection with a hysteresis band so a slow zoom on a boundary doesn't thrash |
| `tiles.ts` | visible-tile-set (viewport rect → tile grid, nearest-centre-first), ancestor indexing, content/overlap geometry |
| `TileCache.ts` | LRU (~600), `.close()` on eviction, lowest 5 levels pinned |
| `TileLoader.ts` | `createImageBitmap`, `AbortController` per request, priority queue capped at 12 in flight, dedup, 404 memo |
| `renderer.ts` | the render pass: draw cached tiles; under any that are missing, blit the nearest cached ancestor scaled up — blurry-then-sharp, never a white flash |
| `input.ts` | cursor-anchored wheel zoom, drag pan, keyboard (arrows / `+` `-` / `0` / `Esc`), trackpad pinch |
| `SlideViewer.tsx` | wires it together: viewport in a `useRef`, one `requestAnimationFrame` loop, two layered canvases, React state only for the chrome |
| `PyramidInspector.tsx` | the signature element — a live bar per level: active level, tiles cached, tiles in flight |
| `ScaleBar.tsx` / `Minimap.tsx` | round-number physical scale bar; thumbnail with a viewport box, click to jump |

Run the viewer tests: `docker compose exec frontend npm test`.

**Phase 3 is done when** you can navigate a gigapixel slide from overview to
full resolution with no blank frames during zoom, the viewport survives a hard
refresh (it lives in the URL hash — `#slide=<id>&x=&y=&z=`), and OpenSeadragon
is deleted. Verified against the 1.5 gigapixel fixture: fast zoom in and out,
rapid pan, and minimap jumps all hold content on screen via the ancestor
fallback; the pyramid inspector shows the LRU filling to 600 and evicting.
Frame-time profiling is Phase 6.

### Uploading through the browser (Phase 4)

Drag a `.svs` / `.tif` / `.ndpi` onto the slide list (or use the button). The
file streams to disk, a `pending` `Slide` row is created, and ingestion is
dispatched to the Celery `ingest` queue. A `WebSocket` (`/ws/slides/<id>/status/`,
Django Channels) pushes progress; the card shows a live bar and flips to a
thumbnail when it's `ready`. A failed ingest shows the error with a **Retry**.

| Endpoint | |
|---|---|
| `POST /api/slides/` (multipart) | upload → `202` + the `pending` slide |
| `POST /api/slides/{id}/retry/` | re-dispatch a failed (or stuck) ingest |
| `WS /ws/slides/{id}/status/` | full slide state on connect, then every update |

**Phase 4 is done when** you can drop a file in the browser and watch a
progress bar to a viewable slide, and killing the worker mid-ingest leaves no
corruption. Verified: `docker kill` of the worker at 46 % (≈14 000 partial
tiles on disk) left the row `processing`, not `ready`, so no tiles were served;
on worker restart a `worker_ready` handler re-dispatched the slide, the partial
pyramid was wiped, and it rebuilt to exactly 31 106 verified tiles.

### Annotating (Phase 5)

Pick a tool from the top toolbar: polygon (click vertices, double-click to
close), rectangle / ellipse (drag), polyline, point, or select (click a shape
to edit — drag its handles or body, set a label and colour, `Delete` to
remove). `Esc` cancels an in-progress shape. Saves are optimistic: the shape is
drawn immediately and reverts with an error if the `POST`/`PATCH` fails.

| Endpoint | |
|---|---|
| `GET /api/slides/{id}/annotations/?bbox=x0,y0,x1,y1` | list, optional viewport filter (indexed) |
| `POST /api/slides/{id}/annotations/` | create |
| `PATCH /api/annotations/{id}/` · `DELETE /api/annotations/{id}/` | edit / remove |

**The invariant:** `Annotation.geometry` is stored in full-resolution
(level-0) image pixels — never screen, never level-relative. The viewer
converts screen↔image only at the input and render boundaries
(`viewer/annotations/geometry.ts`, `render.ts`). Area is the shoelace formula
(polygon) or `w·h` / `π·a·b`, reported in µm² when the slide has `mpp`, else px².

**Phase 5 is done when** an annotation drawn at high zoom is pixel-accurate on
the same tissue at low zoom and after a refresh. Verified: a triangle drawn at
z≈14.5 stored coordinates `[[19808,13751],[20147,13808],[19977,14119]]`; after
zooming out to z≈10.3 the overlay stroke landed within a pixel of where
`image→screen` predicts, and after a hard refresh the geometry was byte-for-byte
identical and re-rendered on the same cells. Selecting and dragging a rectangle
60 screen px at scale 0.5 moved it exactly 120 image px.

### Performance (Phase 6)

**Three tile-serving implementations** (SPEC.md 5.3), selectable and benchmarked
against one running stack:

| `impl` | What Django does per tile | ETag | Notes |
|---|---|---|---|
| `naive` | one indexed `Slide` query, then streams the file with `FileResponse` | — | the Phase 2 baseline |
| `cached` | `Slide` metadata from Redis (no Postgres); rejects out-of-grid tiles from the pyramid math with no disk touch; streams the file | Django, deterministic `"<id>.<l>.<c>.<r>"` → bodiless `304` | |
| `xaccel` | same validation, then returns an **empty `200` + `X-Accel-Redirect`** — nginx serves the bytes with `sendfile()`, the file never enters Python | nginx's own file ETag; nginx answers conditional requests | the endpoint of the progression |

`settings.TILE_SERVING` (env `TILE_SERVING`, default `xaccel`) picks the one the
canonical `/tiles/` endpoint uses. Every tile URL also takes `?impl=naive|cached|xaccel`
so the load test can measure all three without a restart.

All three return a fast empty `404` (`Cache-Control: no-store`) for a tile
outside the pyramid grid; `cached` and `xaccel` decide that from the geometry
with no filesystem call.

**HTTP/2 + TLS.** nginx also listens on `:8443` with `http2 on;` and a
self-signed dev cert (generated into a volume by the `nginx-certs` one-shot
container). HTTP/2 lifts HTTP/1.1's six-connections-per-origin limit, which
otherwise makes tiles arrive in visible waves during a fast zoom (SPEC.md 6.6).

**The web server is `gunicorn` + `uvicorn` workers**, not `runserver` — one
process model for the HTTP tiles and the status WebSocket, with real worker
concurrency so the benchmark measures a server rather than a dev loop. `--reload`
keeps the edit loop.

#### Running the benchmark

Stack up, at least one `ready` slide, then (from the repo root):

```bash
SID=<slide-id>
# warm: one client, one tile at a time — the SPEC.md "p95 < 50 ms warm" number
for impl in naive cached xaccel; do
  docker compose run --rm -e SLIDE_ID=$SID -e IMPL=$impl -e MODE=warm k6 run /scripts/tiles.js
done
# load: viewers ramping 1→30, each firing 40-tile viewport bursts
for impl in naive cached xaccel; do
  docker compose run --rm -e SLIDE_ID=$SID -e IMPL=$impl -e MODE=load -e VUS_MAX=30 k6 run /scripts/tiles.js
done
# HTTP/2: same, against the TLS listener
docker compose run --rm -e SLIDE_ID=$SID -e IMPL=xaccel -e MODE=load -e BASE_URL=https://nginx k6 run /scripts/tiles.js
```

Render-loop profiling is a synchronous probe installed on the viewer while it is
mounted — open a slide and run `await window.__renderProbe(600)` in the console
for a sub-phase breakdown of 600 render passes across a zoom sweep. It is
synchronous on purpose: it measures the real per-pass cost even where
`requestAnimationFrame` is throttled (a background tab). For a one-off deep look,
a Chrome DevTools **Performance** recording of a manual zoom still gives the
flame chart; the probe is what makes the number reproducible.

#### Numbers

Machine: **Intel Core i7-1355U (10C/12T), 16 GB, Windows 11 + Docker Desktop
28.4 (WSL2, 12 vCPU / 8 GB to the VM)**. Backend: 4 `uvicorn` workers. Slide:
the 1.5-gigapixel synthetic fixture (46000×32914, 31 106 tiles). Tiles reached
through nginx. `k6` in a container on the compose network.

**Ingest** (`vips-dzsave`, `access="sequential"`):

| Input | Pixels | Tiles | Wall time | Peak RSS |
|---|---:|---:|---:|---:|
| `small-fixture` | 8 000 × 6 000 (48 MP) | 1 033 | 1.1 s | 186 MB |
| `mid-fixture` | 24 000 × 18 000 (432 MP) | 8 958 | 17.1 s | 306 MB |
| `CMU-1-synthetic` | 46 000 × 32 914 (1.5 GP) | 31 106 | 31.0 s | 326 MB |

Wall time tracks tile count roughly linearly. Peak RSS grows from 186 → 326 MB
across a **32× jump in pixels** — sub-linear and well under the 1 GB bar; what
little it moves is libvips' working buffers scaling with image *width*, not a
full decode (SPEC.md success criterion 1). `runserver` → `gunicorn` did not
change ingest, which runs in the Celery worker.

**Warm tile latency** — one client, sequential single requests, HTTP/1.1:

| `impl` | p50 | p95 | p99 | max | throughput |
|---|---:|---:|---:|---:|---:|
| `naive` | 19.4 ms | 29.4 ms | 35.2 ms | 53.5 ms | 51 tiles/s |
| `cached` | 6.4 ms | 9.9 ms | 12.1 ms | 67.3 ms | 149 tiles/s |
| `xaccel` | 4.8 ms | 8.2 ms | 10.5 ms | 57.2 ms | 195 tiles/s |

Dropping the per-tile Postgres round trip is ~3× on its own; handing the bytes
to nginx shaves the rest and roughly doubles single-client throughput. All three
clear the SPEC's p95 &lt; 50 ms warm target; `naive` only just.

**Under load** — VUs ramping 1 → 30, each fetching a 40-tile viewport then
pausing 0.5–1.2 s, ~110 s run:

| `impl` | proto | p50 | p95 | p99 | max | throughput | tiles served |
|---|---|---:|---:|---:|---:|---:|---:|
| `naive` | HTTP/1.1 | 522 ms | 865 ms | 931 ms | 1137 ms | 164 tiles/s | 17 604 |
| `cached` | HTTP/1.1 | 208 ms | 474 ms | 549 ms | 911 ms | 290 tiles/s | 30 438 |
| `xaccel` | HTTP/1.1 | 166 ms | 416 ms | 491 ms | 637 ms | 323 tiles/s | 34 055 |
| `cached` | HTTP/2 | 208 ms | 470 ms | 546 ms | 975 ms | 283 tiles/s | 29 832 |
| `xaccel` | HTTP/2 | 166 ms | 422 ms | 519 ms | 681 ms | 320 tiles/s | 33 670 |

At this offered load the four `uvicorn` workers are the bottleneck, so the
percentiles are queueing time, not serving time — but `xaccel` still moves ~2×
the tiles of `naive` and holds the tightest tail (max 0.6 s vs 1.1 s) because it
frees the worker fastest. **HTTP/2 vs HTTP/1.1 is a wash in `k6`** — `k6` already
pools HTTP/1.1 connections, so the six-connection limit never bites it; that
limit is a *browser* constraint, and HTTP/2's win shows there (tiles during a
fast zoom arrive in one multiplexed stream instead of six-at-a-time waves)
rather than in this test. The load test confirms HTTP/2 is not a regression.

**Render loop** — `window.__renderProbe(600)`, a zoom sweep from overview to
full resolution and back, ~56 visible tiles per pass (p95 126), fallback-heavy
(cold-ish cache):

| Phase | p50 | p95 | p99 | max |
|---|---:|---:|---:|---:|
| visible-set (level select + tile grid) | 0.0 ms | 0.2 ms | 0.5 ms | 2.6 ms |
| clear (`setTransform` + `clearRect`) | 0.0 ms | 0.1 ms | 0.2 ms | 0.4 ms |
| pass 1 — ancestor fallback blits | 0.2 ms | 1.0 ms | 1.6 ms | 3.1 ms |
| pass 2 — sharp target tiles | 0.1 ms | 0.6 ms | 0.8 ms | 1.4 ms |
| cache retain bookkeeping | 0.1 ms | 0.7 ms | 1.8 ms | 9.9 ms |
| **total per pass** | **0.6 ms** | **2.2 ms** | **3.5 ms** | **10.9 ms** |

A render pass costs ~0.6 ms typical and never crossed 11 ms in 600 passes —
comfortably inside the 16.7 ms frame budget at 60 fps. The heaviest piece is
pass 1, the progressive-fallback blitting, which does the most `drawImage` work;
the sharp path alone is a third of that. **The render loop is not the
bottleneck** — tile arrival is, which is why Phase 6's effort went into the
serving path.

**Phase 6 is done when** there is a table of real numbers. There is, above:
ingest time and peak RSS by input size; warm and under-load tile latency
(p50/p95/p99) across all three implementations and both protocols; and the
render-loop frame-time breakdown — all from the machine named above.

### Services

| Service | Port | Role |
|---|---|---|
| `nginx` | 8080 (HTTP), 8443 (HTTPS/HTTP2) | Reverse proxy: `/api/` → Django, everything else → Vite. Serves tiles from disk via `X-Accel-Redirect` (the `xaccel` impl). Self-signed dev cert. |
| `web` | 8000 | Django + DRF under `gunicorn` + `uvicorn` workers (`config.asgi` → HTTP **and** the status WebSocket). |
| `worker` | — | Celery worker, queues `default` + `ingest`. |
| `nginx-certs` | — | One-shot: generates the self-signed dev cert into a volume. |
| `frontend` | 5173 | Vite dev server (proxies `/api` and `/ws` through nginx). |
| `postgres` | 5433 → 5432 | Database. Non-standard host port to avoid colliding with a local Postgres. |
| `redis` | 6380 → 6379 | Celery broker + Django cache + Channels layer + the tile-metadata cache. Non-standard host port. |
| `minio` | 9000 / 9001 | S3-compatible object storage, set up for a future S3 backend. Nothing uses it yet: only `STORAGE_BACKEND=filesystem` is implemented (D4). |
| `k6` | — | Load generator for the tile benchmark. Not started by `up` (profile `loadtest`). |

---

## Deployment

The compose file is dev-shaped on purpose — bind-mounted source, `--reload`,
`DJANGO_DEBUG=1`, a self-signed cert, MinIO on default credentials. A real
deployment changes:

| Dev | Production |
|---|---|
| Vite dev server behind nginx | `vite build` once, nginx serves the static bundle directly — the `frontend` container goes away |
| `nginx-certs` self-signed cert, `http2 on` in-container (D24) | TLS terminates at a load balancer / managed cert; the nginx `:443` block is deleted |
| `gunicorn --reload`, `WEB_CONCURRENCY=4` | drop `--reload`; size workers to CPU cores; front it with a process supervisor |
| `DJANGO_DEBUG=1`, dev secret, `ALLOWED_HOSTS` includes `web`/`nginx` | `DEBUG=0`, generated `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS` locked to the real host |
| Postgres + Redis as compose containers | managed Postgres and Redis (or at least persistent volumes + backups) |
| `/data/slides` on a local Docker volume | a shared network volume (EFS/NFS) mounted into `web` + `worker` + `nginx`, **or** object storage with the viewer hitting presigned URLs, which needs an S3 backend that isn't written yet (D4) |
| one `worker` container, queues `default` + `ingest` | scale the `ingest` queue independently, one worker process per core (SPEC §5.4 bounded concurrency) |

Nothing in the application code is dev-only; apart from the object storage option,
the changes above are all configuration and topology.

### Public demo (`docker-compose.prod.yml`)

The public demo is the production compose on a single VM behind Caddy
([`DEPLOY_DEMO_SPEC.md`](./DEPLOY_DEMO_SPEC.md); the VM, DNS and Caddy setup
are shared with other projects and live outside this repo). It implements the
table above for one box:

- **nginx** is its own image (`nginx/Dockerfile`): stage 1 runs `tsc && vite build`,
  stage 2 is nginx with the bundle and `nginx/nginx.prod.conf`. One plain-HTTP
  server on `:8080`, container `gigapixel-nginx` on the external `demo-proxy`
  network; Caddy terminates TLS and HTTP/2. The `/internal/tiles/` X-Accel
  location is unchanged, tiles keep `Cache-Control: public, max-age=31536000,
  immutable` and carry `X-Tile-Served-By: nginx-xaccel`, so it's checkable from outside.
- **Django** runs with `DEBUG=0` (it refuses to start on the dev secret), `ALLOWED_HOSTS`
  and `CSRF_TRUSTED_ORIGINS` set to the demo host, `SECURE_PROXY_SSL_HEADER` trusting
  Caddy's `X-Forwarded-Proto`, gunicorn without `--reload`, and JSON-only DRF renderers.
- **No MinIO** (`STORAGE_BACKEND=filesystem`), **no published ports**: Postgres and
  Redis are reachable only inside the stack. Every service has `restart: unless-stopped`
  and capped json-file logs; `worker` has a Celery ping healthcheck.
- A **`janitor`** service runs `purge_demo_annotations` hourly, so the VM needs no cron job.
- The backend image builds and runs on `linux/arm64` (Oracle A1) unchanged: Debian
  bookworm ships libvips 8.14 and openslide 3.4.1 for both architectures.

```bash
cp .env.prod.example .env.prod        # DEMO_HOST, DJANGO_SECRET_KEY, POSTGRES_PASSWORD
docker network create demo-proxy      # once per VM, if the proxy hasn't made it
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build --wait

# One-off: generate/download, ingest and seed the demo slides (safe to re-run).
docker compose -f docker-compose.prod.yml --env-file .env.prod exec web python manage.py setup_demo
```

**`DEMO_MODE=1`** (on in the prod compose, off everywhere else):

- `POST /api/slides/` returns **403** before the body is read; slide delete and retry are
  refused too. The UI hides the upload zone and shows a "Public demo — uploads
  disabled" banner. `GET /api/config/` tells the frontend which mode it's in.
- **Annotations are per visitor.** An anonymous, HttpOnly `wsi_sid` cookie is stored on
  each annotation (`owner_sid`). A visitor sees the seeded examples (no owner: read-only,
  never purged) plus their own, and another visitor's annotation is a 404. Capped at 50
  per visitor, and deleted 24 h after creation.
- Annotation **writes are throttled per client IP** (30 creates/min, 120 edits/min; the
  client IP comes from `X-Forwarded-For` with `DRF_NUM_PROXIES=2`). **Tiles are not
  throttled**, because one zoom legitimately fetches hundreds.

**`setup_demo`** reads `core/demo_content.py`: two generated fixtures (no licensing
questions) and one real slide, downloaded and checked against its published SHA-256.
Ingests go through the Celery worker like an upload, so anyone with the page open
watches the progress over the WebSocket; `--sync` runs them in-process instead.
`--only`, `--skip-download`, `--rebuild` and `--reseed` cover the reruns. It ends with
a disk report (pyramid and source sizes, free space). A full local run took ~13 min
(most of it generating the H&E fixture) and came to **0.7 GiB**: pyramids of 210 MiB
(CMU-1), 52 MiB and 135 MiB, plus 320 MiB of sources, so disk is not a concern on the VM.

**Slide credit.** The real demo slide is `CMU-1.svs` from the
[OpenSlide test data](https://openslide.cs.cmu.edu/download/openslide-testdata/Aperio/)
(Carnegie Mellon University), released under
[CC0](https://creativecommons.org/publicdomain/zero/1.0/). CC0 doesn't require credit,
but it's credited on the slide card and in the viewer anyway (`Slide.attribution`).

---

## What I would do next

Three things, in rough order of value, with a real estimate against this
codebase.

### 1. Vector tiles for annotations at scale — ~3–4 days

The viewer loads a slide's entire annotation list as GeoJSON and redraws every
polygon on each overlay frame. That is fine for tens of shapes and falls over
around a few thousand — the overlay pass starts missing the 16.7 ms budget and
the initial `GET /annotations/` becomes multi-megabyte. Fix: serve annotations
as their own tile pyramid (Mapbox Vector Tiles, or a simple clipped-GeoJSON
grid), keyed by the same `(level, col, row)` as image tiles, invalidated on
write. The `(slide, bbox_x0, bbox_x1)` index (D20) already supports the
server-side viewport query; the new work is the per-level geometry
simplification (Douglas–Peucker, ~1 day), the tiler + cache invalidation
(~1 day), and the client decode/draw path sharing the existing tile loader
(~1–2 days).

### 2. WebGL renderer — ~1 week

Canvas 2D cannot blend layers, and `drawImage` of ~60 tiles per frame is already
the single largest render sub-phase (pass 1, ~1 ms p95 — see
[Numbers](#numbers)). A WebGL2 renderer uploads each tile as a texture once and
composites in a fragment shader, which makes an opacity-blended ML segmentation
overlay — the actual target use case for pathology + AI — essentially free, and
lifts the tile-count ceiling well past what the 2D context sustains. The
`renderer.ts` seam is already the only place that calls canvas draw APIs, so the
swap is contained: renderer replacement ~2 days, a texture-atlas LRU to bound
GPU memory ~2 days, the multi-layer shader + opacity UI ~2 days.

### 3. Pan-prediction cache warming — ~2 days

The loader only fetches tiles once they are visible, plus a one-tile margin
(SPEC §6.4). On a sustained fast pan the viewport outruns the margin and you see
a brief blur-in at the leading edge. Fix: track viewport velocity over the last
~200 ms, project a predicted viewport rect, and prefetch its tiles at a priority
below the visible set; cancel them when direction changes (the loader is already
`AbortController`-per-request). Velocity tracking + predicted rect is a few
hours; the priority tiering and eviction tuning so speculation never evicts a
visible tile is the rest.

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
`nginx`. It is the only backend implemented; any other value raises
`NotImplementedError`.
**Alternatives:** MinIO-only everywhere; filesystem-only.
**Why:** the filesystem path keeps `X-Accel-Redirect` + `sendfile` on the table
for Phase 6 and makes local debugging a matter of `ls`. Ingestion goes through a
small storage interface (`core/storage.py`), which is where an S3/MinIO backend
would plug in. That backend is a follow-up: the tile-serving views would also
need an object-storage path, such as presigned URLs.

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

### D9 — Naive tile server first, on purpose

**Decided:** the Phase 2 tile view opens the file and returns `FileResponse`
with one DB round-trip per request. Immutable `Cache-Control` and a fast empty
`404`, but no Redis metadata cache and no `X-Accel-Redirect` yet.
**Alternatives:** build the nginx-offload path now.
**Why:** SPEC.md 5.3 lays out a three-step progression (naive -> cached metadata
-> nginx `X-Accel-Redirect`) and asks for all three to be *benchmarked* in
Phase 6. The naive version is the baseline that makes those numbers mean
something. Optimising now would throw away the comparison.

### D10 — OpenSeadragon as a Phase 2 reference, then deleted

**Decided:** the frontend loads slides into OpenSeadragon, pointed at our
`slide.dzi` (served with a `slide_files/` tile alias so no custom tile source is
needed).
**Alternatives:** start the custom canvas viewer straight away.
**Why:** SPEC.md phase 2 — proving the pyramid and server against a known-good
implementation first means that when the custom viewer (Phase 3) misbehaves, the
bug is known to be in the viewer, not the data. The OSD page goes away at the
end of Phase 3.

### D11 — Thumbnail generated once at ingest, resized on request

**Decided:** a 1024px thumbnail is written next to the pyramid during ingest
(libvips `thumbnail`, shrink-on-load); the API serves it directly, or resizes it
down and caches the result in Redis when `?max` is smaller.
**Alternatives:** generate per request from the source; serve a pyramid level.
**Why:** the source may be gigapixels and live on slow storage; doing the
shrink-on-load read once at ingest keeps the endpoint cheap. `size="down"` is
deliberately not passed to libvips `thumbnail` — on a pyramidal TIFF it makes
libvips pick a tiny pyramid page; an explicit no-enlarge clamp is used instead.

### D12 — Viewport state in a ref, not React state

**Decided:** `centerX`/`centerY`/`scale` live in a `useRef`; input handlers
mutate it and set a dirty flag; one `requestAnimationFrame` loop reads it and
draws imperatively. React state holds only slide metadata and the chrome
(inspector, scale bar) which change at human speed.
**Alternatives:** `useState` for the viewport; a state library.
**Why:** SPEC.md 6.1. Pan and zoom update at 60 Hz; a `setState` per frame
re-renders the tree and destroys the frame budget. The chrome is updated from
the refs on a 100 ms tick instead.

### D13 — No `<StrictMode>` around the viewer

**Decided:** the app renders without `<StrictMode>`.
**Alternatives:** keep StrictMode and make every effect double-invoke-safe.
**Why:** the viewer drives an imperative rAF loop, tile loaders with
`AbortController`s, and `ImageBitmap` lifetimes by hand. StrictMode's deliberate
mount/unmount/mount ran two render loops against one canvas and had the cache's
cleanup `.close()` bitmaps that the second mount still referenced — a runaway,
not a real bug to fix. The imperative teardown in each effect is already
correct for real unmounts.

### D14 — Progressive rendering by ancestor sub-rectangle

**Decided:** when a target-level tile is not yet cached, the renderer walks up
the pyramid to the nearest cached ancestor and draws the matching
sub-rectangle, scaled up, in the same frame the target is cleared.
**Alternatives:** paint white and pop when the real tile lands; keep the old
level's tiles until the new ones are all in.
**Why:** SPEC.md 6.5 — this is what makes zoom feel solid instead of flashing.
The lowest 5 levels are pinned in the cache and prefetched on open so the
fallback always has something, even right after a hard zoom.

### D15 — Viewport persisted in the URL hash

**Decided:** `#slide=<id>&x=<img>&y=<img>&z=<fractional level>`, written on a
400 ms tick, read on mount.
**Alternatives:** `localStorage`; a query string; no persistence.
**Why:** SPEC.md 6.7. A hard refresh restores exactly where you were
(success criterion 5), a region becomes a shareable link — which is how
pathologists actually work — and a bug report becomes a URL. `z` is the
fractional pyramid level (`maxLevel + log2(scale)`), which reads naturally and
is resolution-independent.

### D16 — Idempotent ingestion + a worker-startup janitor

**Decided:** `run_ingest_for_slide` always wipes any partial pyramid
(`storage.prepare(force=True)`) before starting, so a re-run is a clean rebuild.
The Celery task carries `acks_late` + `reject_on_worker_lost`, and a
`worker_ready` signal re-dispatches any slide left `pending`/`processing` and
frozen (`updated_at` older than 45 s).
**Alternatives:** rely on the broker to redeliver; a short Redis
`visibility_timeout`; Celery Beat polling.
**Why:** SPEC.md 5.4/9 — a retry on a half-written pyramid must not produce a
pyramid with holes, and a hard-killed worker must not leave a slide `processing`
forever. Redis only redelivers an unacked task after its visibility timeout
(default 1 h), and lowering that risks redelivering a task that is still running
(our ingests are minutes long). The startup janitor recovers in seconds
instead; the `updated_at` freshness check keeps it from stealing a live ingest.
A stale redelivery that arrives later is a no-op — the task returns early when
the slide is already `ready` under a different `task_id`.

### D17 — WebSocket for progress, not polling

**Decided:** `WS /ws/slides/<id>/status/` (Django Channels, Redis channel
layer). The ingestion task publishes the serialized slide to a per-slide group
on every couple of percent and on the terminal state; the consumer sends
current state on connect.
**Alternatives:** the frontend polls `GET /api/slides/<id>/` on an interval.
**Why:** SPEC.md 5.2 lists the WebSocket, and it is also multi-user annotation's
transport later. Progress is naturally push-shaped; polling would either lag or
hammer the API. nginx proxies `/ws/` with the upgrade headers; `daphne` (already
the `runserver` server via the installed app) handles the ASGI side.

### D18 — Uploads streamed to a plain directory, ingestion async

**Decided:** `POST /api/slides/` takes a multipart file, streams it to
`<UPLOAD_ROOT>/<id>/<name>` in chunks, creates a `pending` row, and returns
`202` immediately; a Celery task does the minutes-long work.
**Alternatives:** presigned-URL direct-to-storage upload; ingest inside the
request.
**Why:** SPEC.md 5.4 — ingestion "cannot be a request". Chunked streaming keeps
the upload off the Python heap; nginx passes it through with
`proxy_request_buffering off` and no body-size cap. Presigned-URL upload is the
S3-path equivalent and is noted for later.

### D19 — Annotation geometry only ever in level-0 image coordinates

**Decided:** `Annotation.geometry` is GeoJSON-shaped and stored in
full-resolution image pixels. No zoom level, no screen coordinate, no
level-relative coordinate is ever persisted. The viewer converts
screen↔image at exactly two points — pointer input and canvas render.
**Alternatives:** store screen coords + the zoom they were drawn at; store
level-relative coords.
**Why:** SPEC.md 5.1 calls this "the single most important invariant in the
project" — a shape drawn at level 12 must land on the same nucleus at level 16
and after a refresh, and anything else drifts. `geometry.ts` is pure and
property-tested so the conversions are trustworthy.

### D20 — Derived, indexed bbox columns for the `?bbox` filter

**Decided:** `Annotation.save()` recomputes `bbox_x0..y1` from the geometry;
the list endpoint's `?bbox=` filter is a four-column range query against a
`(slide, bbox_x0, bbox_x1)` index.
**Alternatives:** filter in Python after loading all of a slide's annotations;
PostGIS.
**Why:** SPEC.md 5.2 has the parameter, and the viewer will eventually load
annotations by viewport. A plain B-tree range query is enough at this scale and
needs no GIS extension; the bbox is cheap to keep current on write.

### D21 — Optimistic annotation edits, second canvas, hand-rolled tools

**Decided:** annotations draw on the overlay canvas (above the tiles);
create/patch/delete update local state immediately and revert on API failure;
the tool state machine (`useAnnotationTools`) is hand-written, sharing the
overlay's pointer stream with pan/zoom via a controller that gets first refusal
on each event.
**Alternatives:** a drawing library (e.g. an OpenSeadragon plugin, paper.js);
round-trip every edit before showing it.
**Why:** SPEC.md 6.1/6.8 — the overlay redraws on every mouse move while
drawing without touching the tile canvas; optimistic UI keeps drawing responsive
at 60 Hz; and the tools are simple enough (5 shapes, vertex/body drag) that a
library would be more integration risk than code saved.

### D22 — All three tile-serving implementations kept, switchable per request

**Decided:** `core/tileserve.py` holds `naive`, `cached`, and `xaccel` side by
side. `settings.TILE_SERVING` (default `xaccel`) picks the one the canonical
endpoint uses; `?impl=` overrides it per request.
**Alternatives:** delete `naive` once `xaccel` works; a settings flag only, with
a restart between benchmark runs.
**Why:** SPEC.md 5.3 asks for all three to be *benchmarked*, and "it only counts
if you measured it". Keeping them switchable at request granularity means one
`k6` run hits each against an identical warm stack — the comparison is apples to
apples, and the naive baseline stays runnable so the numbers keep their meaning.
The `?impl=` query is inert in normal use (the viewer never sends it).

### D23 — `gunicorn` + `uvicorn` workers, not `runserver`

**Decided:** the `web` container runs `gunicorn config.asgi:application -k
uvicorn.workers.UvicornWorker -w 4 --reload` via `backend/entrypoint.sh`.
**Alternatives:** keep `django runserver`; `daphne` (already installed);
`uvicorn --workers` directly.
**Why:** `runserver` is single-process and explicitly dev-only — under the
Phase 6 load ramp it serialises requests and the three implementations become
indistinguishable, so the benchmark would measure the toy server, not the
design. `gunicorn` as a process manager gives real worker concurrency plus
`--reload` for the edit loop; `uvicorn` workers serve one ASGI app for both the
HTTP tiles and the Channels status WebSocket (so `daphne` as a separate server
is no longer needed). `uvicorn --workers` alone can't co-exist with `--reload`.

### D24 — HTTP/2 over TLS on nginx, self-signed dev cert in a volume

**Decided:** nginx listens on `:443` with `http2 on;` alongside plain `:80`; a
one-shot `nginx-certs` container (`alpine/openssl`) writes a self-signed cert
into a named volume that nginx mounts read-only.
**Alternatives:** HTTP/1.1 only; `h2c` (cleartext HTTP/2, which browsers refuse);
commit a cert into the repo; `mkcert`.
**Why:** SPEC.md 6.6/9 — HTTP/1.1 caps a browser at six connections per origin,
so during a fast zoom tiles land in visible six-at-a-time waves. HTTP/2
multiplexes them onto one connection. Browsers only negotiate HTTP/2 over TLS,
hence the cert; generating it at first run keeps it out of git and per-machine.
A real deployment terminates TLS at a load balancer and this block goes away.

### D25 — Render profiling is a synchronous in-viewer probe

**Decided:** `renderTiles` returns sub-phase timings; a ring buffer
(`viewer/profile.ts`) collects them, and `window.__renderProbe(n)` runs `n`
render passes synchronously across a scripted zoom sweep and returns the
percentile breakdown.
**Alternatives:** a Chrome DevTools performance trace; sampling the live rAF
loop; `performance.mark`/`measure` + the User Timing panel.
**Why:** the live loop only tells you frame time when the tab is foregrounded —
a backgrounded or automated tab has `requestAnimationFrame` paused and timers
throttled, so a scripted measurement of the real loop stalls. Driving
`renderTiles` directly and synchronously measures the thing that matters — the
cost of one render pass and where it goes — independent of what schedules it.
The 16.7 ms/60 fps budget is then a separate, simple comparison. A DevTools
trace is still the tool for a one-off deep look and is noted in the run
instructions.

### D26 — Public-demo visitors are an anonymous cookie, not accounts

**Decided:** in `DEMO_MODE`, a random 128-bit `wsi_sid` cookie partitions
annotations; seeded ones have no owner. The cookie is issued lazily, only by
views that need it.
**Alternatives:** shared annotations for everyone; real sign-up; Django sessions.
**Why:** shared annotations get vandalised, and sign-up is friction nobody
clicking a portfolio link will tolerate. A session table adds a DB write per
visitor for no benefit over a partition key. Issuing it lazily matters: tile
responses are `public, immutable`, and one carrying `Set-Cookie` could be
cached and replayed to another visitor, so tiles never ask for it.

### D27 — In production, nginx is plain HTTP behind Caddy

**Decided:** the shared Caddy proxy terminates TLS and HTTP/2; nginx listens on
`:8080` with no `http2` and forwards Caddy's `X-Forwarded-Proto/-For`.
**Alternatives:** keep D24's TLS + HTTP/2 inside nginx; cleartext h2c to nginx.
**Why:** the browser-facing hop is where HTTP/2's multiplexing pays off (D24),
and Caddy provides it with automatic certificates for every demo on the VM.
Between Caddy and nginx it's a single local hop; h2c would only add a
prior-knowledge requirement. nginx stays because X-Accel-Redirect tile serving
(D22) needs it.

### D28 — Demo cleanup runs as a compose service, not cron

**Decided:** a `janitor` container loops `purge_demo_annotations` hourly.
**Alternatives:** host crontab; Celery beat.
**Why:** a host cron job is VM setup that isn't in the repo and is easy to
forget on a rebuild. Celery beat is another process plus schedule state for a
single job. The loop restarts with the stack, survives `reboot`, and an hourly
pass over a 24 h TTL keeps nothing more than an hour too long.

