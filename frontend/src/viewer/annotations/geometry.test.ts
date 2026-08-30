import { describe, it, expect } from "vitest";
import {
  type Pt,
  geometryToPoints,
  pointsToGeometry,
  handlesFor,
  moveHandle,
  translatePoints,
  bboxOf,
  polygonArea,
  areaPx2,
  areaMicrons2,
  distToSegment,
  pointInPolygon,
  pointInEllipse,
  hitTest,
} from "./geometry";

describe("geometry <-> points round-trip", () => {
  it("polygon", () => {
    const pts: Pt[] = [
      [10, 10],
      [20, 10],
      [15, 25],
    ];
    const g = pointsToGeometry("polygon", pts);
    expect(g.type).toBe("Polygon");
    expect(geometryToPoints("polygon", g)).toEqual(pts);
  });

  it("rectangle normalises corners", () => {
    const g = pointsToGeometry("rectangle", [
      [30, 40],
      [10, 20],
    ]);
    expect(g.coordinates).toEqual([
      [10, 20],
      [30, 40],
    ]);
  });

  it("point", () => {
    const g = pointsToGeometry("point", [[123, 456]]);
    expect(geometryToPoints("point", g)).toEqual([[123, 456]]);
  });

  it("polyline stays an open list", () => {
    const pts: Pt[] = [
      [0, 0],
      [5, 5],
      [10, 0],
    ];
    expect(geometryToPoints("polyline", pointsToGeometry("polyline", pts))).toEqual(pts);
  });
});

describe("handles + editing", () => {
  it("rectangle exposes 4 corner handles from its bbox", () => {
    const h = handlesFor("rectangle", [
      [10, 20],
      [30, 40],
    ]);
    expect(h).toEqual([
      [10, 20],
      [30, 20],
      [30, 40],
      [10, 40],
    ]);
  });

  it("dragging a rectangle corner keeps the opposite corner fixed", () => {
    const pts: Pt[] = [
      [10, 10],
      [30, 30],
    ];
    // drag BR (index 2) outward
    const next = moveHandle("rectangle", pts, 2, [50, 60]);
    expect(next).toEqual([
      [10, 10],
      [50, 60],
    ]);
  });

  it("dragging a rectangle corner past the opposite re-normalises", () => {
    const pts: Pt[] = [
      [10, 10],
      [30, 30],
    ];
    const next = moveHandle("rectangle", pts, 2, [0, 0]); // BR dragged above TL
    expect(next).toEqual([
      [0, 0],
      [10, 10],
    ]);
  });

  it("dragging a polygon vertex moves only that vertex", () => {
    const pts: Pt[] = [
      [0, 0],
      [10, 0],
      [5, 10],
    ];
    expect(moveHandle("polygon", pts, 1, [99, 99])).toEqual([
      [0, 0],
      [99, 99],
      [5, 10],
    ]);
  });

  it("translatePoints shifts everything", () => {
    expect(
      translatePoints(
        [
          [1, 2],
          [3, 4],
        ],
        10,
        -5,
      ),
    ).toEqual([
      [11, -3],
      [13, -1],
    ]);
  });
});

describe("measurement", () => {
  it("shoelace area of a unit square is 1", () => {
    expect(
      polygonArea([
        [0, 0],
        [1, 0],
        [1, 1],
        [0, 1],
      ]),
    ).toBeCloseTo(1);
  });

  it("area is orientation-independent", () => {
    const cw: Pt[] = [
      [0, 0],
      [0, 2],
      [3, 2],
      [3, 0],
    ];
    expect(polygonArea(cw)).toBeCloseTo(6);
  });

  it("rectangle and ellipse areas", () => {
    const box: Pt[] = [
      [0, 0],
      [10, 4],
    ];
    expect(areaPx2("rectangle", box)).toBeCloseTo(40);
    expect(areaPx2("ellipse", box)).toBeCloseTo(Math.PI * 5 * 2);
    expect(areaPx2("point", box)).toBeNull();
  });

  it("µm² scales by mpp_x·mpp_y", () => {
    const box: Pt[] = [
      [0, 0],
      [100, 100],
    ];
    expect(areaMicrons2("rectangle", box, 0.25, 0.25)).toBeCloseTo(10000 * 0.0625);
    expect(areaMicrons2("rectangle", box, null, 0.25)).toBeNull();
  });
});

describe("hit testing (image space, SPEC.md 6.8)", () => {
  const poly: Pt[] = [
    [0, 0],
    [100, 0],
    [100, 100],
    [0, 100],
  ];

  it("prefers a nearby handle", () => {
    expect(hitTest("polygon", poly, [2, 2], 5)).toEqual({ type: "handle", index: 0 });
  });

  it("falls to body when inside and away from handles", () => {
    expect(hitTest("polygon", poly, [50, 50], 5)).toEqual({ type: "body" });
  });

  it("misses entirely when outside and far from edges", () => {
    expect(hitTest("polygon", poly, [200, 200], 5)).toBeNull();
  });

  it("catches an edge for a polyline (no fill)", () => {
    const line: Pt[] = [
      [0, 0],
      [100, 0],
    ];
    expect(hitTest("polyline", line, [50, 3], 5)).toEqual({ type: "edge", index: 0 });
    expect(hitTest("polyline", line, [50, 20], 5)).toBeNull();
  });

  it("tolerance is absolute image px (caller scales by 1/scale)", () => {
    // 4 px away from vertex: hit with tol 5, miss with tol 3
    expect(hitTest("polygon", poly, [4, 0], 5)).toEqual({ type: "handle", index: 0 });
    expect(hitTest("polygon", poly, [4, 0], 3)?.type).not.toBe("handle");
  });

  it("distToSegment / pointInEllipse basics", () => {
    expect(distToSegment([5, 5], [0, 0], [10, 0])).toBeCloseTo(5);
    expect(pointInEllipse([50, 50], [[0, 0], [100, 100]])).toBe(true);
    expect(pointInEllipse([2, 2], [[0, 0], [100, 100]])).toBe(false);
  });

  it("bboxOf", () => {
    expect(
      bboxOf([
        [5, 9],
        [1, 20],
        [8, 3],
      ]),
    ).toEqual([1, 3, 8, 20]);
  });

  it("pointInPolygon on a concave shape", () => {
    const c: Pt[] = [
      [0, 0],
      [10, 0],
      [10, 10],
      [5, 10],
      [5, 5],
      [0, 5],
    ];
    expect(pointInPolygon([2, 2], c)).toBe(true); // bottom strip
    expect(pointInPolygon([7, 7], c)).toBe(true); // right column
    expect(pointInPolygon([2, 7], c)).toBe(false); // the notch
  });
});
