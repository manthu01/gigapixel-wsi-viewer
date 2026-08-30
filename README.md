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
| 2 | Tile server (naive) + OpenSeadragon check | ✅ done |
| 3 | Custom canvas viewer | ✅ done |
| 4 | Async ingestion + WebSocket progress | ✅ done |
| 5 | Annotations | ✅ done |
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

### Services

| Service | Port | Role |
|---|---|---|
| `nginx` | 8080 | Reverse proxy: `/api/` → Django, everything else → Vite. Serves tiles from disk via `X-Accel-Redirect` (Phase 6). |
| `web` | 8000 | Django + DRF (dev server). |
| `worker` | — | Celery worker, queues `default` + `ingest`. |
| `frontend` | 5173 | Vite dev server. |
| `postgres` | 5433 → 5432 | Database. Non-standard host port to avoid colliding with a local Postgres. |
| `redis` | 6380 → 6379 | Celery broker + Django cache + Channels layer. Non-standard host port. |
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

