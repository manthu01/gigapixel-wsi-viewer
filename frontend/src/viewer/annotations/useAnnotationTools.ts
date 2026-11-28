import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { type SlideGeometry, type Viewport } from "../coords";
import {
  type Pt,
  geometryToPoints,
  hitTest,
  moveHandle,
  pointsToGeometry,
  translatePoints,
} from "./geometry";
import {
  createAnnotation,
  deleteAnnotation,
  listAnnotations,
  patchAnnotation,
} from "./api";
import type { Annotation, AnnotationKind, Draft, Tool } from "./types";

const SCREEN_TOL = 6; // px; converted to image px per SPEC.md 6.8
const DEFAULT_COLOR = "#22d3ee";
const PALETTE = ["#22d3ee", "#f97316", "#a3e635", "#f43f5e", "#c084fc", "#facc15"];

export interface AnnotationRenderState {
  annotations: Annotation[];
  selectedId: string | null;
  hoverId: string | null;
  draft: Draft | null;
}

/** Passed to `attachViewerInput`; returns true from pointerDown/keyDown when it
 *  consumes the event (so pan does not run). */
export interface AnnotationController {
  pointerDown(img: Pt, screen: Pt, ev: PointerEvent): boolean;
  pointerMove(img: Pt, screen: Pt, ev: PointerEvent): void;
  pointerUp(img: Pt, ev: PointerEvent): void;
  doubleClick(img: Pt): boolean;
  keyDown(ev: KeyboardEvent): boolean;
  cursor(): string | null;
}

export function useAnnotationTools(
  slideId: string,
  geo: SlideGeometry,
  mppX: number | null,
  mppY: number | null,
  vpRef: React.MutableRefObject<Viewport>,
  markOverlayDirty: () => void,
) {
  const stateRef = useRef<AnnotationRenderState>({
    annotations: [],
    selectedId: null,
    hoverId: null,
    draft: null,
  });
  const toolRef = useRef<Tool>("pan");
  const [, forceRender] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const nextColorRef = useRef(0);

  const sync = useCallback(() => {
    forceRender((n) => n + 1);
    markOverlayDirty();
  }, [markOverlayDirty]);

  const set = useCallback(
    (patch: Partial<AnnotationRenderState>) => {
      stateRef.current = { ...stateRef.current, ...patch };
      sync();
    },
    [sync],
  );

  // --- load ---
  useEffect(() => {
    listAnnotations(slideId)
      .then((annotations) => set({ annotations }))
      .catch((e) => setError(String(e)));
  }, [slideId, set]);

  // --- drag bookkeeping (refs, not state — updated every pointermove) ---
  const drag = useRef<{
    id: string;
    origin: Pt;
    startPoints: Pt[];
    hit: ReturnType<typeof hitTest>;
  } | null>(null);
  const rectDraft = useRef<Pt | null>(null); // first corner for rect/ellipse

  const upsertLocal = (a: Annotation) => {
    const list = stateRef.current.annotations;
    const i = list.findIndex((x) => x.id === a.id);
    const annotations =
      i === -1 ? [...list, a] : list.map((x) => (x.id === a.id ? a : x));
    set({ annotations });
  };

  const removeLocal = (id: string) => {
    set({
      annotations: stateRef.current.annotations.filter((x) => x.id !== id),
      selectedId: stateRef.current.selectedId === id ? null : stateRef.current.selectedId,
    });
  };

  const nextColor = () => {
    const c = PALETTE[nextColorRef.current % PALETTE.length];
    nextColorRef.current++;
    return c;
  };

  // --- commit helpers (optimistic) ---
  const commitNew = async (kind: AnnotationKind, points: Pt[], color: string) => {
    const tmpId = `tmp-${Math.random().toString(36).slice(2)}`;
    const optimistic: Annotation = {
      id: tmpId,
      slide: slideId,
      kind,
      geometry: pointsToGeometry(kind, points),
      label: "",
      color,
      notes: "",
      bbox: [0, 0, 0, 0],
      editable: true,
      created_at: "",
      updated_at: "",
    };
    upsertLocal(optimistic);
    set({ selectedId: tmpId, draft: null });
    try {
      const saved = await createAnnotation(slideId, {
        kind,
        geometry: optimistic.geometry,
        color,
      });
      // swap tmp id for the real one
      set({
        annotations: stateRef.current.annotations.map((x) =>
          x.id === tmpId ? saved : x,
        ),
        selectedId: stateRef.current.selectedId === tmpId ? saved.id : stateRef.current.selectedId,
      });
    } catch (e) {
      setError(String(e));
      removeLocal(tmpId); // revert
    }
  };

  const commitGeometry = async (a: Annotation, points: Pt[]) => {
    const geometry = pointsToGeometry(a.kind, points);
    upsertLocal({ ...a, geometry });
    if (a.id.startsWith("tmp-")) return;
    try {
      const saved = await patchAnnotation(a.id, { geometry });
      upsertLocal(saved);
    } catch (e) {
      setError(String(e));
    }
  };

  // Text edits are debounced: the label input fires per keystroke, and the
  // public demo rate-limits annotation writes per IP. Local state updates
  // immediately; the server gets one PATCH once typing pauses.
  type MetaPatch = { label?: string; color?: string; notes?: string };
  const pendingPatches = useRef(
    new Map<string, { patch: MetaPatch; timer: ReturnType<typeof setTimeout> }>(),
  );

  const sendPatch = async (id: string, patch: MetaPatch) => {
    try {
      const saved = await patchAnnotation(id, patch);
      // Newer keystrokes are queued — don't clobber them with this response.
      if (!pendingPatches.current.has(id)) upsertLocal(saved);
    } catch (e) {
      setError(String(e));
    }
  };

  const flushPatch = (id: string) => {
    const p = pendingPatches.current.get(id);
    if (!p) return;
    clearTimeout(p.timer);
    pendingPatches.current.delete(id);
    void sendPatch(id, p.patch);
  };

  useEffect(() => {
    const pending = pendingPatches.current;
    return () => {
      for (const id of [...pending.keys()]) flushPatch(id);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const updateSelected = useCallback(async (patch: MetaPatch) => {
    const id = stateRef.current.selectedId;
    const a = stateRef.current.annotations.find((x) => x.id === id);
    if (!a || !a.editable) return;
    upsertLocal({ ...a, ...patch });
    if (a.id.startsWith("tmp-")) return;

    const textOnly = Object.keys(patch).every((k) => k === "label" || k === "notes");
    const queued = pendingPatches.current.get(a.id);
    if (queued) clearTimeout(queued.timer);
    const merged = { ...(queued?.patch ?? {}), ...patch };
    if (!textOnly) {
      pendingPatches.current.delete(a.id);
      await sendPatch(a.id, merged);
      return;
    }
    pendingPatches.current.set(a.id, {
      patch: merged,
      timer: setTimeout(() => flushPatch(a.id), 500),
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const deleteSelected = useCallback(async () => {
    const id = stateRef.current.selectedId;
    if (!id) return;
    const a = stateRef.current.annotations.find((x) => x.id === id);
    if (a && !a.editable) return;
    const queued = pendingPatches.current.get(id);
    if (queued) {
      clearTimeout(queued.timer);
      pendingPatches.current.delete(id);
    }
    removeLocal(id);
    if (!id.startsWith("tmp-")) {
      try {
        await deleteAnnotation(id);
      } catch (e) {
        setError(String(e));
      }
    }
  }, []);

  const setTool = useCallback(
    (tool: Tool) => {
      toolRef.current = tool;
      set({ draft: null });
      rectDraft.current = null;
    },
    [set],
  );

  const selectById = useCallback(
    (id: string | null) => set({ selectedId: id }),
    [set],
  );

  // --- the controller handed to the input layer ---
  const imgTol = () => SCREEN_TOL / vpRef.current.scale;

  const findHit = (img: Pt): { a: Annotation; hit: ReturnType<typeof hitTest> } | null => {
    const list = stateRef.current.annotations;
    // selected first, then reverse draw order (topmost)
    const ordered = [
      ...list.filter((a) => a.id === stateRef.current.selectedId),
      ...[...list].reverse().filter((a) => a.id !== stateRef.current.selectedId),
    ];
    for (const a of ordered) {
      const h = hitTest(a.kind, geometryToPoints(a.kind, a.geometry), img, imgTol());
      if (h) return { a, hit: h };
    }
    return null;
  };

  const controller: AnnotationController = useMemo(
    () => ({
      cursor() {
        const t = toolRef.current;
        if (t === "pan") return null;
        if (t === "select") return "default";
        return "crosshair";
      },

      doubleClick(img) {
        const t = toolRef.current;
        const d = stateRef.current.draft;
        if ((t === "polygon" || t === "polyline") && d && d.points.length >= (t === "polygon" ? 3 : 2)) {
          void commitNew(t, d.points, d.color);
          return true;
        }
        void img;
        return false;
      },

      pointerDown(img, _screen, ev) {
        const t = toolRef.current;

        if (t === "pan") return false;

        if (t === "select") {
          const found = findHit(img);
          if (!found) {
            set({ selectedId: null });
            return false; // let it pan
          }
          set({ selectedId: found.a.id });
          // Read-only (seeded demo) shapes can be selected and inspected, not moved.
          if (!found.a.editable) return true;
          drag.current = {
            id: found.a.id,
            origin: img,
            startPoints: geometryToPoints(found.a.kind, found.a.geometry),
            hit: found.hit,
          };
          return true;
        }

        if (t === "point") {
          void commitNew("point", [img], nextColor());
          return true;
        }

        if (t === "rectangle" || t === "ellipse") {
          rectDraft.current = img;
          set({ draft: { kind: t, points: [img, img], color: nextColor(), active: true } });
          return true;
        }

        if (t === "polygon" || t === "polyline") {
          const d = stateRef.current.draft;
          if (!d) {
            set({ draft: { kind: t, points: [img], color: nextColor(), active: true } });
          } else {
            // click near the first vertex closes a polygon
            if (
              t === "polygon" &&
              d.points.length >= 3 &&
              Math.hypot(img[0] - d.points[0][0], img[1] - d.points[0][1]) < imgTol() * 2
            ) {
              void commitNew(t, d.points, d.color);
            } else {
              set({ draft: { ...d, points: [...d.points, img] } });
            }
          }
          return true;
        }
        void ev;
        return false;
      },

      pointerMove(img, _screen, _ev) {
        const t = toolRef.current;

        if (drag.current) {
          const dref = drag.current;
          const a = stateRef.current.annotations.find((x) => x.id === dref.id);
          if (!a) return;
          const dx = img[0] - dref.origin[0];
          const dy = img[1] - dref.origin[1];
          let pts: Pt[];
          if (dref.hit?.type === "handle") {
            pts = moveHandle(a.kind, dref.startPoints, dref.hit.index, img);
          } else {
            pts = translatePoints(dref.startPoints, dx, dy);
          }
          upsertLocal({ ...a, geometry: pointsToGeometry(a.kind, pts) });
          return;
        }

        if ((t === "rectangle" || t === "ellipse") && rectDraft.current) {
          set({
            draft: {
              kind: t,
              points: [rectDraft.current, img],
              color: stateRef.current.draft?.color ?? DEFAULT_COLOR,
              active: true,
            },
          });
          return;
        }

        if ((t === "polygon" || t === "polyline") && stateRef.current.draft) {
          set({ draft: { ...stateRef.current.draft, cursor: img } });
        }
      },

      pointerUp(img, _ev) {
        const t = toolRef.current;

        if (drag.current) {
          const dref = drag.current;
          drag.current = null;
          const a = stateRef.current.annotations.find((x) => x.id === dref.id);
          if (a) void commitGeometry(a, geometryToPoints(a.kind, a.geometry));
          return;
        }

        if ((t === "rectangle" || t === "ellipse") && rectDraft.current) {
          const p0 = rectDraft.current;
          rectDraft.current = null;
          if (Math.hypot(img[0] - p0[0], img[1] - p0[1]) > 3) {
            void commitNew(t, [p0, img], stateRef.current.draft?.color ?? nextColor());
          } else {
            set({ draft: null });
          }
        }
      },

      keyDown(ev) {
        if (ev.key === "Escape") {
          if (stateRef.current.draft) {
            set({ draft: null });
            rectDraft.current = null;
            return true;
          }
          if (stateRef.current.selectedId) {
            set({ selectedId: null });
            return true;
          }
        }
        if ((ev.key === "Delete" || ev.key === "Backspace") && stateRef.current.selectedId) {
          void deleteSelected();
          return true;
        }
        return false;
      },
    }),
    // controller closes over refs only; stable
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  return {
    stateRef,
    tool: toolRef.current,
    setTool,
    selectById,
    updateSelected,
    deleteSelected,
    controller,
    error,
    selected:
      stateRef.current.annotations.find((a) => a.id === stateRef.current.selectedId) ??
      null,
    mppX,
    mppY,
    geo,
  };
}
