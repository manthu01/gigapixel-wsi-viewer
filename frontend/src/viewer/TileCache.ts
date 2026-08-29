/**
 * LRU tile cache (SPEC.md 6.6).
 *
 * ~600 decoded `ImageBitmap`s. Evicted bitmaps get `.close()` called on them —
 * they hold GPU-side memory that GC will not reclaim promptly. The lowest few
 * pyramid levels are pinned: they are tiny, there are only a handful, and
 * they are the progressive-fallback renderer's last resort.
 */
import { type TileId, tileKey } from "./tiles";

interface Entry {
  bmp: ImageBitmap;
  level: number;
}

export class TileCache {
  private entries = new Map<string, Entry>(); // insertion order == LRU order

  constructor(
    private readonly max = 600,
    private readonly pinnedLevelMax = 5,
  ) {}

  has(key: string): boolean {
    return this.entries.has(key);
  }

  /** Get a bitmap and mark it most-recently-used. */
  get(key: string): ImageBitmap | undefined {
    const e = this.entries.get(key);
    if (!e) return undefined;
    this.entries.delete(key);
    this.entries.set(key, e);
    return e.bmp;
  }

  /** Peek without touching recency (used by the stats panel). */
  peek(key: string): ImageBitmap | undefined {
    return this.entries.get(key)?.bmp;
  }

  set(id: TileId, bmp: ImageBitmap): void {
    const key = tileKey(id);
    const existing = this.entries.get(key);
    if (existing) {
      existing.bmp.close();
      this.entries.delete(key);
    }
    this.entries.set(key, { bmp, level: id.level });
    this.evict();
  }

  private evict(): void {
    if (this.entries.size <= this.max) return;
    for (const [key, e] of this.entries) {
      if (this.entries.size <= this.max) break;
      if (e.level <= this.pinnedLevelMax) continue; // pinned
      e.bmp.close();
      this.entries.delete(key);
    }
  }

  get size(): number {
    return this.entries.size;
  }

  /** Count of cached tiles per pyramid level, for the inspector. */
  perLevelCounts(maxLevel: number): number[] {
    const counts = new Array(maxLevel + 1).fill(0);
    for (const e of this.entries.values()) counts[e.level]++;
    return counts;
  }

  clear(): void {
    for (const e of this.entries.values()) e.bmp.close();
    this.entries.clear();
  }
}
