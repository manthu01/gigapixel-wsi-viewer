# Blueprint: Gigapixel Whole-Slide Image Viewer

A Django + React system that ingests multi-gigabyte pathology slide images, converts them into a tile pyramid, serves tiles over a REST API, and renders them in a custom canvas-based deep-zoom viewer with annotation support.

This document is the spec. It is written to be handed to Claude Code as the source of truth for the build.

---

## 0. How to use this document

**To Claude Code:** Build this in the phases listed in section 8, in order. Do not scaffold the whole system up front. Each phase ends in something runnable and verifiable — get it working and verified before starting the next. At the end of each phase, state what you verified and how.

Where this document specifies an algorithm (the pyramid math in §4, the render loop in §6), implement it as written rather than substituting a library. The point of this project is to demonstrate that the author understands these systems, so the parts that are hard are the parts that count.

Where this document leaves something open, choose and state the choice in the README's decision log.

---

## 1. The problem

A whole-slide image (WSI) is a microscope slide scanned at ~40x magnification. A typical one is 100,000 × 80,000 pixels — roughly 8 gigapixels, 24 GB uncompressed. A pathologist needs to pan across it and zoom from full-slide overview down to individual cell nuclei, at interactive frame rates, in a browser.

You cannot load the image. You cannot resize it client-side. Every part of the design follows from that.

The solution is the same one used by web maps: precompute a pyramid of downsampled versions, cut each level into small tiles, and fetch only the tiles visible in the current viewport at the current zoom. The engineering is in the pyramid generation, the tile serving, and the viewer's scheduling and caching.

### Success criteria

The finished system must:

1. Ingest a ≥1 gigapixel image and produce a complete tile pyramid without ever holding the full image in memory.
2. Serve tiles with a p95 latency under 50 ms warm.
3. Pan and zoom at a sustained 60 fps on a mid-range laptop, with no blank frames during zoom transitions.
4. Let a user draw, edit, label, and delete polygon annotations that stay locked to the tissue at every zoom level.
5. Survive a hard refresh with viewport position and annotations intact.

---

## 2. Stack

| Layer | Choice | Notes |
|---|---|---|
| Backend | Django 5 + Django REST Framework | JD names Django and Python explicitly |
| Async | Celery + Redis | Ingestion is minutes-long; it cannot be a request |
| Image processing | `pyvips` (libvips bindings) | Streaming, low-memory. **Not** Pillow — Pillow will OOM |
| WSI format reading | `openslide-python` | For `.svs`/`.ndpi`/`.mrxs`. Optional; see §3 |
| DB | PostgreSQL | Needs `JSONB` for annotation geometry |
| Object storage | Filesystem in dev, MinIO (S3 API) in Docker | Behind a storage interface either way |
| Frontend | React 18 + TypeScript + Vite | |
| Rendering | Canvas 2D | WebGL is a stretch goal, not v1 |
| State | Zustand or plain context | **Not** for viewport state — see §6.1 |
| Realtime | Django Channels (WebSocket) | Ingestion progress; multi-user annotation later |
| Reverse proxy | nginx | Serves tiles directly via `X-Accel-Redirect` |
| Containerization | Docker Compose | web, worker, redis, postgres, minio, nginx |

Pin `pyvips` early and confirm libvips is installed at the system level (`vips --version`). It is a C library; `pip install pyvips` alone is not enough on most systems.

---

## 3. Test data

You need a real gigapixel image before writing anything else.

**Option A — real WSI.** The OpenSlide project publishes freely-licensed test slides (search "OpenSlide test data"; the Aperio `CMU-1.svs` is the standard one, roughly 170 MB compressed, ~46,000 × 32,900 px). This is the realistic path and exercises `openslide-python`.

**Option B — synthetic.** Generate a large image with pyvips so you are not blocked on downloads. Useful as a CI fixture because it is reproducible and you can make it arbitrarily large:

```python
import pyvips
# A 60000x40000 procedural image, written as a tiled pyramidal TIFF
base = pyvips.Image.worley(60000, 40000, cell_size=512)
base = base.colourspace("srgb")
base.tiffsave("fixture.tif", tile=True, pyramid=True, compression="jpeg", Q=85)
```

Build against both. Option B being present in the repo means anyone can clone and run the project, which matters when a reviewer looks at it.

---

## 4. The pyramid

### 4.1 Format

Use the **Deep Zoom Image (DZI)** layout. It is well-specified, `pyvips` generates it in one call, and it is the format OpenSeadragon expects — which lets you sanity-check your own viewer against a reference implementation.

```
slides/{slide_id}/
  slide.dzi           # XML or JSON metadata
  slide_files/
    0/0_0.jpg         # level 0 = 1×1 pixel
    1/0_0.jpg
    ...
    16/0_0.jpg ... 16/234_128.jpg   # max level = full resolution
```

### 4.2 The level convention, which will confuse you

**DZI level 0 is a single pixel. The maximum level is full resolution.** OpenSlide uses the opposite convention: its level 0 is full resolution and levels increase as the image shrinks.

Pick DZI's convention for everything that crosses the API boundary, and convert at the OpenSlide read boundary only. Write this down in a comment at that boundary. Getting it backwards produces a viewer that works perfectly except that zoom is inverted, and it will cost you an afternoon.

### 4.3 Math

Given full-resolution dimensions `W × H`, tile size `T` (use 256), and overlap `V` (use 1):

```
maxLevel = ceil(log2(max(W, H)))

# Dimensions of the image at level L
scale_L  = 2^(maxLevel - L)
W_L      = ceil(W / scale_L)
H_L      = ceil(H / scale_L)

# Tile grid at level L
cols_L   = ceil(W_L / T)
rows_L   = ceil(H_L / T)

# Pixel bounds of tile (col, row) at level L, in level-L coordinates,
# before overlap is applied
x0 = col * T
y0 = row * T
x1 = min(x0 + T, W_L)
y1 = min(y0 + T, H_L)
```

Overlap `V` expands each tile by `V` pixels on every side that has a neighbour. So an interior tile is stored at `(T + 2V) × (T + 2V)` = 258×258, an edge tile is smaller. The overlap exists so that when the browser scales a tile with bilinear interpolation, it samples real neighbouring pixels instead of clamping at the edge — without it you get faint seam lines on every tile boundary at non-integer zoom. When drawing, you crop the overlap back off.

Total tile count is roughly `(4/3) × (W × H) / T²`. For a 46,000 × 32,900 slide at T=256 that is about 30,000 tiles. Your ingestion needs to write 30,000 files without falling over, and your filesystem needs to cope with the directory sizes — which is one reason the DZI layout shards by level.

### 4.4 Generation

```python
import pyvips

image = pyvips.Image.new_from_file(src, access="sequential")
image.dzsave(
    out_dir,
    layout="dz",
    suffix=".jpg[Q=85,strip]",
    tile_size=256,
    overlap=1,
    depth="onepixel",
)
```

`access="sequential"` is the important flag: it tells libvips to stream the source top-to-bottom rather than random-access it, which is what keeps memory flat regardless of input size. Verify this — watch RSS while ingesting the largest fixture you have. If memory grows with image size, something upstream in the pipeline is forcing a full decode.

**Verification step, do not skip:** after generating, assert that every tile the math says should exist actually exists, and that a handful of tiles at different levels decode to the expected dimensions. A pyramid with a hole in it produces a viewer bug that looks like a rendering bug.

### 4.5 If you have time: write your own

`dzsave` does the whole thing in one call, which is convenient and also means you have not demonstrated much. Consider implementing a second ingestion backend that does it manually — read the source in strips, downsample by 2 repeatedly, cut and write tiles per level — and benchmark it against `dzsave`. You will lose on speed. You will learn where libvips's time goes and have something concrete to say about it. Keep both behind a common interface and make it a config flag.

---

## 5. Backend

### 5.1 Data model

```python
class Slide(models.Model):
    STATUS = ["pending", "processing", "ready", "failed"]

    id            = UUIDField(primary_key=True)
    name          = CharField(max_length=255)
    source_path   = CharField(max_length=1024)     # original upload
    tile_root     = CharField(max_length=1024)     # pyramid location

    width         = IntegerField(null=True)        # full-res px
    height        = IntegerField(null=True)
    max_level     = IntegerField(null=True)
    tile_size     = IntegerField(default=256)
    overlap       = IntegerField(default=1)
    tile_format   = CharField(default="jpeg")

    mpp_x         = FloatField(null=True)          # microns per pixel
    mpp_y         = FloatField(null=True)
    objective     = FloatField(null=True)          # e.g. 40.0

    status        = CharField(choices=STATUS, default="pending")
    progress      = FloatField(default=0.0)        # 0..1
    error         = TextField(blank=True)
    task_id       = CharField(max_length=64, blank=True)

    created_at    = DateTimeField(auto_now_add=True)
```

`mpp_x` / `mpp_y` come from the WSI file metadata (OpenSlide exposes them as `openslide.mpp-x`). Store them — they are what makes a measurement tool possible and what makes a scale bar honest. If absent, leave null and have the UI degrade to showing zoom as a ratio rather than a distance.

```python
class Annotation(models.Model):
    KIND = ["polygon", "rectangle", "ellipse", "point", "polyline"]

    id         = UUIDField(primary_key=True)
    slide      = ForeignKey(Slide, related_name="annotations", on_delete=CASCADE)
    kind       = CharField(choices=KIND)
    geometry   = JSONField()      # see below — ALWAYS level-0 (full-res) coords
    label      = CharField(max_length=128, blank=True)
    color      = CharField(max_length=9, default="#22D3EE")
    notes      = TextField(blank=True)
    created_by = ForeignKey(User, null=True, on_delete=SET_NULL)
    created_at = DateTimeField(auto_now_add=True)
    updated_at = DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["slide", "kind"])]
```

**Geometry is always stored in full-resolution image pixel coordinates**, never screen coordinates and never level-relative coordinates. GeoJSON-shaped:

```json
{ "type": "Polygon", "coordinates": [[[12043, 8891], [12100, 8930], ...]] }
```

This is the single most important invariant in the project. An annotation drawn at zoom level 12 must land on the same nucleus when viewed at level 16. If you ever find yourself storing a zoom level alongside a coordinate, you have made a mistake.

### 5.2 API

```
POST   /api/slides/                      multipart or presigned-URL init
GET    /api/slides/                      list, paginated
GET    /api/slides/{id}/                 metadata incl. pyramid descriptor
DELETE /api/slides/{id}/
GET    /api/slides/{id}/thumbnail.jpg    ?max=512
GET    /api/slides/{id}/tiles/{level}/{col}_{row}.jpg

GET    /api/slides/{id}/annotations/     ?bbox=x0,y0,x1,y1
POST   /api/slides/{id}/annotations/
PATCH  /api/annotations/{id}/
DELETE /api/annotations/{id}/

WS     /ws/slides/{id}/status/           ingestion progress
```

`GET /api/slides/{id}/` returns everything the viewer needs to bootstrap, so the viewer makes exactly one metadata call before it can start requesting tiles:

```json
{
  "id": "…",
  "name": "CMU-1",
  "status": "ready",
  "width": 46000,
  "height": 32914,
  "maxLevel": 16,
  "tileSize": 256,
  "overlap": 1,
  "format": "jpeg",
  "mppX": 0.2498,
  "mppY": 0.2498,
  "tileUrlTemplate": "/api/slides/{id}/tiles/{level}/{col}_{row}.jpg"
}
```

### 5.3 Serving tiles

A tile request must be fast and must not touch Postgres. Three escalating implementations, and you should end at the third:

1. **Naive.** Django view opens the file and returns `FileResponse`. Fine for phase 2. Roughly 20–40 ms and it occupies a worker thread per tile — at 60 tiles per viewport change, this falls over immediately under any concurrency.

2. **Cached metadata.** Keep the naive read but cache the `Slide` row in Redis so the view never queries Postgres. Return `Cache-Control: public, max-age=31536000, immutable` — tiles are content-addressed by `(slide, level, col, row)` and never change, so they should be cached forever by the browser and any intermediate proxy. Add an `ETag`.

3. **Offload to nginx.** Django validates the request, checks authorization, and returns an empty response with `X-Accel-Redirect: /internal/tiles/{slide}/{level}/{col}_{row}.jpg`. nginx serves the bytes from disk with sendfile. Django's involvement drops to sub-millisecond and the file never enters Python. On S3/MinIO the equivalent is returning a presigned URL, or a redirect to one.

Benchmark all three and put the numbers in the README. This progression is the single best thing in the project to talk about in an interview, and it only counts if you measured it.

**404 handling matters.** The viewer will request tiles that do not exist — at the edges of the grid, and during races where it asks for a level that is still being generated. Return a fast 404 with no body. Do not raise, do not log at error level, do not let it become an exception-handling hot path.

### 5.4 Ingestion task

```python
@shared_task(bind=True)
def ingest_slide(self, slide_id):
    slide = Slide.objects.get(pk=slide_id)
    slide.status = "processing"; slide.save()
    try:
        meta = probe(slide.source_path)        # dims, mpp, objective
        Slide.objects.filter(pk=slide_id).update(**meta)
        generate_pyramid(slide, progress=lambda p: publish(slide_id, p))
        verify_pyramid(slide)                  # §4.4 — assert completeness
        slide.status = "ready"; slide.progress = 1.0
    except Exception as exc:
        slide.status = "failed"
        slide.error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        slide.save()
```

Requirements on this task:

- **Idempotent.** Re-running on a partially-complete pyramid must either resume or cleanly wipe and restart. Celery will retry, and a half-written pyramid must not become permanent.
- **Progress reporting.** libvips does not give you a progress callback out of the box for `dzsave`, but it does expose a progress signal (`set_progress(True)` plus an `eval` callback). Wire it up and push over the WebSocket. If that proves fiddly, fall back to reporting per-level completion from a manual implementation.
- **Bounded concurrency.** One worker per CPU core at most; these tasks are CPU- and IO-bound and oversubscribing makes everything slower. Use a dedicated Celery queue for ingestion so a long slide does not starve short tasks.
- **Cleanup on failure.** A failed ingest leaves tens of thousands of orphan files. Delete them.

---

## 6. The viewer

This is the hard part and the part worth the most. Budget the majority of your time here.

### 6.1 Architecture

**Do not put viewport state in React state.** Pan and zoom update at 60 Hz; a `setState` per frame will re-render the tree and destroy your frame budget. The correct structure:

- Viewport (`centerX`, `centerY` in level-0 image coords; `scale` in screen px per level-0 px) lives in a `useRef`.
- Input handlers mutate the ref and set a dirty flag.
- A single `requestAnimationFrame` loop reads the ref and draws to canvas imperatively.
- React state holds only things that change at human speed: slide metadata, annotation list, selected tool, hover target.

Annotations render on a **second canvas layered above the tile canvas**. Tiles change only when tiles arrive; annotations change on every mouse move while drawing. Separating them means dragging a vertex does not force a tile redraw.

```
┌──────────────────────────────────────┐
│  <SlideViewer>                       │
│    ├── viewportRef  (mutable)        │
│    ├── TileCache    (LRU, ~600)      │
│    ├── TileLoader   (fetch + abort)  │
│    ├── <canvas id="tiles">           │
│    ├── <canvas id="overlay">         │
│    └── <Controls>  zoom, scalebar,   │
│                    minimap, tools    │
└──────────────────────────────────────┘
```

### 6.2 Coordinate systems

Three of them. Name them consistently in code and convert only at explicit boundaries.

| Space | Units | Used for |
|---|---|---|
| **Image** | full-res pixels, origin top-left | Annotation storage, viewport center, all persistence |
| **Level** | pixels at pyramid level L | Tile indexing |
| **Screen** | CSS px in the canvas | Mouse input, drawing |

```
level_from_image(p, L)  = p / 2^(maxLevel - L)
screen_from_image(p)    = (p - viewport.center) * scale + canvasSize/2
image_from_screen(s)    = (s - canvasSize/2) / scale + viewport.center
```

Write these three as pure functions in one module with unit tests. Round-trip property test: `image_from_screen(screen_from_image(p)) ≈ p` for random `p` and random viewport states. Most viewer bugs are a missing or doubled conversion, and this test catches them in seconds instead of an hour of squinting.

Account for `devicePixelRatio` — set the canvas backing store to `cssSize * dpr` and scale the context once, or everything will be soft on a retina display.

### 6.3 Level selection

```
idealLevel = maxLevel + log2(scale)
level      = clamp(ceil(idealLevel), 0, maxLevel)
```

`ceil` prefers the sharper level and downscales it, which looks better than upscaling a blurrier one. Add hysteresis: do not switch level until the ideal crosses a threshold ~0.15 levels past the boundary, otherwise a slow pinch-zoom sitting exactly on a boundary will thrash between two levels and re-fetch continuously.

### 6.4 Visible tile set

```
# viewport rect in image coords
x0_img = center.x - (canvasW / 2) / scale
y0_img = center.y - (canvasH / 2) / scale
x1_img = center.x + (canvasW / 2) / scale
y1_img = center.y + (canvasH / 2) / scale

# to level coords, then to tile indices
col0 = floor(level_from_image(x0_img, L) / T)
col1 = floor(level_from_image(x1_img, L) / T)
row0 = floor(level_from_image(y0_img, L) / T)
row1 = floor(level_from_image(y1_img, L) / T)
```

Clamp to `[0, cols_L-1]` and `[0, rows_L-1]`. Expand by one tile in each direction to prefetch the margin — panning then reveals already-loaded tiles instead of blank space.

### 6.5 Progressive rendering

This is what separates a viewer that feels good from one that does not, and it is the detail most people miss.

When you zoom in, the tiles for the new level have not arrived yet. The naive viewer paints white and pops. Instead:

**Draw back-to-front by level.** For each visible tile at the target level, if it is in the cache, draw it. If it is not, walk *up* the pyramid to the nearest ancestor tile that is cached, and draw the appropriate sub-rectangle of it scaled up to fill the same screen area. The user sees a blurry version of the right content immediately, which sharpens as real tiles land.

An ancestor at level `L - k` covers the tile at `(col, row, L)`. Its index is `(col >> k, row >> k)`, and the sub-rectangle within it is determined by the low `k` bits of `col` and `row`. The overview tiles at low levels are tiny and should be pinned in the cache permanently — they are your fallback of last resort and there are only a handful of them.

```
draw(level, visibleTiles):
    for tile in visibleTiles:
        if cache.has(tile):
            drawTile(tile)
        else:
            ancestor = nearestCachedAncestor(tile)   # may be the level-8 overview
            if ancestor: drawScaledSubrect(ancestor, tile)
            request(tile)                            # priority: distance from center
```

### 6.6 Tile loading

- **`createImageBitmap`**, not `new Image()`. It decodes off the main thread and returns something canvas can blit without a further decode. `new Image()` decodes synchronously on first draw and will spike your frame time.
- **AbortController per request.** When the viewport moves such that an in-flight tile is no longer visible, abort it. During a fast zoom the browser will otherwise queue hundreds of dead requests behind the ones you actually need — and with HTTP/1.1's six-connection limit that is fatal. Serve over HTTP/2 in Docker to lift that limit.
- **Prioritize by distance from viewport center.** Use a small priority queue rather than firing everything at once; cap in-flight requests at ~12.
- **Deduplicate.** Two rapid viewport changes will both want the same tile. Keep a map of in-flight promises keyed by tile ID and return the existing one.
- **LRU cache, ~600 entries.** Call `.close()` on evicted `ImageBitmap`s — they hold GPU memory that garbage collection will not promptly reclaim. Pin the lowest 4–5 levels so §6.5's fallback always has something.

### 6.7 Interaction

- **Wheel zoom anchored at the cursor.** The image point under the cursor must not move. Compute `imagePointUnderCursor` before changing scale, then adjust `center` so that point maps back to the same screen position after. This is two lines and it is the difference between a viewer that feels right and one that feels broken.
- **Pinch zoom** on trackpad and touch (`wheel` with `ctrlKey`, and `pointer` events for touch).
- **Drag to pan**, with inertia if you want to be nice about it.
- **Keyboard:** arrows to pan, `+`/`-` to zoom, `0` to fit, `Esc` to cancel the in-progress annotation.
- **Persist the viewport in the URL hash** — `#x=12043&y=8891&z=14.2`. This makes a view shareable, which is genuinely how pathologists work ("look at this region"), and it makes your own debugging much easier because a bug becomes a link.

### 6.8 Annotation tools

- Polygon: click to add vertices, double-click or click the first vertex to close, `Esc` to cancel.
- Rectangle and ellipse: drag.
- Point: click.
- Select: click inside a shape. Then drag vertices, drag the whole shape, `Delete` to remove.
- Hit-testing runs in image space, with a tolerance scaled by `1/scale` so that "within 5 screen pixels" stays 5 screen pixels at every zoom.
- Optimistic UI on save: draw immediately, `POST` in the background, revert with a visible error if it fails.
- Show area in µm² when `mpp` is known — shoelace formula on the polygon, times `mpp_x * mpp_y`. This is the kind of touch that shows you thought about the actual user.

### 6.9 Scale bar and minimap

The scale bar takes `mpp` and the current `scale` and renders a bar of a round physical length (1 µm, 10 µm, 100 µm, 1 mm). The minimap is the level-8-ish overview tile with a viewport rectangle drawn on it; clicking it jumps. Both are small and both make the thing look finished.

---

## 7. Design direction for the UI

Do not build this as a generic dashboard. The subject is a scientific instrument, and the design should read as one.

**The image is the product.** The viewer canvas is full-bleed and edge-to-edge. Every control floats over it or lives in a thin rail. There is no page padding, no card wrapping the canvas, no header bar eating 64 px of vertical space.

**Palette:** near-black neutrals for chrome (`#0B0D0F` ground, `#16191D` panels, `#2A2F36` borders), because a dark surround is what pathology software uses and there is a real reason for it — bright chrome next to a bright field distorts perceived color in the tissue, and color is diagnostic. One instrument accent for interactive state; pick something cold and precise rather than a warm startup orange. Annotation colors are user-chosen and must be the only saturated things on screen.

**Type:** a technical grotesque for UI (Inter Tight, Suisse Intl, or similar), and a genuine monospace for all numerics — coordinates, µm readouts, zoom factor, tile counts. Numbers that change every frame must be tabular-figure so they do not jitter. This is a real constraint, not decoration.

**Signature element:** a live pyramid inspector in the corner — a small stack of bars, one per pyramid level, showing which level is active, how many tiles are cached at each, and which are in flight. It makes the invisible machinery visible, it is honestly useful while debugging, and it tells any engineer looking at the project exactly what was built in about two seconds. Make this the one loud thing and keep everything else quiet.

**Empty and error states:** an empty slide list is an invitation to upload, not a shrug. A failed ingest says what failed and offers a retry. A tile 404 is silent — never surface it to the user.

---

## 8. Build phases

Each phase must end in something you can run and demonstrate.

### Phase 0 — Scaffolding
Docker Compose with postgres, redis, minio, django, celery worker, nginx, vite. `pyvips` importable inside the container. One health-check endpoint. **Done when:** `docker compose up` gives you a green health check and a Vite dev server.

### Phase 1 — Ingestion, offline
A management command: `python manage.py ingest path/to/slide.svs`. Probes dimensions and mpp, generates the DZI pyramid to disk, verifies completeness, writes the `Slide` row. No API, no UI. **Done when:** you have 30,000 tiles on disk from a real gigapixel input, verification passes, and peak RSS during ingest is flat and under ~1 GB.

### Phase 2 — Tile server
Metadata endpoint and tile endpoint, naive implementation. **Done when:** you can point OpenSeadragon at your `.dzi` and pan around it. Using the reference viewer here is deliberate — it proves your pyramid and server are correct before you start writing your own viewer, so that when your viewer misbehaves you know the bug is in your viewer.

### Phase 3 — The viewer
Custom canvas viewer per §6. Coordinate module with round-trip tests first, then level selection, then visible-set computation, then the render loop, then the cache and loader, then progressive fallback, then input. In that order — each depends on the last. **Done when:** you can navigate a gigapixel slide at 60 fps with no blank frames during zoom, and delete the OpenSeadragon page.

### Phase 4 — Async ingestion
Upload endpoint, Celery task, WebSocket progress, status UI, failure handling and cleanup. **Done when:** you can drop a file into the browser and watch a progress bar to a viewable slide, and killing the worker mid-ingest leaves no corruption.

### Phase 5 — Annotations
Model, API, drawing tools, editing, labels, area computation. **Done when:** an annotation drawn at high zoom is pixel-accurate on the same tissue at low zoom and after a refresh.

### Phase 6 — Performance
The three tile-serving implementations from §5.3, benchmarked. Cache headers. HTTP/2. Load test the tile endpoint (`k6` or `wrk`) at realistic concurrency. Profile the render loop in Chrome DevTools and get a flame chart showing where frame time goes. **Done when:** you have a table of real numbers.

### Phase 7 — Finish
README, decision log, benchmark table, a GIF of it working, deployment notes. See §10.

---

## 9. Things that will bite you

Listed so they cost you minutes instead of hours.

- **Level convention inversion** (§4.2). Zoom works but backwards.
- **Pillow instead of pyvips**, or pyvips without `access="sequential"`. Container OOMs on a large input.
- **libvips not installed at OS level.** `pip install pyvips` succeeds and then import fails at runtime.
- **Viewport in React state.** Frame rate collapses and you will blame the canvas.
- **HTTP/1.1 six-connection limit.** Tiles arrive in visible waves. Use HTTP/2.
- **No AbortController.** Fast zoom queues hundreds of stale requests ahead of the ones you need; the viewer appears to hang for seconds after you stop moving.
- **`new Image()` instead of `createImageBitmap`.** Synchronous decode on first draw; sawtooth frame times.
- **Forgetting `devicePixelRatio`.** Everything is soft on retina and you cannot work out why.
- **Not closing evicted ImageBitmaps.** Memory climbs steadily during a long session.
- **Storing annotations in anything but level-0 coordinates.** Annotations drift with zoom. This is unfixable without a migration, so get it right in Phase 5.
- **JPEG for anything with sharp edges.** Tissue is fine at Q=85, but if you add a label or mask overlay layer, that layer needs PNG or WebP.
- **Tile 404s treated as errors.** Edge tiles legitimately do not exist; if 404 is an exception path your logs fill and your latency degrades.
- **Celery task not idempotent.** A retry on a half-written pyramid produces a pyramid with holes, which looks like a viewer bug.

---

## 10. The README

The code is half the deliverable. Morphle's JD says they care about engineering fundamentals and problem-solving over knowledge of specific tools, which means the reviewer is looking for evidence of thinking. Give them somewhere to find it.

Include:

1. **A 30-second demo GIF at the top.** Zooming from full slide to cells. Nobody reads before they see.
2. **The problem statement**, in three sentences: the image is 8 gigapixels, the browser has 4 GB, here is how that gets resolved.
3. **Architecture diagram.** Boxes and arrows, ingestion path and read path distinguished.
4. **A decision log.** Five to eight entries, each: what was decided, what the alternatives were, why. Examples worth writing up — DZI over a custom format; `ceil` over `floor` for level selection and the hysteresis that followed; `X-Accel-Redirect` over `FileResponse`; canvas over WebGL, and what would force the switch; storing annotations in level-0 coordinates.
5. **Benchmarks table.** Ingest time and peak memory by input size. Tile latency p50/p95/p99 across the three server implementations. Frame time during sustained zoom. Real numbers from your machine, with the machine specified.
6. **What I would do next.** Three things, specific and costed. Vector tiles for annotations at scale. WebGL renderer for multi-layer blending. A tile cache warming strategy driven by pan prediction.
7. **Run instructions that actually work from a clean clone**, including the synthetic fixture path so a reviewer does not need to download a 170 MB slide to see it run.

---

## 11. Stretch goals

Only after Phase 7. In rough order of value:

- **WebGL renderer.** Enables multi-layer blending — which is what you need for the next item — and pushes the tile count ceiling much higher.
- **ML overlay layer.** Run a cheap segmentation model (or fake one) over tiles, generate a heatmap pyramid, blend it over the tissue with an opacity slider. This is precisely the shape of the AI-plus-pathology work Morphle describes, and it is the single most on-target stretch goal.
- **Multi-user annotation over WebSocket.** Presence cursors, live shape sync, last-write-wins with a version field.
- **ROI export.** Select a region, get back a full-resolution crop stitched from level-max tiles as a TIFF.
- **Measurement tools.** Distance and area in real units, given `mpp`.
- **Side-by-side compare.** Two viewers with linked viewports, for comparing stains of the same tissue.
