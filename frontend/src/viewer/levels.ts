/**
 * Pyramid level selection (SPEC.md 6.3).
 *
 *   idealLevel = maxLevel + log2(scale)
 *   level      = clamp(ceil(idealLevel), 0, maxLevel)
 *
 * `ceil` prefers the sharper level and downscales it — better than upscaling a
 * blurrier one. Hysteresis stops a slow zoom that sits exactly on a level
 * boundary from thrashing between two levels and re-fetching continuously.
 */
import { clamp } from "./coords";

export function idealLevel(scale: number, maxLevel: number): number {
  return clamp(maxLevel + Math.log2(scale), 0, maxLevel);
}

export const DEFAULT_HYSTERESIS = 0.15;

/**
 * Pick the pyramid level for `scale`. Without hysteresis this is
 * `ceil(idealLevel)`, which keeps level L while the ideal is in `(L-1, L]`.
 * With hysteresis we hold the current level across a wider band
 * `(L-1-h, L+h]`, only switching once the ideal leaves it.
 */
export function selectLevel(
  scale: number,
  maxLevel: number,
  currentLevel: number | null,
  hysteresis: number = DEFAULT_HYSTERESIS,
): number {
  const ideal = idealLevel(scale, maxLevel);
  if (
    currentLevel !== null &&
    currentLevel >= 0 &&
    currentLevel <= maxLevel &&
    ideal > currentLevel - 1 - hysteresis &&
    ideal <= currentLevel + hysteresis
  ) {
    return currentLevel;
  }
  return clamp(Math.ceil(ideal), 0, maxLevel);
}
