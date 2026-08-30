/**
 * Draws annotations on the overlay canvas (SPEC.md 6.1: a second canvas above
 * the tiles, so editing a vertex never forces a tile redraw). Everything is
 * converted image→screen here and nowhere else.
 */
import { type CanvasSize, type Viewport, imageToScreen } from "../coords";
import {
  type Pt,
  areaMicrons2,
  areaPx2,
  bboxOf,
  geometryToPoints,
  handlesFor,
} from "./geometry";
import type { Annotation, Draft } from "./types";

export interface AnnotationRenderOpts {
  annotations: Annotation[];
  selectedId: string | null;
  hoverId: string | null;
  draft: Draft | null;
  mppX: number | null;
  mppY: number | null;
}

const HANDLE_R = 4;

export function renderAnnotations(
  ctx: CanvasRenderingContext2D,
  dpr: number,
  vp: Viewport,
  cs: CanvasSize,
  opts: AnnotationRenderOpts,
): void {
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, cs.width, cs.height);
  ctx.lineJoin = "round";

  const toScreen = (p: Pt): Pt => imageToScreen(p[0], p[1], vp, cs);

  for (const a of opts.annotations) {
    const pts = geometryToPoints(a.kind, a.geometry);
    const selected = a.id === opts.selectedId;
    const hover = a.id === opts.hoverId;
    drawShape(ctx, a.kind, pts.map(toScreen), a.color, {
      selected,
      hover,
      fill: true,
    });
    if (selected) {
      drawHandles(ctx, handlesFor(a.kind, pts).map(toScreen), a.color);
      drawReadout(ctx, a, pts, vp, cs, opts.mppX, opts.mppY);
    } else if (a.label) {
      const [bx0, by0] = bboxOf(pts);
      drawLabel(ctx, a.label, a.color, toScreen([bx0, by0]));
    }
  }

  const d = opts.draft;
  if (d && d.points.length > 0) {
    const previewPoints =
      (d.kind === "polygon" || d.kind === "polyline") && d.cursor
        ? [...d.points, d.cursor]
        : d.points;
    drawShape(ctx, d.kind, previewPoints.map(toScreen), d.color, {
      selected: true,
      hover: false,
      fill: false,
      dashed: true,
    });
    drawHandles(ctx, d.points.map(toScreen), d.color);
  }
}

function drawShape(
  ctx: CanvasRenderingContext2D,
  kind: string,
  scr: Pt[],
  color: string,
  o: { selected: boolean; hover: boolean; fill: boolean; dashed?: boolean },
): void {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = o.selected ? 2.5 : o.hover ? 2 : 1.5;
  ctx.setLineDash(o.dashed ? [6, 4] : []);
  ctx.fillStyle = color;
  const alpha = o.selected ? 0.18 : o.hover ? 0.12 : 0.08;

  if (kind === "point") {
    const [x, y] = scr[0];
    ctx.globalAlpha = 1;
    ctx.beginPath();
    ctx.arc(x, y, 5, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.lineWidth = 2;
    ctx.strokeStyle = "#0b0d0f";
    ctx.stroke();
    ctx.restore();
    return;
  }

  ctx.beginPath();
  if (kind === "ellipse") {
    const [x0, y0, x1, y1] = bboxOf(scr);
    ctx.ellipse((x0 + x1) / 2, (y0 + y1) / 2, Math.abs(x1 - x0) / 2, Math.abs(y1 - y0) / 2, 0, 0, Math.PI * 2);
  } else if (kind === "rectangle") {
    const [x0, y0, x1, y1] = bboxOf(scr);
    ctx.rect(x0, y0, x1 - x0, y1 - y0);
  } else {
    scr.forEach((p, i) => (i === 0 ? ctx.moveTo(p[0], p[1]) : ctx.lineTo(p[0], p[1])));
    if (kind === "polygon") ctx.closePath();
  }
  if (o.fill && kind !== "polyline") {
    ctx.globalAlpha = alpha;
    ctx.fill();
    ctx.globalAlpha = 1;
  }
  ctx.stroke();
  ctx.restore();
}

function drawHandles(ctx: CanvasRenderingContext2D, scr: Pt[], color: string): void {
  ctx.save();
  for (const [x, y] of scr) {
    ctx.beginPath();
    ctx.arc(x, y, HANDLE_R, 0, Math.PI * 2);
    ctx.fillStyle = "#0b0d0f";
    ctx.fill();
    ctx.lineWidth = 2;
    ctx.strokeStyle = color;
    ctx.stroke();
  }
  ctx.restore();
}

function drawLabel(
  ctx: CanvasRenderingContext2D,
  text: string,
  color: string,
  at: Pt,
): void {
  ctx.save();
  ctx.font = "12px ui-sans-serif, system-ui, sans-serif";
  const w = ctx.measureText(text).width;
  ctx.fillStyle = "rgba(11,13,15,0.8)";
  ctx.fillRect(at[0], at[1] - 18, w + 10, 16);
  ctx.fillStyle = color;
  ctx.fillText(text, at[0] + 5, at[1] - 6);
  ctx.restore();
}

function drawReadout(
  ctx: CanvasRenderingContext2D,
  a: Annotation,
  pts: Pt[],
  vp: Viewport,
  cs: CanvasSize,
  mppX: number | null,
  mppY: number | null,
): void {
  const [x0, y0] = bboxOf(pts);
  const [sx, sy] = imageToScreen(x0, y0, vp, cs);
  const um2 = areaMicrons2(a.kind, pts, mppX, mppY);
  const px2 = areaPx2(a.kind, pts);
  const lines = [a.label || a.kind];
  if (um2 != null) lines.push(fmtArea(um2));
  else if (px2 != null) lines.push(`${Math.round(px2).toLocaleString()} px²`);

  ctx.save();
  ctx.font = "12px ui-monospace, Menlo, monospace";
  const w = Math.max(...lines.map((l) => ctx.measureText(l).width)) + 12;
  const h = 6 + lines.length * 15;
  ctx.fillStyle = "rgba(11,13,15,0.85)";
  ctx.fillRect(sx, sy - h - 6, w, h);
  ctx.fillStyle = "#d7dbe0";
  lines.forEach((l, i) => ctx.fillText(l, sx + 6, sy - h + 9 + i * 15));
  ctx.restore();
}

function fmtArea(um2: number): string {
  if (um2 >= 1e6) return `${(um2 / 1e6).toFixed(2)} mm²`;
  return `${um2.toFixed(um2 < 100 ? 1 : 0)} µm²`;
}
