// Phase 6 tile-endpoint load test (SPEC.md 5.3 / 8).
//
// Simulates several people viewing slides at once: each virtual user fetches a
// "viewport worth" of tiles (~40, via HTTP multiplexing) then pauses briefly,
// as a real pan/zoom does. Concurrency ramps so the latency percentiles are
// reported against a realistic load curve rather than a single fixed number.
//
// Run (from the repo root, stack up):
//   docker compose run --rm -e SLIDE_ID=<id> -e IMPL=naive   k6 run /scripts/tiles.js
//   docker compose run --rm -e SLIDE_ID=<id> -e IMPL=cached  k6 run /scripts/tiles.js
//   docker compose run --rm -e SLIDE_ID=<id> -e IMPL=xaccel  k6 run /scripts/tiles.js
//
// Env:
//   SLIDE_ID  (required)  slide to hammer — must be `ready`
//   IMPL      naive|cached|xaccel   (default cached) -> ?impl=
//   BASE_URL  default http://nginx  (set by compose; use https://nginx for HTTP/2)
//   VUS_MAX   peak concurrent viewers (default 80)
//   TILES_PER_VIEWPORT  default 40

import http from "k6/http";
import { check, sleep } from "k6";
import { Trend, Counter } from "k6/metrics";

const BASE_URL = __ENV.BASE_URL || "http://nginx";
const SLIDE_ID = __ENV.SLIDE_ID;
const IMPL = __ENV.IMPL || "cached";
const VUS_MAX = parseInt(__ENV.VUS_MAX || "80", 10);
const TILES_PER_VIEWPORT = parseInt(__ENV.TILES_PER_VIEWPORT || "40", 10);
// "load" — ramping viewers firing viewport-sized bursts (throughput + tail).
// "warm" — a single client fetching tiles one at a time (the SPEC.md 1
//          "p95 < 50 ms warm" number: raw per-tile serving cost, no queueing).
const MODE = __ENV.MODE || "load";

if (!SLIDE_ID) throw new Error("set SLIDE_ID");

const tileLatency = new Trend("tile_latency", true); // 200s only
const ok = new Counter("tile_ok");
const notFound = new Counter("tile_404");
const errors = new Counter("tile_errors");
const h2 = new Counter("proto_h2");

export const options = {
  insecureSkipTLSVerify: true,
  discardResponseBodies: false,
  summaryTrendStats: ["avg", "min", "med", "p(50)", "p(90)", "p(95)", "p(99)", "max"],
  scenarios:
    MODE === "warm"
      ? {
          warm: {
            executor: "constant-vus",
            vus: 1,
            duration: "40s",
          },
        }
      : {
          ramp: {
            executor: "ramping-vus",
            startVUs: 1,
            stages: [
              { duration: "20s", target: Math.max(1, Math.round(VUS_MAX * 0.15)) },
              { duration: "20s", target: Math.max(1, Math.round(VUS_MAX * 0.5)) },
              { duration: "40s", target: VUS_MAX },
              { duration: "20s", target: VUS_MAX },
              { duration: "10s", target: 0 },
            ],
            gracefulStop: "5s",
          },
        },
  thresholds: {
    // SPEC.md 1: p95 < 50 ms warm. Enforced only in warm mode; under the load
    // ramp the tail is expected to climb and is reported, not gated.
    tile_latency: MODE === "warm" ? ["p(95)<50"] : [],
    tile_404: ["count<1"],
  },
};

// --- build a realistic pool of tile coordinates from the pyramid geometry ---
export function setup() {
  const r = http.get(`${BASE_URL}/api/slides/${SLIDE_ID}/`);
  check(r, { "slide metadata 200": (x) => x.status === 200 });
  const s = r.json();
  if (s.status !== "ready") throw new Error(`slide ${SLIDE_ID} is ${s.status}`);

  const { width, height, maxLevel, tileSize } = s;
  const T = tileSize;

  const gridAt = (level) => {
    const scale = 2 ** (maxLevel - level);
    const wL = Math.ceil(width / scale);
    const hL = Math.ceil(height / scale);
    return [Math.ceil(wL / T), Math.ceil(hL / T)];
  };

  // Viewports: a spread of zoom levels (overview .. full res), each a
  // contiguous rectangle of tiles around a random centre.
  const viewports = [];
  const levels = [];
  for (let l = Math.max(0, maxLevel - 7); l <= maxLevel; l++) levels.push(l);

  for (let i = 0; i < 400; i++) {
    const level = levels[Math.floor(Math.random() * levels.length)];
    const [cols, rows] = gridAt(level);
    const spanC = Math.min(cols, Math.ceil(Math.sqrt(TILES_PER_VIEWPORT)) + 1);
    const spanR = Math.min(rows, Math.ceil(TILES_PER_VIEWPORT / spanC) + 1);
    const c0 = Math.floor(Math.random() * Math.max(1, cols - spanC));
    const r0 = Math.floor(Math.random() * Math.max(1, rows - spanR));
    const tiles = [];
    for (let c = c0; c < Math.min(cols, c0 + spanC); c++)
      for (let rr = r0; rr < Math.min(rows, r0 + spanR); rr++)
        tiles.push([level, c, rr]);
    viewports.push(tiles);
  }
  return { viewports };
}

function record(res) {
  if (res.proto === "HTTP/2.0") h2.add(1);
  if (res.status === 200) {
    tileLatency.add(res.timings.duration);
    ok.add(1);
  } else if (res.status === 404) {
    notFound.add(1);
  } else {
    errors.add(1);
  }
  check(res, { "tile ok": (x) => x.status === 200 });
}

export default function (data) {
  const vp = data.viewports[Math.floor(Math.random() * data.viewports.length)];
  const q = IMPL ? `?impl=${IMPL}` : "";
  const url = ([level, col, row]) =>
    `${BASE_URL}/api/slides/${SLIDE_ID}/tiles/${level}/${col}_${row}.jpg${q}`;

  if (MODE === "warm") {
    // One tile at a time — raw serving cost with no queueing.
    for (const t of vp) record(http.get(url(t)));
    return;
  }

  for (const res of http.batch(vp.map((t) => ["GET", url(t)]))) record(res);
  sleep(0.5 + Math.random() * 0.7); // think time between viewport changes
}

// One machine-readable line for the benchmark table, plus k6's normal summary.
export function handleSummary(data) {
  const t = data.metrics.tile_latency ? data.metrics.tile_latency.values : {};
  const reqs = data.metrics.http_reqs ? data.metrics.http_reqs.values : {};
  const row = {
    impl: IMPL,
    mode: MODE,
    proto: data.metrics.proto_h2 && data.metrics.proto_h2.values.count > 0
      ? "HTTP/2"
      : "HTTP/1.1",
    base_url: BASE_URL,
    vus_max: VUS_MAX,
    tiles_per_viewport: TILES_PER_VIEWPORT,
    tile_200: data.metrics.tile_ok ? data.metrics.tile_ok.values.count : 0,
    tile_404: data.metrics.tile_404 ? data.metrics.tile_404.values.count : 0,
    tile_errors: data.metrics.tile_errors
      ? data.metrics.tile_errors.values.count
      : 0,
    rps: reqs.rate ? Number(reqs.rate.toFixed(1)) : 0,
    p50_ms: t["p(50)"] ? Number(t["p(50)"].toFixed(2)) : null,
    p90_ms: t["p(90)"] ? Number(t["p(90)"].toFixed(2)) : null,
    p95_ms: t["p(95)"] ? Number(t["p(95)"].toFixed(2)) : null,
    p99_ms: t["p(99)"] ? Number(t["p(99)"].toFixed(2)) : null,
    max_ms: t.max ? Number(t.max.toFixed(2)) : null,
  };
  return { stdout: "\n===BENCH=== " + JSON.stringify(row) + " ===BENCH===\n" };
}
