/**
 * Tile geometry and the visible-tile-set computation (SPEC.md 6.4 / 6.5).
 *
 * Mirrors the backend's `core/ingest/pyramid.py`. Kept deliberately separate and
 * re-derived here so the viewer's math is its own, testable thing.
 */
import {
  type CanvasSize,
  type SlideGeometry,
  type Viewport,
  clamp,
  viewportImageRect,
} from "./coords";

export interface TileId {
  level: number;
  col: number;
  row: number;
}

export function tileKey(t: TileId): string {
  return `${t.level}/${t.col}_${t.row}`;
}

/** Pixel dimensions of the whole image at `level`. */
export function levelPixelSize(
  geo: SlideGeometry,
  level: number,
): [number, number] {
  const s = 2 ** (geo.maxLevel - level);
  return [Math.ceil(geo.width / s), Math.ceil(geo.height / s)];
}

/** Number of (columns, rows) of tiles at `level`. */
export function levelGrid(geo: SlideGeometry, level: number): [number, number] {
  const [w, h] = levelPixelSize(geo, level);
  return [Math.ceil(w / geo.tileSize), Math.ceil(h / geo.tileSize)];
}

export function totalTiles(geo: SlideGeometry): number {
  let n = 0;
  for (let l = 0; l <= geo.maxLevel; l++) {
    const [c, r] = levelGrid(geo, l);
    n += c * r;
  }
  return n;
}

/**
 * The content rectangle of a tile (overlap skirt excluded), in image
 * (level-0) coordinates: [x0, y0, x1, y1].
 */
export function tileContentImageRect(
  geo: SlideGeometry,
  t: TileId,
): [number, number, number, number] {
  const ls = 2 ** (geo.maxLevel - t.level);
  const [wL, hL] = levelPixelSize(geo, t.level);
  const x0 = t.col * geo.tileSize;
  const y0 = t.row * geo.tileSize;
  const x1 = Math.min(x0 + geo.tileSize, wL);
  const y1 = Math.min(y0 + geo.tileSize, hL);
  return [x0 * ls, y0 * ls, x1 * ls, y1 * ls];
}

/**
 * Where the content sits inside the stored tile bitmap, in bitmap pixels
 * (which are level-L pixels). The bitmap is `content + overlap skirt` on every
 * side that has a neighbour.
 */
export function tileBitmapContentBox(
  geo: SlideGeometry,
  t: TileId,
): { offsetX: number; offsetY: number; width: number; height: number } {
  const [wL, hL] = levelPixelSize(geo, t.level);
  return {
    offsetX: t.col > 0 ? geo.overlap : 0,
    offsetY: t.row > 0 ? geo.overlap : 0,
    width: Math.min(geo.tileSize, wL - t.col * geo.tileSize),
    height: Math.min(geo.tileSize, hL - t.row * geo.tileSize),
  };
}

/** The ancestor of `t`, `k` levels up: index `(col >> k, row >> k)`. */
export function ancestorTile(t: TileId, k: number): TileId {
  return { level: t.level - k, col: t.col >> k, row: t.row >> k };
}

export interface VisibleSet {
  level: number;
  tiles: TileId[]; // ordered nearest-to-centre first
  keys: Set<string>;
}

/**
 * The tiles at `level` that intersect the viewport, expanded by `margin` tiles
 * on every side so a small pan reveals already-loaded tiles instead of blank
 * space. Ordered by distance from the viewport centre so the loader fetches the
 * middle of the screen first.
 */
export function visibleTiles(
  geo: SlideGeometry,
  vp: Viewport,
  cs: CanvasSize,
  level: number,
  margin = 1,
): VisibleSet {
  const [ix0, iy0, ix1, iy1] = viewportImageRect(vp, cs);
  const ls = 2 ** (geo.maxLevel - level);
  const [cols, rows] = levelGrid(geo, level);
  const T = geo.tileSize;

  // NaN/Infinity-safe: a degenerate viewport (scale 0, unmeasured canvas) must
  // not produce a runaway loop. `|| 0` turns NaN into 0; clamp bounds the rest.
  const col0 = clamp((Math.floor(ix0 / ls / T) || 0) - margin, 0, cols - 1);
  const col1 = clamp((Math.floor(ix1 / ls / T) || 0) + margin, 0, cols - 1);
  const row0 = clamp((Math.floor(iy0 / ls / T) || 0) - margin, 0, rows - 1);
  const row1 = clamp((Math.floor(iy1 / ls / T) || 0) + margin, 0, rows - 1);

  const centreCol = (vp.cx / ls / T);
  const centreRow = (vp.cy / ls / T);

  const tiles: TileId[] = [];
  for (let row = row0; row <= row1; row++) {
    for (let col = col0; col <= col1; col++) {
      tiles.push({ level, col, row });
    }
  }
  tiles.sort((a, b) => dist2(a, centreCol, centreRow) - dist2(b, centreCol, centreRow));

  return { level, tiles, keys: new Set(tiles.map(tileKey)) };
}

function dist2(t: TileId, cCol: number, cRow: number): number {
  const dc = t.col + 0.5 - cCol;
  const dr = t.row + 0.5 - cRow;
  return dc * dc + dr * dr;
}

/**
 * Intersect two image-space rectangles. Returns null if they do not overlap.
 */
export function intersectRect(
  a: readonly [number, number, number, number],
  b: readonly [number, number, number, number],
): [number, number, number, number] | null {
  const x0 = Math.max(a[0], b[0]);
  const y0 = Math.max(a[1], b[1]);
  const x1 = Math.min(a[2], b[2]);
  const y1 = Math.min(a[3], b[3]);
  return x1 > x0 && y1 > y0 ? [x0, y0, x1, y1] : null;
}
