import { describe, it, expect } from "vitest";
import { idealLevel, selectLevel } from "./levels";

describe("idealLevel", () => {
  it("is maxLevel at 1:1 and drops one per halving", () => {
    expect(idealLevel(1, 16)).toBe(16);
    expect(idealLevel(0.5, 16)).toBe(15);
    expect(idealLevel(0.25, 16)).toBe(14);
  });

  it("clamps to [0, maxLevel]", () => {
    expect(idealLevel(1e-9, 16)).toBe(0);
    expect(idealLevel(1000, 16)).toBe(16);
  });
});

describe("selectLevel", () => {
  it("ceil-rounds when there is no current level", () => {
    // ideal 14.3 -> level 15 (sharper, downscaled)
    expect(selectLevel(2 ** (14.3 - 16), 16, null)).toBe(15);
    expect(selectLevel(2 ** (14.0 - 16), 16, null)).toBe(14);
  });

  it("holds the current level inside the hysteresis band", () => {
    // sitting at level 15; ideal drifts to 14.9 -> still within (13.85, 15.15]
    expect(selectLevel(2 ** (14.9 - 16), 16, 15)).toBe(15);
    // ideal 15.1 -> still <= 15.15, hold
    expect(selectLevel(2 ** (15.1 - 16), 16, 15)).toBe(15);
  });

  it("switches once the ideal leaves the band", () => {
    // zoom in past 15 + 0.15
    expect(selectLevel(2 ** (15.2 - 16), 16, 15)).toBe(16);
    // zoom out past 15 - 1 - 0.15 = 13.85
    expect(selectLevel(2 ** (13.8 - 16), 16, 15)).toBe(14);
  });

  it("does not thrash across a boundary with small oscillations", () => {
    let level: number | null = null;
    const seq = [14.0, 14.02, 13.99, 14.03, 13.98, 14.01];
    const seen = new Set<number>();
    for (const z of seq) {
      level = selectLevel(2 ** (z - 16), 16, level);
      seen.add(level);
    }
    expect(seen.size).toBe(1);
  });
});
