/**
 * Pointer / wheel / keyboard input (SPEC.md 6.7).
 *
 * Handlers mutate the viewport ref in place and call `onChange`, which sets the
 * render loop's dirty flag. Nothing here touches React state.
 *
 * An optional annotation `controller` gets first refusal on pointer, key and
 * double-click events; when it consumes one (returns true), pan/zoom does not
 * also act on it.
 */
import {
  type CanvasSize,
  type SlideGeometry,
  type Viewport,
  clampViewport,
  screenToImage,
  zoomAt,
} from "./coords";

type Pt = [number, number];

export interface AnnotationInputController {
  pointerDown(img: Pt, screen: Pt, ev: PointerEvent): boolean;
  pointerMove(img: Pt, screen: Pt, ev: PointerEvent): void;
  pointerUp(img: Pt, ev: PointerEvent): void;
  doubleClick(img: Pt): boolean;
  keyDown(ev: KeyboardEvent): boolean;
}

export interface InputTarget {
  el: HTMLElement;
  vp: { current: Viewport };
  size: () => CanvasSize;
  geo: SlideGeometry;
  onChange: () => void;
  onEscape?: () => void;
  controller?: () => AnnotationInputController | null;
}

const WHEEL_ZOOM = 1.0015;
const PINCH_ZOOM = 1.02;
const KEY_PAN_PX = 120;

export function attachInput(t: InputTarget): () => void {
  const { el, vp, geo } = t;
  const ctrl = () => t.controller?.() ?? null;

  const apply = (next: Viewport) => {
    vp.current = clampViewport(next, geo, t.size());
    t.onChange();
  };

  const localXY = (e: { clientX: number; clientY: number }): Pt => {
    const r = el.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  };
  const imgXY = (e: { clientX: number; clientY: number }): Pt => {
    const [sx, sy] = localXY(e);
    return screenToImage(sx, sy, vp.current, t.size());
  };

  // --- wheel: zoom anchored at the cursor ---
  const onWheel = (e: WheelEvent) => {
    e.preventDefault();
    const [mx, my] = localXY(e);
    const base = e.ctrlKey ? PINCH_ZOOM : WHEEL_ZOOM;
    apply(zoomAt(vp.current, vp.current.scale * base ** -e.deltaY, mx, my, t.size()));
  };

  // --- pointer: annotation controller first, then drag-to-pan ---
  let panning = false;
  let last: Pt = [0, 0];

  const onPointerDown = (e: PointerEvent) => {
    if (e.button !== 0) return;
    const screen = localXY(e);
    const img = screenToImage(screen[0], screen[1], vp.current, t.size());
    el.setPointerCapture(e.pointerId);
    if (ctrl()?.pointerDown(img, screen, e)) return;
    panning = true;
    last = screen;
    el.style.cursor = "grabbing";
  };

  const onPointerMove = (e: PointerEvent) => {
    const screen = localXY(e);
    const img = screenToImage(screen[0], screen[1], vp.current, t.size());
    ctrl()?.pointerMove(img, screen, e);
    if (!panning) return;
    const s = vp.current.scale;
    apply({
      ...vp.current,
      cx: vp.current.cx - (screen[0] - last[0]) / s,
      cy: vp.current.cy - (screen[1] - last[1]) / s,
    });
    last = screen;
  };

  const endPointer = (e: PointerEvent) => {
    ctrl()?.pointerUp(imgXY(e), e);
    try {
      el.releasePointerCapture(e.pointerId);
    } catch {
      /* gone */
    }
    if (panning) {
      panning = false;
      el.style.cursor = "";
    }
  };

  const onDblClick = (e: MouseEvent) => {
    const [mx, my] = localXY(e);
    if (ctrl()?.doubleClick(screenToImage(mx, my, vp.current, t.size()))) return;
    apply(zoomAt(vp.current, vp.current.scale * 2, mx, my, t.size()));
  };

  const onKeyDown = (e: KeyboardEvent) => {
    if (ctrl()?.keyDown(e)) {
      e.preventDefault();
      return;
    }
    const cs = t.size();
    const s = vp.current.scale;
    switch (e.key) {
      case "ArrowLeft":
        apply({ ...vp.current, cx: vp.current.cx - KEY_PAN_PX / s });
        break;
      case "ArrowRight":
        apply({ ...vp.current, cx: vp.current.cx + KEY_PAN_PX / s });
        break;
      case "ArrowUp":
        apply({ ...vp.current, cy: vp.current.cy - KEY_PAN_PX / s });
        break;
      case "ArrowDown":
        apply({ ...vp.current, cy: vp.current.cy + KEY_PAN_PX / s });
        break;
      case "+":
      case "=":
        apply(zoomAt(vp.current, s * 1.6, cs.width / 2, cs.height / 2, cs));
        break;
      case "-":
      case "_":
        apply(zoomAt(vp.current, s / 1.6, cs.width / 2, cs.height / 2, cs));
        break;
      case "0":
        apply({
          cx: geo.width / 2,
          cy: geo.height / 2,
          scale: Math.min(cs.width / geo.width, cs.height / geo.height),
        });
        break;
      case "Escape":
        t.onEscape?.();
        return;
      default:
        return;
    }
    e.preventDefault();
  };

  el.addEventListener("wheel", onWheel, { passive: false });
  el.addEventListener("pointerdown", onPointerDown);
  el.addEventListener("pointermove", onPointerMove);
  el.addEventListener("pointerup", endPointer);
  el.addEventListener("pointercancel", endPointer);
  el.addEventListener("dblclick", onDblClick);
  el.addEventListener("keydown", onKeyDown);
  el.tabIndex = 0;

  return () => {
    el.removeEventListener("wheel", onWheel);
    el.removeEventListener("pointerdown", onPointerDown);
    el.removeEventListener("pointermove", onPointerMove);
    el.removeEventListener("pointerup", endPointer);
    el.removeEventListener("pointercancel", endPointer);
    el.removeEventListener("dblclick", onDblClick);
    el.removeEventListener("keydown", onKeyDown);
  };
}
