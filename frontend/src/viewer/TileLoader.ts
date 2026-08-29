/**
 * Tile fetching (SPEC.md 6.6).
 *
 * - `createImageBitmap`, not `new Image()` — decodes off the main thread and
 *   returns something the canvas can blit without a further synchronous decode.
 * - An `AbortController` per request. When the viewport moves so that an
 *   in-flight tile is no longer wanted, its fetch is aborted — otherwise a fast
 *   zoom queues hundreds of dead requests ahead of the ones that matter.
 * - A small priority queue ordered by distance from the viewport centre, with
 *   in-flight requests capped (~12).
 * - Deduplication: two rapid viewport changes wanting the same tile share one
 *   promise.
 * - 404s (edge tiles, level races) are remembered so they are never re-fetched.
 */
import { type TileId, tileKey } from "./tiles";

const MAX_IN_FLIGHT = 12;

interface QueueItem {
  id: TileId;
  key: string;
  priority: number; // smaller = fetch sooner
}

export interface LoaderStats {
  inFlight: number;
  queued: number;
  loaded: number;
  failed: number;
  perLevelInFlight: number[];
}

export class TileLoader {
  private queue: QueueItem[] = [];
  private inFlight = new Map<string, AbortController>();
  private missing = new Set<string>();
  private protectedKeys = new Set<string>();
  private loaded = 0;
  private failed = 0;

  constructor(
    private readonly urlFor: (id: TileId) => string,
    private readonly onLoaded: (id: TileId, bmp: ImageBitmap) => void,
    private readonly maxLevel: number,
  ) {}

  /** Is this tile known not to exist on the server? */
  isMissing(key: string): boolean {
    return this.missing.has(key);
  }

  isPending(key: string): boolean {
    return this.inFlight.has(key) || this.queue.some((q) => q.key === key);
  }

  request(id: TileId, priority: number): void {
    const key = tileKey(id);
    if (this.missing.has(key) || this.inFlight.has(key)) return;
    const existing = this.queue.find((q) => q.key === key);
    if (existing) {
      existing.priority = Math.min(existing.priority, priority);
      return;
    }
    this.queue.push({ id, key, priority });
    this.pump();
  }

  /**
   * Keys that `retain` must never drop — the pinned overview tiles, which are
   * the progressive-fallback renderer's last resort and must finish loading
   * even if the user zooms away from them immediately.
   */
  protect(keys: Iterable<string>): void {
    this.protectedKeys = new Set(keys);
  }

  /**
   * Tell the loader which tiles are still wanted. Anything in flight or queued
   * that is not in `keep` (or protected) is aborted / dropped.
   */
  retain(keep: Set<string>): void {
    const wanted = (key: string) => keep.has(key) || this.protectedKeys.has(key);
    this.queue = this.queue.filter((q) => wanted(q.key));
    for (const [key, ctrl] of this.inFlight) {
      if (!wanted(key)) {
        ctrl.abort();
        this.inFlight.delete(key);
      }
    }
    this.pump();
  }

  private pump(): void {
    if (this.queue.length === 0 || this.inFlight.size >= MAX_IN_FLIGHT) return;
    this.queue.sort((a, b) => a.priority - b.priority);
    // `shift()` always advances, so this terminates when the queue drains even
    // if some entries turn out to be already in flight or known-missing.
    while (this.inFlight.size < MAX_IN_FLIGHT && this.queue.length > 0) {
      const item = this.queue.shift()!;
      if (this.inFlight.has(item.key) || this.missing.has(item.key)) continue;
      void this.fetchTile(item.id, item.key);
    }
  }

  private async fetchTile(id: TileId, key: string): Promise<void> {
    const ctrl = new AbortController();
    this.inFlight.set(key, ctrl);
    try {
      const res = await fetch(this.urlFor(id), { signal: ctrl.signal });
      if (res.status === 404) {
        this.missing.add(key);
        return;
      }
      if (!res.ok) throw new Error(`tile ${key} -> ${res.status}`);
      const blob = await res.blob();
      const bmp = await createImageBitmap(blob);
      this.loaded++;
      this.onLoaded(id, bmp);
    } catch (err) {
      if ((err as Error)?.name !== "AbortError") this.failed++;
    } finally {
      this.inFlight.delete(key);
      this.pump();
    }
  }

  stats(): LoaderStats {
    const perLevel = new Array(this.maxLevel + 1).fill(0);
    for (const key of this.inFlight.keys()) {
      const level = Number(key.split("/")[0]);
      if (level >= 0 && level <= this.maxLevel) perLevel[level]++;
    }
    return {
      inFlight: this.inFlight.size,
      queued: this.queue.length,
      loaded: this.loaded,
      failed: this.failed,
      perLevelInFlight: perLevel,
    };
  }

  dispose(): void {
    for (const ctrl of this.inFlight.values()) ctrl.abort();
    this.inFlight.clear();
    this.queue = [];
  }
}
