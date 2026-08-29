import { useEffect, useState } from "react";
import { listSlides, type Slide } from "./api";

export function SlideList({ onOpen }: { onOpen: (s: Slide) => void }) {
  const [slides, setSlides] = useState<Slide[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listSlides().then(setSlides).catch((e) => setError(String(e)));
  }, []);

  if (error) return <pre className="err">{error}</pre>;
  if (!slides) return <p className="sub">loading slides…</p>;

  if (slides.length === 0) {
    return (
      <div className="empty">
        <h2>No slides yet</h2>
        <p className="sub">Ingest one from the backend container:</p>
        <pre>
          {[
            "docker compose exec web \\",
            "  python manage.py make_fixture --out /data/slides/fixture.tif",
            "docker compose exec web \\",
            "  python manage.py ingest /data/slides/fixture.tif",
          ].join("\n")}
        </pre>
      </div>
    );
  }

  return (
    <ul className="slide-grid">
      {slides.map((s) => (
        <li
          key={s.id}
          className={`slide-card ${s.status}`}
          onClick={() => s.status === "ready" && onOpen(s)}
        >
          {s.status === "ready" ? (
            <img src={`${s.thumbnailUrl}?max=512`} alt={s.name} loading="lazy" />
          ) : (
            <div className="thumb-placeholder">{s.status}</div>
          )}
          <div className="slide-meta">
            <strong>{s.name}</strong>
            <span className="mono">
              {s.width}&times;{s.height} · {s.tile_count ?? "?"} tiles
            </span>
            {s.status === "failed" && <span className="bad mono">{s.error}</span>}
          </div>
        </li>
      ))}
    </ul>
  );
}
