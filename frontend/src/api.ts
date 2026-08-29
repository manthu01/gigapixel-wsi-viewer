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
