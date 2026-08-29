/**
 * Pointer / wheel / keyboard input (SPEC.md 6.7).
 *
 * Handlers mutate the viewport ref in place and call `onChange`, which sets the
 * render loop's dirty flag. Nothing here touches React state.
 */
import {
  type CanvasSize,
  type SlideGeometry,
  type Viewport,
  clampViewport,
  zoomAt,
} from "./coords";

export interface InputTarget {
  el: HTMLElement;
  vp: { current: Viewport };
  size: () => CanvasSize;
  geo: SlideGeometry;
  onChange: () => void;
  onEscape?: () => void;
}

const WHEEL_ZOOM = 1.0015; // per deltaY unit
const PINCH_ZOOM = 1.02; // per ctrlKey deltaY unit (trackpad pinch)
const KEY_PAN_PX = 120;

export function attachInput(t: InputTarget): () => void {
  const { el, vp, geo } = t;

  const apply = (next: Viewport) => {
    vp.current = clampViewport(next, geo, t.size());
    t.onChange();
  };

  const localXY = (e: { clientX: number; clientY: number }): [number, number] => {
    const r = el.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  };

  // --- wheel: zoom anchored at the cursor (SPEC.md 6.7) ---
  const onWheel = (e: WheelEvent) => {
    e.preventDefault();
    const [mx, my] = localXY(e);
    const base = e.ctrlKey ? PINCH_ZOOM : WHEEL_ZOOM;
    const factor = base ** -e.deltaY;
    apply(zoomAt(vp.current, vp.current.scale * factor, mx, my, t.size()));
  };

  // --- drag to pan ---
  let dragging = false;
  let last: [number, number] = [0, 0];

  const onPointerDown = (e: PointerEvent) => {
    if (e.button !== 0) return;
    dragging = true;
    last = localXY(e);
    el.setPointerCapture(e.pointerId);
    el.style.cursor = "grabbing";
  };

  const onPointerMove = (e: PointerEvent) => {
    if (!dragging) return;
    const [mx, my] = localXY(e);
    const dxScreen = mx - last[0];
    const dyScreen = my - last[1];
    last = [mx, my];
    const s = vp.current.scale;
    apply({
      ...vp.current,
      cx: vp.current.cx - dxScreen / s,
      cy: vp.current.cy - dyScreen / s,
    });
  };

  const endDrag = (e: PointerEvent) => {
    if (!dragging) return;
    dragging = false;
    try {
      el.releasePointerCapture(e.pointerId);
    } catch {
      /* pointer already gone */
    }
    el.style.cursor = "grab";
  };

  // --- keyboard ---
  const onKeyDown = (e: KeyboardEvent) => {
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
  el.addEventListener("pointerup", endDrag);
  el.addEventListener("pointercancel", endDrag);
  el.addEventListener("keydown", onKeyDown);
  el.style.cursor = "grab";
  el.tabIndex = 0;

  // expose for double-click-to-zoom
  const onDblClick = (e: MouseEvent) => {
    const [mx, my] = localXY(e);
    apply(zoomAt(vp.current, vp.current.scale * 2, mx, my, t.size()));
  };
  el.addEventListener("dblclick", onDblClick);

  return () => {
    el.removeEventListener("wheel", onWheel);
    el.removeEventListener("pointerdown", onPointerDown);
    el.removeEventListener("pointermove", onPointerMove);
    el.removeEventListener("pointerup", endDrag);
    el.removeEventListener("pointercancel", endDrag);
    el.removeEventListener("keydown", onKeyDown);
    el.removeEventListener("dblclick", onDblClick);
  };
}
