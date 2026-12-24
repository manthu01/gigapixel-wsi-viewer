export type SlideStatus = "pending" | "processing" | "ready" | "failed";

export interface Slide {
  id: string;
  name: string;
  status: SlideStatus;
  progress: number;
  error: string;
  width: number | null;
  height: number | null;
  maxLevel: number | null;
  tileSize: number;
  overlap: number;
  format: string;
  mppX: number | null;
  mppY: number | null;
  objective: number | null;
  backend: string;
  tile_count: number | null;
  ingest_seconds: number | null;
  peak_rss_mb: number | null;
  created_at: string;
  tileUrlTemplate: string;
  dziUrl: string;
  thumbnailUrl: string;
  /** Credit for the source image; "" when none is needed. */
  attribution: string;
  attributionUrl: string;
}

interface Page<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export async function listSlides(): Promise<Slide[]> {
  const r = await fetch("/api/slides/");
  if (!r.ok) throw new Error(`GET /api/slides/ -> ${r.status}`);
  const page: Page<Slide> = await r.json();
  return page.results;
}

export async function getSlide(id: string): Promise<Slide> {
  const r = await fetch(`/api/slides/${id}/`);
  if (!r.ok) throw new Error(`GET /api/slides/${id}/ -> ${r.status}`);
  return r.json();
}

export async function uploadSlide(
  file: File,
  opts: { name?: string; onProgress?: (frac: number) => void } = {},
): Promise<Slide> {
  const body = new FormData();
  body.append("file", file);
  if (opts.name) body.append("name", opts.name);

  // XHR, not fetch — fetch has no upload-progress event.
  return new Promise<Slide>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/slides/");
    xhr.upload.addEventListener("progress", (e) => {
      if (e.lengthComputable) opts.onProgress?.(e.loaded / e.total);
    });
    xhr.addEventListener("load", () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(JSON.parse(xhr.responseText));
      } else {
        reject(new Error(`upload -> ${xhr.status}: ${xhr.responseText.slice(0, 300)}`));
      }
    });
    xhr.addEventListener("error", () => reject(new Error("upload network error")));
    xhr.send(body);
  });
}

export async function deleteSlide(id: string): Promise<void> {
  const r = await fetch(`/api/slides/${id}/`, { method: "DELETE" });
  if (!r.ok && r.status !== 404) throw new Error(`DELETE /api/slides/${id}/ -> ${r.status}`);
}

export async function retrySlide(id: string): Promise<Slide> {
  const r = await fetch(`/api/slides/${id}/retry/`, { method: "POST" });
  if (!r.ok) throw new Error(`retry -> ${r.status}`);
  return r.json();
}

/**
 * Subscribe to a slide's ingestion status. The socket sends the full serialized
 * slide on connect and on every progress/terminal update. Returns a cleanup fn.
 */
export function watchSlideStatus(
  id: string,
  onUpdate: (slide: Slide) => void,
): () => void {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  let socket: WebSocket | null = null;
  let closed = false;
  let retry: ReturnType<typeof setTimeout> | undefined;

  const connect = () => {
    if (closed) return;
    socket = new WebSocket(`${proto}://${location.host}/ws/slides/${id}/status/`);
    socket.onmessage = (e) => {
      const data = JSON.parse(e.data);
      if (data && data.id) onUpdate(data as Slide);
    };
    socket.onclose = () => {
      if (!closed) retry = setTimeout(connect, 2000);
    };
  };
  connect();

  return () => {
    closed = true;
    clearTimeout(retry);
    socket?.close();
  };
}
