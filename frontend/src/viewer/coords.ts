/**
 * Coordinate systems (SPEC.md 6.2).
 *
 * Three spaces. Convert only at explicit boundaries; most bugs in a deep-zoom
 * viewer are a missing or doubled conversion.
 *
 *  | Space  | Units                              | Used for                          |
 *  |--------|------------------------------------|-----------------------------------|
 *  | Image  | full-res px, origin top-left       | annotation storage, viewport, URL |
 *  | Level  | px at pyramid level L              | tile indexing                     |
 *  | Screen | CSS px in the canvas               | mouse input, drawing              |
 *
 * `scale` is CSS screen px per *image* (level-0) px. All math here is in CSS
 * pixels; the canvas backing store is scaled by devicePixelRatio exactly once,
 * in the renderer.
 */

export interface Viewport {
  /** viewport centre, in image (level-0) pixels */
  cx: number;
  cy: number;
  /** CSS screen px per image px */
  scale: number;
}

export interface CanvasSize {
  /** CSS px */
  width: number;
  height: number;
}

export interface SlideGeometry {
  width: number;
  height: number;
  maxLevel: number;
  tileSize: number;
  overlap: number;
}

export function clamp(v: number, lo: number, hi: number): number {
  return v < lo ? lo : v > hi ? hi : v;
}

/** Image px per level-L px: 2^(maxLevel - level). */
export function levelScale(maxLevel: number, level: number): number {
  return 2 ** (maxLevel - level);
}

export function imageToLevel(p: number, maxLevel: number, level: number): number {
  return p / levelScale(maxLevel, level);
}

export function levelToImage(p: number, maxLevel: number, level: number): number {
  return p * levelScale(maxLevel, level);
}

export function imageToScreen(
  px: number,
  py: number,
  vp: Viewport,
  cs: CanvasSize,
): [number, number] {
  return [
    (px - vp.cx) * vp.scale + cs.width / 2,
    (py - vp.cy) * vp.scale + cs.height / 2,
  ];
}

export function screenToImage(
  sx: number,
  sy: number,
  vp: Viewport,
  cs: CanvasSize,
): [number, number] {
  return [
    (sx - cs.width / 2) / vp.scale + vp.cx,
    (sy - cs.height / 2) / vp.scale + vp.cy,
  ];
}

/** The viewport rectangle in image coordinates: [x0, y0, x1, y1]. */
export function viewportImageRect(
  vp: Viewport,
  cs: CanvasSize,
): [number, number, number, number] {
  const halfW = cs.width / 2 / vp.scale;
  const halfH = cs.height / 2 / vp.scale;
  return [vp.cx - halfW, vp.cy - halfH, vp.cx + halfW, vp.cy + halfH];
}

/** Scale at which the whole slide is exactly contained by the canvas. */
export function fitScale(geo: SlideGeometry, cs: CanvasSize): number {
  return Math.min(cs.width / geo.width, cs.height / geo.height);
}

export interface ScaleLimits {
  /** how far past 1:1 (native pixels) zoom-in is allowed */
  maxZoomPixelRatio: number;
  /** how far below fit-to-screen zoom-out is allowed */
  minFitRatio: number;
}

export const DEFAULT_SCALE_LIMITS: ScaleLimits = {
  maxZoomPixelRatio: 4,
  minFitRatio: 0.8,
};

export function clampScale(
  scale: number,
  geo: SlideGeometry,
  cs: CanvasSize,
  limits: ScaleLimits = DEFAULT_SCALE_LIMITS,
): number {
  const min = fitScale(geo, cs) * limits.minFitRatio;
  return clamp(scale, min, limits.maxZoomPixelRatio);
}

/**
 * Keep the viewport centred on the slide: the centre may leave the image by at
 * most half a viewport (so you can bring any edge to the middle of the screen)
 * but no further, which prevents the slide sailing off into empty space.
 */
export function clampViewport(
  vp: Viewport,
  geo: SlideGeometry,
  cs: CanvasSize,
  limits?: ScaleLimits,
): Viewport {
  const scale = clampScale(vp.scale, geo, cs, limits);
  const halfW = cs.width / 2 / scale;
  const halfH = cs.height / 2 / scale;
  return {
    scale,
    cx: clamp(vp.cx, Math.min(halfW, geo.width / 2), Math.max(geo.width - halfW, geo.width / 2)),
    cy: clamp(vp.cy, Math.min(halfH, geo.height / 2), Math.max(geo.height - halfH, geo.height / 2)),
  };
}

/** Viewport that centres and fits the whole slide. */
export function fitViewport(geo: SlideGeometry, cs: CanvasSize): Viewport {
  return { cx: geo.width / 2, cy: geo.height / 2, scale: fitScale(geo, cs) };
}

/**
 * Adjust `vp` so that zooming to `newScale` keeps the image point currently
 * under the cursor pinned to the same screen position (SPEC.md 6.7).
 */
export function zoomAt(
  vp: Viewport,
  newScale: number,
  screenX: number,
  screenY: number,
  cs: CanvasSize,
): Viewport {
  const [ix, iy] = screenToImage(screenX, screenY, vp, cs);
  const next: Viewport = { ...vp, scale: newScale };
  const [jx, jy] = screenToImage(screenX, screenY, next, cs);
  return { scale: newScale, cx: vp.cx + (ix - jx), cy: vp.cy + (iy - jy) };
}

// --- URL hash persistence (SPEC.md 6.7): #x=<img>&y=<img>&z=<fractional level> ---

export function viewportToHash(vp: Viewport, geo: SlideGeometry): string {
  const z = geo.maxLevel + Math.log2(vp.scale);
  return `x=${vp.cx.toFixed(1)}&y=${vp.cy.toFixed(1)}&z=${z.toFixed(3)}`;
}

export function viewportFromHash(
  hash: string,
  geo: SlideGeometry,
): Viewport | null {
  const p = new URLSearchParams(hash.replace(/^#/, ""));
  const num = (k: string): number => {
    const raw = p.get(k);
    return raw === null || raw.trim() === "" ? NaN : Number(raw);
  };
  const x = num("x");
  const y = num("y");
  const z = num("z");
  if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(z)) {
    return null;
  }
  return { cx: x, cy: y, scale: 2 ** (z - geo.maxLevel) };
}
