/**
 * The tile-canvas render pass (SPEC.md 6.5).
 *
 * Draw back-to-front: for every visible tile at the target level, draw it if
 * cached; otherwise walk *up* the pyramid to the nearest cached ancestor and
 * draw the matching sub-rectangle scaled up to fill the same screen area. The
 * user sees a blurry version of the right content immediately, sharpening as
 * real tiles land — instead of white flashes.
 */
import {
  type CanvasSize,
  type SlideGeometry,
  type Viewport,
  imageToScreen,
} from "./coords";
import { selectLevel } from "./levels";
import { TileCache } from "./TileCache";
import { TileLoader } from "./TileLoader";
import {
  type TileId,
  ancestorTile,
  intersectRect,
  tileBitmapContentBox,
  tileContentImageRect,
  tileKey,
  visibleTiles,
} from "./tiles";

export interface RenderStats {
  level: number;
  drawnAtLevel: number;
  drawnFromAncestor: number;
  missingNoFallback: number;
}

/** Sub-phase timings for one render pass, in ms (SPEC.md 6 / Phase 6 profiling). */
export interface RenderTimings {
  visible: number; // level selection + visible-tile-set computation
  clear: number; // setTransform + clearRect
  fallback: number; // pass 1 — ancestor sub-rectangle blits
  sharp: number; // pass 2 — target-level tiles + request scheduling
  retain: number; // cache retention bookkeeping
  total: number;
  visibleCount: number;
}

export interface RenderResult {
  stats: RenderStats;
  timings: RenderTimings;
  /** true if every visible tile was drawn from its own level (nothing pending) */
  complete: boolean;
}

/**
 * Draw one image region from a tile's bitmap. `clipImg` is the image-space
 * rectangle we want to fill on screen (the target tile's content rect, possibly
 * intersected with the viewport). `src` is the tile whose bitmap we are
 * sampling — the target tile itself, or an ancestor that covers it.
 */
function blitTileRegion(
  ctx: CanvasRenderingContext2D,
  bmp: ImageBitmap,
  geo: SlideGeometry,
  src: TileId,
  clipImg: readonly [number, number, number, number],
  vp: Viewport,
  cs: CanvasSize,
): void {
  const srcContent = tileContentImageRect(geo, src);
  const region = intersectRect(srcContent, clipImg);
  if (!region) return;

  const box = tileBitmapContentBox(geo, src);
  const cw = srcContent[2] - srcContent[0];
  const ch = srcContent[3] - srcContent[1];

  const sx = box.offsetX + ((region[0] - srcContent[0]) / cw) * box.width;
  const sy = box.offsetY + ((region[1] - srcContent[1]) / ch) * box.height;
  const sw = ((region[2] - region[0]) / cw) * box.width;
  const sh = ((region[3] - region[1]) / ch) * box.height;

  const [dx0, dy0] = imageToScreen(region[0], region[1], vp, cs);
  const [dx1, dy1] = imageToScreen(region[2], region[3], vp, cs);
  // Round the destination outward by a hair to avoid hairline seams between
  // adjacent tiles at fractional zoom.
  const dx = Math.floor(dx0);
  const dy = Math.floor(dy0);
  const dw = Math.ceil(dx1) - dx;
  const dh = Math.ceil(dy1) - dy;
  if (dw <= 0 || dh <= 0 || sw <= 0 || sh <= 0) return;

  ctx.drawImage(bmp, sx, sy, sw, sh, dx, dy, dw, dh);
}

export interface RenderContext {
  geo: SlideGeometry;
  cache: TileCache;
  loader: TileLoader;
  dpr: number;
}

export function renderTiles(
  ctx: CanvasRenderingContext2D,
  vp: Viewport,
  cs: CanvasSize,
  rc: RenderContext,
  currentLevel: number | null,
): RenderResult {
  const { geo, cache, loader, dpr } = rc;
  const t0 = performance.now();
  const level = selectLevel(vp.scale, geo.maxLevel, currentLevel);
  const vis = visibleTiles(geo, vp, cs, level, 1);
  const tVisible = performance.now();

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, cs.width, cs.height);
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "low";
  const tClear = performance.now();

  const stats: RenderStats = {
    level,
    drawnAtLevel: 0,
    drawnFromAncestor: 0,
    missingNoFallback: 0,
  };

  // Pass 1 — coarse fallback under any tile that is not yet available.
  for (const t of vis.tiles) {
    if (cache.has(tileKey(t))) continue;
    const clip = tileContentImageRect(geo, t);
    let filled = false;
    for (let k = 1; t.level - k >= 0; k++) {
      const anc = ancestorTile(t, k);
      const bmp = cache.get(tileKey(anc));
      if (bmp) {
        blitTileRegion(ctx, bmp, geo, anc, clip, vp, cs);
        stats.drawnFromAncestor++;
        filled = true;
        break;
      }
    }
    if (!filled) stats.missingNoFallback++;
  }
  const tFallback = performance.now();

  // Pass 2 — sharp tiles at the target level, on top of the fallback.
  for (const t of vis.tiles) {
    const key = tileKey(t);
    const bmp = cache.get(key);
    if (bmp) {
      blitTileRegion(ctx, bmp, geo, t, tileContentImageRect(geo, t), vp, cs);
      stats.drawnAtLevel++;
    } else if (!loader.isMissing(key)) {
      const [cx, cy] = centreOf(geo, t);
      const priority = (cx - vp.cx) ** 2 + (cy - vp.cy) ** 2;
      loader.request(t, priority);
    }
  }

  const tSharp = performance.now();

  // Keep only what is visible (plus its ancestors, which the fallback needs).
  const keep = new Set(vis.keys);
  for (const t of vis.tiles) {
    for (let k = 1; t.level - k >= 0; k++) keep.add(tileKey(ancestorTile(t, k)));
  }
  loader.retain(keep);
  const tRetain = performance.now();

  return {
    stats,
    timings: {
      visible: tVisible - t0,
      clear: tClear - tVisible,
      fallback: tFallback - tClear,
      sharp: tSharp - tFallback,
      retain: tRetain - tSharp,
      total: tRetain - t0,
      visibleCount: vis.tiles.length,
    },
    complete: stats.drawnAtLevel === vis.tiles.length,
  };
}

function centreOf(geo: SlideGeometry, t: TileId): [number, number] {
  const [x0, y0, x1, y1] = tileContentImageRect(geo, t);
  return [(x0 + x1) / 2, (y0 + y1) / 2];
}

/** Levels 0..pinnedMax, every tile — prefetched on open so the fallback in
 *  SPEC.md 6.5 always has something to draw. */
export function overviewTiles(geo: SlideGeometry, pinnedMax: number): TileId[] {
  const out: TileId[] = [];
  const top = Math.min(pinnedMax, geo.maxLevel);
  for (let level = 0; level <= top; level++) {
    const s = 2 ** (geo.maxLevel - level);
    const wL = Math.ceil(geo.width / s);
    const hL = Math.ceil(geo.height / s);
    const cols = Math.ceil(wL / geo.tileSize);
    const rows = Math.ceil(hL / geo.tileSize);
    for (let row = 0; row < rows; row++)
      for (let col = 0; col < cols; col++) out.push({ level, col, row });
  }
  return out;
}
