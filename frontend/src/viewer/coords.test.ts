import { describe, it, expect } from "vitest";
import {
  type SlideGeometry,
  type Viewport,
  type CanvasSize,
  imageToScreen,
  screenToImage,
  imageToLevel,
  levelToImage,
  levelScale,
  viewportImageRect,
  fitViewport,
  fitScale,
  zoomAt,
  clampViewport,
  viewportToHash,
  viewportFromHash,
} from "./coords";

const GEO: SlideGeometry = {
  width: 46000,
  height: 32914,
  maxLevel: 16,
  tileSize: 256,
  overlap: 1,
};

function mulberry32(seed: number) {
  return () => {
    seed |= 0;
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

describe("level conversions", () => {
  it("level 0 is a single pixel's worth of scale, max level is 1:1", () => {
    expect(levelScale(16, 16)).toBe(1);
    expect(levelScale(16, 15)).toBe(2);
    expect(levelScale(16, 0)).toBe(2 ** 16);
  });

  it("imageToLevel / levelToImage round-trip", () => {
    const rand = mulberry32(1);
    for (let i = 0; i < 500; i++) {
      const p = rand() * 46000;
      const level = Math.floor(rand() * 17);
      const back = levelToImage(imageToLevel(p, 16, level), 16, level);
      expect(back).toBeCloseTo(p, 6);
    }
  });
});

describe("screen <-> image round-trip (SPEC.md 6.2)", () => {
  it("screenToImage(imageToScreen(p)) ≈ p for random p and viewport", () => {
    const rand = mulberry32(42);
    for (let i = 0; i < 2000; i++) {
      const vp: Viewport = {
        cx: rand() * 46000,
        cy: rand() * 32914,
        scale: 2 ** (rand() * 20 - 16), // ~1.5e-5 .. 16
      };
      const cs: CanvasSize = {
        width: 200 + rand() * 3000,
        height: 200 + rand() * 2000,
      };
      const px = rand() * 46000;
      const py = rand() * 32914;
      const [sx, sy] = imageToScreen(px, py, vp, cs);
      const [bx, by] = screenToImage(sx, sy, vp, cs);
      expect(bx).toBeCloseTo(px, 3);
      expect(by).toBeCloseTo(py, 3);
    }
  });

  it("the viewport centre maps to the canvas centre", () => {
    const cs: CanvasSize = { width: 1280, height: 800 };
    const vp: Viewport = { cx: 12345, cy: 6789, scale: 0.02 };
    const [sx, sy] = imageToScreen(vp.cx, vp.cy, vp, cs);
    expect(sx).toBeCloseTo(640);
    expect(sy).toBeCloseTo(400);
  });
});

describe("viewportImageRect", () => {
  it("matches the corners from screenToImage", () => {
    const cs: CanvasSize = { width: 1000, height: 600 };
    const vp: Viewport = { cx: 20000, cy: 15000, scale: 0.05 };
    const [x0, y0, x1, y1] = viewportImageRect(vp, cs);
    const [cx0, cy0] = screenToImage(0, 0, vp, cs);
    const [cx1, cy1] = screenToImage(cs.width, cs.height, vp, cs);
    expect(x0).toBeCloseTo(cx0);
    expect(y0).toBeCloseTo(cy0);
    expect(x1).toBeCloseTo(cx1);
    expect(y1).toBeCloseTo(cy1);
  });
});

describe("fit", () => {
  it("fitViewport contains the whole slide and is centred", () => {
    const cs: CanvasSize = { width: 1200, height: 900 };
    const vp = fitViewport(GEO, cs);
    expect(vp.cx).toBe(GEO.width / 2);
    expect(vp.cy).toBe(GEO.height / 2);
    const [x0, y0, x1, y1] = viewportImageRect(vp, cs);
    expect(x0).toBeLessThanOrEqual(0.001);
    expect(y0).toBeLessThanOrEqual(0.001);
    expect(x1).toBeGreaterThanOrEqual(GEO.width - 0.001);
    expect(y1).toBeGreaterThanOrEqual(GEO.height - 0.001);
  });

  it("fitScale is limited by the tighter axis", () => {
    // very wide canvas -> height is the limit
    expect(fitScale(GEO, { width: 100000, height: 900 })).toBeCloseTo(900 / GEO.height);
  });
});

describe("zoomAt (cursor-anchored zoom)", () => {
  it("keeps the point under the cursor fixed", () => {
    const cs: CanvasSize = { width: 1280, height: 800 };
    let vp: Viewport = { cx: 23000, cy: 16000, scale: 0.03 };
    const cursor: [number, number] = [900, 220];
    const before = screenToImage(cursor[0], cursor[1], vp, cs);
    vp = zoomAt(vp, vp.scale * 2.5, cursor[0], cursor[1], cs);
    const after = screenToImage(cursor[0], cursor[1], vp, cs);
    expect(after[0]).toBeCloseTo(before[0], 3);
    expect(after[1]).toBeCloseTo(before[1], 3);
  });
});

describe("clampViewport", () => {
  it("keeps scale within limits and centre near the slide", () => {
    const cs: CanvasSize = { width: 1000, height: 800 };
    const vp = clampViewport(
      { cx: 999999, cy: -999999, scale: 9999 },
      GEO,
      cs,
    );
    expect(vp.scale).toBeLessThanOrEqual(4);
    expect(vp.cx).toBeLessThanOrEqual(GEO.width);
    expect(vp.cy).toBeGreaterThanOrEqual(0);
  });
});

describe("URL hash persistence", () => {
  it("round-trips a viewport through the hash", () => {
    const cs: CanvasSize = { width: 1280, height: 800 };
    const vp = zoomAt(fitViewport(GEO, cs), 0.9, 400, 300, cs);
    const parsed = viewportFromHash("#" + viewportToHash(vp, GEO), GEO)!;
    expect(parsed.cx).toBeCloseTo(vp.cx, 0);
    expect(parsed.cy).toBeCloseTo(vp.cy, 0);
    expect(parsed.scale).toBeCloseTo(vp.scale, 3);
  });

  it("returns null on a malformed hash", () => {
    expect(viewportFromHash("#nonsense", GEO)).toBeNull();
    expect(viewportFromHash("", GEO)).toBeNull();
  });
});
