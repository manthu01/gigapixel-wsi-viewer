/**
 * Annotation geometry — pure functions in **image (level-0) coordinates**.
 *
 * SPEC.md 5.1: a shape drawn at one zoom must land on the same tissue at every
 * other zoom and after a refresh. That holds because every point here is a
 * full-resolution image pixel; the viewer converts screen↔image at the input
 * and render boundaries and nowhere else.
 *
 * SPEC.md 6.8: hit-testing runs in image space with a tolerance scaled by
 * 1/scale, so "within N screen pixels" stays N screen pixels at any zoom.
 */
import type { AnnotationKind, Geometry } from "./types";

export type Pt = [number, number];

// --- geometry <-> editable point list -------------------------------------

/** The editable points for a kind, in image coords. */
export function geometryToPoints(kind: AnnotationKind, g: Geometry): Pt[] {
  const c = g.coordinates as unknown;
  if (kind === "point") return [c as Pt];
  if (kind === "rectangle" || kind === "ellipse") return (c as Pt[]).slice(0, 2);
  // polygon: [[ [x,y]... ]]  ·  polyline: [ [x,y]... ]
  const ring =
    Array.isArray(c) && Array.isArray(c[0]) && Array.isArray((c as Pt[][])[0][0])
      ? (c as Pt[][])[0]
      : (c as Pt[]);
  return ring.map((p) => [p[0], p[1]] as Pt);
}

export function pointsToGeometry(kind: AnnotationKind, pts: Pt[]): Geometry {
  if (kind === "point") return { type: "Point", coordinates: pts[0] };
  if (kind === "rectangle" || kind === "ellipse") {
    const [x0, y0, x1, y1] = bboxOf(pts);
    return {
      type: kind === "rectangle" ? "Rectangle" : "Ellipse",
      coordinates: [
        [x0, y0],
        [x1, y1],
      ],
    };
  }
  if (kind === "polyline") return { type: "LineString", coordinates: pts };
  return { type: "Polygon", coordinates: [pts] };
}

/**
 * The draggable handles shown for an annotation. For polygon/polyline these are
 * the vertices; for rectangle/ellipse the four bbox corners (TL, TR, BR, BL);
 * for point the point itself.
 */
export function handlesFor(kind: AnnotationKind, pts: Pt[]): Pt[] {
  if (kind === "rectangle" || kind === "ellipse") {
    const [x0, y0, x1, y1] = bboxOf(pts);
    return [
      [x0, y0],
      [x1, y0],
      [x1, y1],
      [x0, y1],
    ];
  }
  return pts;
}

/**
 * Apply a handle drag. Returns the new editable point list.
 * `index` is into `handlesFor(kind, pts)`.
 */
export function moveHandle(
  kind: AnnotationKind,
  pts: Pt[],
  index: number,
  to: Pt,
): Pt[] {
  if (kind === "point") return [to];
  if (kind === "rectangle" || kind === "ellipse") {
    // handles: 0=TL 1=TR 2=BR 3=BL. The dragged corner takes `to`; the
    // opposite corner stays put; the box is re-normalised.
    const [x0, y0, x1, y1] = bboxOf(pts);
    const corners: Pt[] = [
      [x0, y0],
      [x1, y0],
      [x1, y1],
      [x0, y1],
    ];
    corners[index % 4] = to;
    const opposite = corners[(index + 2) % 4];
    return [
      [Math.min(to[0], opposite[0]), Math.min(to[1], opposite[1])],
      [Math.max(to[0], opposite[0]), Math.max(to[1], opposite[1])],
    ];
  }
  const next = pts.slice();
  next[index] = to;
  return next;
}

/** Translate every point by (dx, dy) in image coords. */
export function translatePoints(pts: Pt[], dx: number, dy: number): Pt[] {
  return pts.map(([x, y]) => [x + dx, y + dy] as Pt);
}

// --- measurement ---------------------------------------------------------

export function bboxOf(pts: Pt[]): [number, number, number, number] {
  const xs = pts.map((p) => p[0]);
  const ys = pts.map((p) => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

/** Shoelace area of a polygon ring, in image px² (always positive). */
export function polygonArea(ring: Pt[]): number {
  let a = 0;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    a += ring[j][0] * ring[i][1] - ring[i][0] * ring[j][1];
  }
  return Math.abs(a) / 2;
}

/** Area in image px², or null for kinds without area. */
export function areaPx2(kind: AnnotationKind, pts: Pt[]): number | null {
  if (kind === "polygon") return polygonArea(pts);
  if (kind === "rectangle") {
    const [x0, y0, x1, y1] = bboxOf(pts);
    return (x1 - x0) * (y1 - y0);
  }
  if (kind === "ellipse") {
    const [x0, y0, x1, y1] = bboxOf(pts);
    return (Math.PI * (x1 - x0) * (y1 - y0)) / 4;
  }
  return null;
}

/** Area in µm² given microns-per-pixel, or null. */
export function areaMicrons2(
  kind: AnnotationKind,
  pts: Pt[],
  mppX: number | null,
  mppY: number | null,
): number | null {
  const px2 = areaPx2(kind, pts);
  if (px2 == null || !mppX || !mppY) return null;
  return px2 * mppX * mppY;
}

// --- hit testing --------------------------------------------------------

export function dist(a: Pt, b: Pt): number {
  return Math.hypot(a[0] - b[0], a[1] - b[1]);
}

export function distToSegment(p: Pt, a: Pt, b: Pt): number {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const len2 = dx * dx + dy * dy;
  if (len2 === 0) return dist(p, a);
  let t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2;
  t = Math.max(0, Math.min(1, t));
  return dist(p, [a[0] + t * dx, a[1] + t * dy]);
}

export function pointInPolygon(p: Pt, ring: Pt[]): boolean {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    const hit =
      yi > p[1] !== yj > p[1] &&
      p[0] < ((xj - xi) * (p[1] - yi)) / (yj - yi) + xi;
    if (hit) inside = !inside;
  }
  return inside;
}

export function pointInEllipse(p: Pt, pts: Pt[]): boolean {
  const [x0, y0, x1, y1] = bboxOf(pts);
  const cx = (x0 + x1) / 2;
  const cy = (y0 + y1) / 2;
  const rx = (x1 - x0) / 2 || 1e-9;
  const ry = (y1 - y0) / 2 || 1e-9;
  return ((p[0] - cx) / rx) ** 2 + ((p[1] - cy) / ry) ** 2 <= 1;
}

export type Hit =
  | { type: "handle"; index: number }
  | { type: "edge"; index: number }
  | { type: "body" }
  | null;

/**
 * Test an image point against one annotation's editable points.
 * `tol` is the pick tolerance in image px (typically `screenTol / scale`).
 */
export function hitTest(kind: AnnotationKind, pts: Pt[], p: Pt, tol: number): Hit {
  const handles = handlesFor(kind, pts);
  let best = -1;
  let bestD = tol;
  handles.forEach((h, i) => {
    const d = dist(p, h);
    if (d <= bestD) {
      bestD = d;
      best = i;
    }
  });
  if (best !== -1) return { type: "handle", index: best };

  if (kind === "point") return null;

  if (kind === "polygon") {
    if (pointInPolygon(p, pts)) return { type: "body" };
  } else if (kind === "rectangle") {
    const [x0, y0, x1, y1] = bboxOf(pts);
    if (p[0] >= x0 && p[0] <= x1 && p[1] >= y0 && p[1] <= y1) {
      return { type: "body" };
    }
  } else if (kind === "ellipse") {
    if (pointInEllipse(p, pts)) return { type: "body" };
  }

  // near an edge (polyline especially, which has no fill)
  const ring = pts;
  const closeRing = kind === "polygon";
  const n = ring.length;
  for (let i = 0; i < (closeRing ? n : n - 1); i++) {
    const a = ring[i];
    const b = ring[(i + 1) % n];
    if (distToSegment(p, a, b) <= tol) return { type: "edge", index: i };
  }
  return null;
}
