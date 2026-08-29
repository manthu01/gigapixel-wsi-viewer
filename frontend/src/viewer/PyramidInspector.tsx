/**
 * The signature element (SPEC.md 7): a live stack of bars, one per pyramid
 * level, showing which level is active, how many tiles are cached at each, and
 * how many are in flight. Makes the invisible machinery visible.
 */
export interface InspectorData {
  maxLevel: number;
  activeLevel: number;
  perLevelCached: number[];
  perLevelInFlight: number[];
  perLevelTotal: number[];
  cacheSize: number;
  cacheMax: number;
  inFlight: number;
  queued: number;
  loaded: number;
  failed: number;
  fps: number;
}

export function PyramidInspector({ data }: { data: InspectorData }) {
  const rows = [];
  for (let level = data.maxLevel; level >= 0; level--) {
    const total = data.perLevelTotal[level] || 0;
    const cached = data.perLevelCached[level] || 0;
    const inflight = data.perLevelInFlight[level] || 0;
    const frac = total > 0 ? Math.min(cached / total, 1) : 0;
    rows.push(
      <div
        key={level}
        className={`pi-row${level === data.activeLevel ? " pi-active" : ""}`}
      >
        <span className="pi-level mono">{level}</span>
        <div className="pi-track">
          <div className="pi-fill" style={{ width: `${frac * 100}%` }} />
          {inflight > 0 && (
            <div
              className="pi-inflight"
              style={{ width: `${Math.min((inflight / Math.max(total, 1)) * 100, 100)}%` }}
            />
          )}
        </div>
        <span className="pi-count mono">
          {cached}
          {total ? `/${total}` : ""}
        </span>
      </div>,
    );
  }

  return (
    <div className="pyramid-inspector">
      <div className="pi-head mono">
        <span>PYRAMID</span>
        <span>{data.fps.toFixed(0)} fps</span>
      </div>
      <div className="pi-rows">{rows}</div>
      <div className="pi-foot mono">
        <span>cache {data.cacheSize}/{data.cacheMax}</span>
        <span>
          ⇅ {data.inFlight} · q{data.queued}
        </span>
        <span>
          ✓{data.loaded}
          {data.failed ? ` ✗${data.failed}` : ""}
        </span>
      </div>
    </div>
  );
}
