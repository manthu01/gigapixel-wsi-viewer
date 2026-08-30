/**
 * Render-loop profiler (SPEC.md 8, Phase 6).
 *
 * A ring buffer of per-frame samples — the interval since the previous frame
 * and the render pass's sub-phase timings. `window.__viewerProfile` exposes
 * start / stop / report so a scripted zoom (or DevTools) can pull a breakdown
 * of where frame time goes without a build flag.
 */
import type { RenderTimings } from "./renderer";

export interface FrameSample {
  t: number; // performance.now() at frame end
  interval: number; // ms since previous recorded frame (0 for the first)
  drew: boolean; // did the tile canvas redraw this frame?
  render: RenderTimings | null;
}

const CAP = 2000;

class Profiler {
  private buf: FrameSample[] = [];
  private last = 0;
  recording = false;

  start(): void {
    this.buf = [];
    this.last = 0;
    this.recording = true;
  }

  stop(): void {
    this.recording = false;
  }

  record(drew: boolean, render: RenderTimings | null): void {
    if (!this.recording) return;
    const now = performance.now();
    const interval = this.last ? now - this.last : 0;
    this.last = now;
    this.buf.push({ t: now, interval, drew, render });
    if (this.buf.length > CAP) this.buf.shift();
  }

  /** Percentile summary of frame intervals and the render sub-phases. */
  report() {
    const frames = this.buf.filter((s) => s.interval > 0);
    const intervals = frames.map((s) => s.interval);
    const drew = frames.filter((s) => s.render);
    const phase = (k: keyof RenderTimings) =>
      pctl(drew.map((s) => s.render![k] as number));

    return {
      frames: frames.length,
      windowMs: intervals.reduce((a, b) => a + b, 0),
      fps: intervals.length
        ? 1000 / (intervals.reduce((a, b) => a + b, 0) / intervals.length)
        : 0,
      frameInterval: pctl(intervals),
      redrawFrames: drew.length,
      render: {
        total: phase("total"),
        visible: phase("visible"),
        clear: phase("clear"),
        fallback: phase("fallback"),
        sharp: phase("sharp"),
        retain: phase("retain"),
      },
      visibleTiles: pctl(drew.map((s) => s.render!.visibleCount)),
    };
  }
}

function pctl(xs: number[]) {
  if (!xs.length) return { n: 0, p50: 0, p95: 0, p99: 0, max: 0, avg: 0 };
  const s = [...xs].sort((a, b) => a - b);
  const at = (p: number) => s[Math.min(s.length - 1, Math.floor((p / 100) * s.length))];
  return {
    n: s.length,
    p50: round(at(50)),
    p95: round(at(95)),
    p99: round(at(99)),
    max: round(s[s.length - 1]),
    avg: round(s.reduce((a, b) => a + b, 0) / s.length),
  };
}

const round = (x: number) => Math.round(x * 100) / 100;

export const profiler = new Profiler();

declare global {
  interface Window {
    __viewerProfile?: {
      start: () => void;
      stop: () => void;
      report: () => unknown;
    };
    /** Phase 6: run N synchronous render passes across a zoom sweep, return the
     *  sub-phase breakdown. Installed by SlideViewer while mounted. */
    __renderProbe?: (passes?: number) => unknown;
  }
}

if (typeof window !== "undefined") {
  window.__viewerProfile = {
    start: () => profiler.start(),
    stop: () => profiler.stop(),
    report: () => profiler.report(),
  };
}
