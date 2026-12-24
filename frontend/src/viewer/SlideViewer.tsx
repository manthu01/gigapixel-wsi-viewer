import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Slide } from "../api";
import type { AppConfig } from "../config";
import { DemoBanner } from "../DemoBanner";
import { Credit } from "../Credit";
import {
  type CanvasSize,
  type SlideGeometry,
  type Viewport,
  clampViewport,
  fitViewport,
  viewportFromHash,
  viewportToHash,
} from "./coords";
import { idealLevel } from "./levels";
import { TileCache } from "./TileCache";
import { TileLoader } from "./TileLoader";
import {
  type RenderStats,
  overviewTiles,
  renderTiles,
} from "./renderer";
import { type TileId, levelGrid, tileKey } from "./tiles";
import { profiler } from "./profile";
import { attachInput } from "./input";
import { PyramidInspector, type InspectorData } from "./PyramidInspector";
import { ScaleBar } from "./ScaleBar";
import { Minimap } from "./Minimap";
import { useAnnotationTools } from "./annotations/useAnnotationTools";
import { renderAnnotations } from "./annotations/render";
import { AnnotationToolbar } from "./annotations/AnnotationToolbar";

const PINNED_LEVEL_MAX = 5;
const CACHE_SIZE = 600;

export function SlideViewer({
  slide,
  onBack,
  config,
}: {
  slide: Slide;
  onBack: () => void;
  config: AppConfig | null;
}) {
  const geo: SlideGeometry = useMemo(
    () => ({
      width: slide.width!,
      height: slide.height!,
      maxLevel: slide.maxLevel!,
      tileSize: slide.tileSize,
      overlap: slide.overlap,
    }),
    [slide],
  );

  const wrapRef = useRef<HTMLDivElement>(null);
  const tileCanvasRef = useRef<HTMLCanvasElement>(null);
  const overlayCanvasRef = useRef<HTMLCanvasElement>(null);

  // --- mutable, non-React state (SPEC.md 6.1) ---
  const vpRef = useRef<Viewport>({ cx: geo.width / 2, cy: geo.height / 2, scale: 0.001 });
  const sizeRef = useRef<CanvasSize>({ width: 1, height: 1 });
  const dprRef = useRef<number>(Math.max(1, Math.min(window.devicePixelRatio || 1, 3)));
  const levelRef = useRef<number | null>(null);
  const dirtyRef = useRef(true);
  const overlayDirtyRef = useRef(true);
  const renderStatsRef = useRef<RenderStats>({
    level: 0,
    drawnAtLevel: 0,
    drawnFromAncestor: 0,
    missingNoFallback: 0,
  });
  const fpsRef = useRef(0);

  const cache = useMemo(() => new TileCache(CACHE_SIZE, PINNED_LEVEL_MAX), [slide.id]);
  const loader = useMemo(
    () =>
      new TileLoader(
        (t: TileId) => `/api/slides/${slide.id}/tiles/${t.level}/${t.col}_${t.row}.jpg`,
        (t, bmp) => {
          cache.set(t, bmp);
          dirtyRef.current = true;
        },
        geo.maxLevel,
      ),
    [slide.id, geo.maxLevel, cache],
  );

  const perLevelTotal = useMemo(() => {
    const out = new Array(geo.maxLevel + 1).fill(0);
    for (let l = 0; l <= geo.maxLevel; l++) {
      const [c, r] = levelGrid(geo, l);
      out[l] = c * r;
    }
    return out;
  }, [geo]);

  // --- slow-tick React state for the chrome (HUD, inspector) ---
  const [hud, setHud] = useState<InspectorData & { fracLevel: number }>(() => ({
    maxLevel: geo.maxLevel,
    activeLevel: 0,
    perLevelCached: [],
    perLevelInFlight: [],
    perLevelTotal,
    cacheSize: 0,
    cacheMax: CACHE_SIZE,
    inFlight: 0,
    queued: 0,
    loaded: 0,
    failed: 0,
    fps: 0,
    fracLevel: 0,
  }));
  const [vpTick, setVpTick] = useState(0); // bump to re-render minimap/scalebar

  // --- annotations (SPEC.md 5.1 / 6.8) ---
  const annot = useAnnotationTools(slide.id, geo, slide.mppX, slide.mppY, vpRef, () => {
    overlayDirtyRef.current = true;
  });

  // --- size the canvases to the container * dpr ---
  const resize = () => {
    const wrap = wrapRef.current;
    if (!wrap) return;
    const r = wrap.getBoundingClientRect();
    const cs = { width: Math.round(r.width), height: Math.round(r.height) };
    sizeRef.current = cs;
    const dpr = dprRef.current;
    for (const cv of [tileCanvasRef.current, overlayCanvasRef.current]) {
      if (!cv) continue;
      cv.width = Math.round(cs.width * dpr);
      cv.height = Math.round(cs.height * dpr);
      cv.style.width = `${cs.width}px`;
      cv.style.height = `${cs.height}px`;
    }
    vpRef.current = clampViewport(vpRef.current, geo, cs);
    dirtyRef.current = true;
    overlayDirtyRef.current = true;
  };

  useLayoutEffect(() => {
    resize();
    // initial viewport: URL hash if present and valid, else fit
    const fromHash = viewportFromHash(window.location.hash, geo);
    vpRef.current = clampViewport(
      fromHash ?? fitViewport(geo, sizeRef.current),
      geo,
      sizeRef.current,
    );
    dirtyRef.current = true;
    const ro = new ResizeObserver(resize);
    if (wrapRef.current) ro.observe(wrapRef.current);
    return () => ro.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slide.id]);

  // --- prefetch + protect the overview tiles (SPEC.md 6.5) ---
  useEffect(() => {
    const ov = overviewTiles(geo, PINNED_LEVEL_MAX);
    loader.protect(ov.map(tileKey));
    for (const t of ov) loader.request(t, -1);
    return () => loader.dispose();
  }, [geo, loader]);

  // --- the render loop (SPEC.md 6.1) ---
  useEffect(() => {
    const ctx = tileCanvasRef.current?.getContext("2d", { alpha: false });
    const overlayCtx = overlayCanvasRef.current?.getContext("2d");
    if (!ctx || !overlayCtx) return;
    let raf = 0;
    let timer = 0;
    let frames = 0;
    let fpsWindowStart = performance.now();

    const tick = () => {
      const tilesMoved = dirtyRef.current;
      let renderTimings = null;
      if (dirtyRef.current) {
        const t0 = performance.now();
        try {
          const res = renderTiles(
            ctx,
            vpRef.current,
            sizeRef.current,
            { geo, cache, loader, dpr: dprRef.current },
            levelRef.current,
          );
          levelRef.current = res.stats.level;
          renderStatsRef.current = res.stats;
          renderTimings = res.timings;
          if (res.complete) dirtyRef.current = false;
        } catch (err) {
          dirtyRef.current = false;
          console.error("[viewer] render frame threw", err);
        }
        const dt = performance.now() - t0;
        if (dt > 40) console.warn(`[viewer] slow frame ${dt.toFixed(0)}ms`);
      }
      // Annotations redraw when the viewport moved (they must track the tissue)
      // or when a shape / selection / draft changed.
      if (tilesMoved || overlayDirtyRef.current) {
        try {
          renderAnnotations(
            overlayCtx,
            dprRef.current,
            vpRef.current,
            sizeRef.current,
            {
              ...annot.stateRef.current,
              mppX: slide.mppX,
              mppY: slide.mppY,
            },
          );
        } catch (err) {
          console.error("[viewer] annotation frame threw", err);
        }
        overlayDirtyRef.current = false;
      }
      profiler.record(tilesMoved, renderTimings);
      frames++;
      const now = performance.now();
      if (now - fpsWindowStart >= 500) {
        fpsRef.current = (frames * 1000) / (now - fpsWindowStart);
        frames = 0;
        fpsWindowStart = now;
      }
      schedule();
    };
    // rAF while the tab is visible; a slow timer keeps the canvas from freezing
    // (and going stale) when it is backgrounded — rAF is paused for hidden tabs.
    const schedule = () => {
      if (document.hidden) timer = window.setTimeout(tick, 200);
      else raf = requestAnimationFrame(tick);
    };
    const onVisible = () => {
      dirtyRef.current = true;
    };
    document.addEventListener("visibilitychange", onVisible);
    schedule();

    // Phase 6 profiling hook: run N render passes synchronously across a zoom
    // sweep and return the sub-phase breakdown. Synchronous so it measures the
    // real per-pass cost even where rAF is paused (a backgrounded tab). The
    // scheduling budget (16.7 ms at 60 fps) is a separate concern.
    window.__renderProbe = (passes = 400) => {
      const saved = { ...vpRef.current };
      const savedLevel = levelRef.current;
      const { maxLevel } = geo;
      const fit = fitViewport(geo, sizeRef.current).scale;
      profiler.start();
      for (let i = 0; i < passes; i++) {
        // triangle wave: fit-scale (overview) up to full resolution and back,
        // panning as it goes — a sustained zoom sweep across every level.
        const phase = (i / passes) * 2;
        const k = phase < 1 ? phase : 2 - phase;
        vpRef.current = clampViewport(
          {
            cx: saved.cx + Math.sin(i / 7) * 400,
            cy: saved.cy + Math.cos(i / 9) * 400,
            scale: fit * Math.pow(2, k * (maxLevel - 6)),
          },
          geo,
          sizeRef.current,
        );
        const res = renderTiles(
          ctx,
          vpRef.current,
          sizeRef.current,
          { geo, cache, loader, dpr: dprRef.current },
          levelRef.current,
        );
        levelRef.current = res.stats.level;
        profiler.record(true, res.timings);
      }
      profiler.stop();
      vpRef.current = saved;
      levelRef.current = savedLevel;
      dirtyRef.current = true;
      return profiler.report();
    };

    return () => {
      cancelAnimationFrame(raf);
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
      delete window.__renderProbe;
    };
  }, [geo, cache, loader]);

  // --- input ---
  useEffect(() => {
    const el = overlayCanvasRef.current;
    if (!el) return;
    return attachInput({
      el,
      vp: vpRef,
      size: () => sizeRef.current,
      geo,
      onChange: () => {
        dirtyRef.current = true;
        overlayDirtyRef.current = true;
      },
      controller: () => annot.controller,
    });
  }, [geo, annot.controller]);

  // --- cursor reflects the active tool ---
  useEffect(() => {
    const el = overlayCanvasRef.current;
    if (!el) return;
    el.style.cursor =
      annot.tool === "pan" ? "grab" : annot.tool === "select" ? "default" : "crosshair";
  }, [annot.tool]);

  // --- slow tick: copy refs into React state for the chrome ---
  useEffect(() => {
    const id = window.setInterval(() => {
      const st = loader.stats();
      const rs = renderStatsRef.current;
      setHud({
        maxLevel: geo.maxLevel,
        activeLevel: rs.level,
        perLevelCached: cache.perLevelCounts(geo.maxLevel),
        perLevelInFlight: st.perLevelInFlight,
        perLevelTotal,
        cacheSize: cache.size,
        cacheMax: CACHE_SIZE,
        inFlight: st.inFlight,
        queued: st.queued,
        loaded: st.loaded,
        failed: st.failed,
        fps: fpsRef.current,
        fracLevel: idealLevel(vpRef.current.scale, geo.maxLevel),
      });
      setVpTick((t) => (t + 1) % 1_000_000);
    }, 100);
    return () => window.clearInterval(id);
  }, [geo, cache, loader, perLevelTotal]);

  // --- persist the viewport in the URL hash (SPEC.md 6.7) so a hard refresh
  //     restores position, and a region is a shareable link ---
  useEffect(() => {
    let last = "";
    const id = window.setInterval(() => {
      const h = `#slide=${slide.id}&${viewportToHash(vpRef.current, geo)}`;
      if (h !== last && h !== window.location.hash) {
        history.replaceState(null, "", h);
        last = h;
      }
    }, 400);
    return () => window.clearInterval(id);
  }, [geo, slide.id]);

  useEffect(() => () => cache.clear(), [cache]);

  const vp = vpRef.current;
  void vpTick;
  const nativePct = Math.round(vp.scale * 100);

  return (
    <div className="viewer" ref={wrapRef}>
      <canvas ref={tileCanvasRef} className="tile-canvas" />
      <canvas ref={overlayCanvasRef} className="overlay-canvas" />

      <div className="viewer-topbar">
        <button onClick={onBack}>&larr; slides</button>
        <span className="hud-name">{slide.name}</span>
        <span className="mono">
          {slide.width}&times;{slide.height}px
        </span>
        <span className="mono">
          L{hud.activeLevel} · {hud.fracLevel.toFixed(2)} · {nativePct}% native
        </span>
      </div>

      <AnnotationToolbar
        tool={annot.tool}
        setTool={annot.setTool}
        selected={annot.selected}
        count={annot.stateRef.current.annotations.length}
        mppX={slide.mppX}
        mppY={slide.mppY}
        onUpdate={annot.updateSelected}
        onDelete={annot.deleteSelected}
      />

      {annot.error && <div className="annot-error mono">{annot.error}</div>}

      <div className="viewer-corner">
        <PyramidInspector data={hud} />
      </div>

      <div className="viewer-credits">
        <Credit slide={slide} />
        {config && <DemoBanner config={config} compact />}
      </div>

      <div className="viewer-bottom">
        <ScaleBar mpp={slide.mppX} scale={vp.scale} />
        <Minimap
          thumbnailUrl={slide.thumbnailUrl}
          geo={geo}
          viewport={vp}
          canvasSize={sizeRef.current}
          onJump={(ix, iy) => {
            vpRef.current = clampViewport(
              { ...vpRef.current, cx: ix, cy: iy },
              geo,
              sizeRef.current,
            );
            dirtyRef.current = true;
          }}
        />
      </div>
    </div>
  );
}
