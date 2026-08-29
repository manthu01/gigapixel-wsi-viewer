import { describe, it, expect } from "vitest";
import {
  type CanvasSize,
  type SlideGeometry,
  type Viewport,
  fitViewport,
} from "./coords";
import {
  levelPixelSize,
  levelGrid,
  totalTiles,
  tileContentImageRect,
  tileBitmapContentBox,
  ancestorTile,
  visibleTiles,
  intersectRect,
} from "./tiles";

const GEO: SlideGeometry = {
  width: 46000,
  height: 32914,
  maxLevel: 16,
  tileSize: 256,
  overlap: 1,
};

describe("level pixel size and grid", () => {
  it("max level is full resolution, level 0 is one pixel", () => {
    expect(levelPixelSize(GEO, 16)).toEqual([46000, 32914]);
    expect(levelPixelSize(GEO, 0)).toEqual([1, 1]);
  });

  it("grid is ceil(levelPx / tileSize)", () => {
    const [w, h] = levelPixelSize(GEO, 16);
    expect(levelGrid(GEO, 16)).toEqual([Math.ceil(w / 256), Math.ceil(h / 256)]);
  });

  it("total tile count matches the backend estimate (~30k for CMU-1)", () => {
    const n = totalTiles(GEO);
    expect(n).toBeGreaterThan(20_000);
    expect(n).toBeLessThan(40_000);
  });
});

describe("tile content rect", () => {
  it("content rects tile the level exactly", () => {
    const level = 16;
    const [cols, rows] = levelGrid(GEO, level);
    let area = 0;
    for (let row = 0; row < rows; row++) {
      for (let col = 0; col < cols; col++) {
        const [x0, y0, x1, y1] = tileContentImageRect(GEO, { level, col, row });
        area += (x1 - x0) * (y1 - y0);
      }
    }
    expect(area).toBe(GEO.width * GEO.height);
  });

  it("bitmap content box has the overlap offset only where there is a neighbour", () => {
    const origin = tileBitmapContentBox(GEO, { level: 16, col: 0, row: 0 });
    expect(origin.offsetX).toBe(0);
    expect(origin.offsetY).toBe(0);
    const interior = tileBitmapContentBox(GEO, { level: 16, col: 3, row: 3 });
    expect(interior.offsetX).toBe(1);
    expect(interior.offsetY).toBe(1);
    expect(interior.width).toBe(256);
  });
});

describe("ancestorTile", () => {
  it("walks up the pyramid by bit-shifting the index", () => {
    expect(ancestorTile({ level: 16, col: 13, row: 9 }, 1)).toEqual({
      level: 15,
      col: 6,
      row: 4,
    });
    expect(ancestorTile({ level: 16, col: 13, row: 9 }, 4)).toEqual({
      level: 12,
      col: 0,
      row: 0,
    });
  });

  it("an ancestor's content rect contains the descendant's", () => {
    const t = { level: 16, col: 40, row: 25 };
    const [dx0, dy0, dx1, dy1] = tileContentImageRect(GEO, t);
    const anc = ancestorTile(t, 3);
    const [ax0, ay0, ax1, ay1] = tileContentImageRect(GEO, anc);
    expect(ax0).toBeLessThanOrEqual(dx0);
    expect(ay0).toBeLessThanOrEqual(dy0);
    expect(ax1).toBeGreaterThanOrEqual(dx1);
    expect(ay1).toBeGreaterThanOrEqual(dy1);
  });
});

describe("visibleTiles", () => {
  const cs: CanvasSize = { width: 1280, height: 800 };

  it("fit view at a low level yields the whole (tiny) grid", () => {
    const vp = fitViewport(GEO, cs);
    const vs = visibleTiles(GEO, vp, cs, 6, 1);
    const [cols, rows] = levelGrid(GEO, 6);
    expect(vs.tiles.length).toBe(cols * rows);
  });

  it("zoomed in, only a handful of tiles are visible", () => {
    const vp: Viewport = { cx: 23000, cy: 16000, scale: 1 };
    const vs = visibleTiles(GEO, vp, cs, 16, 1);
    // ~ (1280/256 + 2) x (800/256 + 2) = 7 x 5-ish
    expect(vs.tiles.length).toBeLessThan(60);
    expect(vs.tiles.length).toBeGreaterThan(20);
  });

  it("orders tiles nearest-to-centre first", () => {
    const vp: Viewport = { cx: 23000, cy: 16000, scale: 1 };
    const vs = visibleTiles(GEO, vp, cs, 16, 2);
    const centreCol = 23000 / 256;
    const centreRow = 16000 / 256;
    const d = (t: { col: number; row: number }) =>
      (t.col + 0.5 - centreCol) ** 2 + (t.row + 0.5 - centreRow) ** 2;
    for (let i = 1; i < vs.tiles.length; i++) {
      expect(d(vs.tiles[i - 1])).toBeLessThanOrEqual(d(vs.tiles[i]) + 1e-9);
    }
  });

  it("clamps to the grid at the slide edges", () => {
    const vp: Viewport = { cx: 0, cy: 0, scale: 1 };
    const vs = visibleTiles(GEO, vp, cs, 16, 3);
    for (const t of vs.tiles) {
      expect(t.col).toBeGreaterThanOrEqual(0);
      expect(t.row).toBeGreaterThanOrEqual(0);
    }
  });
});

describe("intersectRect", () => {
  it("returns the overlap or null", () => {
    expect(intersectRect([0, 0, 10, 10], [5, 5, 20, 20])).toEqual([5, 5, 10, 10]);
    expect(intersectRect([0, 0, 10, 10], [20, 20, 30, 30])).toBeNull();
  });
});
