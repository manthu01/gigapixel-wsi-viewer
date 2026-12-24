import { useCallback, useEffect, useRef, useState, type DragEvent } from "react";
import {
  deleteSlide,
  listSlides,
  retrySlide,
  uploadSlide,
  watchSlideStatus,
  type Slide,
} from "./api";
import type { AppConfig } from "./config";
import { Credit } from "./Credit";

export function SlideList({
  onOpen,
  config,
}: {
  onOpen: (s: Slide) => void;
  config: AppConfig;
}) {
  // Public demo: no upload zone, no drag-and-drop, no delete/retry buttons.
  // The server refuses all three anyway (403); this just doesn't offer them.
  const readOnly = config.demoMode;
  const [slides, setSlides] = useState<Slide[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [uploads, setUploads] = useState<Record<string, number>>({}); // name -> frac
  const [dragOver, setDragOver] = useState(false);

  const upsert = useCallback((s: Slide) => {
    setSlides((cur) => {
      const list = cur ?? [];
      const i = list.findIndex((x) => x.id === s.id);
      if (i === -1) return [s, ...list];
      const next = list.slice();
      next[i] = s;
      return next;
    });
  }, []);

  useEffect(() => {
    listSlides().then(setSlides).catch((e) => setError(String(e)));
  }, []);

  // Watch every slide that is not yet ready/failed.
  useEffect(() => {
    if (!slides) return;
    const cleanups = slides
      .filter((s) => s.status === "pending" || s.status === "processing")
      .map((s) => watchSlideStatus(s.id, upsert));
    return () => cleanups.forEach((fn) => fn());
  }, [slides?.map((s) => `${s.id}:${s.status}`).join(","), upsert]);

  const handleFiles = useCallback(
    async (files: FileList | File[]) => {
      for (const file of Array.from(files)) {
        const key = `${file.name}-${file.size}`;
        setUploads((u) => ({ ...u, [key]: 0 }));
        try {
          const slide = await uploadSlide(file, {
            onProgress: (frac) => setUploads((u) => ({ ...u, [key]: frac })),
          });
          upsert(slide);
        } catch (e) {
          setError(String(e));
        } finally {
          setUploads((u) => {
            const { [key]: _drop, ...rest } = u;
            return rest;
          });
        }
      }
    },
    [upsert],
  );

  const fileInput = useRef<HTMLInputElement>(null);

  const dropHandlers = readOnly
    ? {}
    : {
        onDragOver: (e: DragEvent) => {
          e.preventDefault();
          setDragOver(true);
        },
        onDragLeave: () => setDragOver(false),
        onDrop: (e: DragEvent) => {
          e.preventDefault();
          setDragOver(false);
          if (e.dataTransfer.files.length) handleFiles(e.dataTransfer.files);
        },
      };

  return (
    <div className={`slide-list${dragOver ? " drag-over" : ""}`} {...dropHandlers}>
      {readOnly ? (
        <p className="uploads-disabled mono">{config.uploadsDisabledMessage}</p>
      ) : (
        <div className="uploader">
          <button onClick={() => fileInput.current?.click()}>Upload slide</button>
          <span className="sub">or drop a .svs / .tif / .ndpi file anywhere here</span>
          <input
            ref={fileInput}
            type="file"
            hidden
            multiple
            accept=".svs,.tif,.tiff,.ndpi,.mrxs,.scn,.vms"
            onChange={(e) => e.target.files && handleFiles(e.target.files)}
          />
        </div>
      )}

      {Object.entries(uploads).map(([key, frac]) => (
        <div key={key} className="upload-row">
          <span className="mono">uploading {key.split("-")[0]}</span>
          <Bar frac={frac} />
        </div>
      ))}

      {error && <pre className="err">{error}</pre>}
      {!slides && <p className="sub">loading slides…</p>}

      {slides && slides.length === 0 && Object.keys(uploads).length === 0 && (
        <div className="empty">
          <h2>No slides yet</h2>
          <p className="sub">
            {readOnly
              ? "The demo slides haven't been ingested yet."
              : "Upload one above, or from the backend container."}
          </p>
        </div>
      )}

      {slides && slides.length > 0 && (
        <ul className="slide-grid">
          {slides.map((s) => (
            <SlideCard
              key={s.id}
              slide={s}
              readOnly={readOnly}
              onOpen={onOpen}
              onChange={upsert}
              onRemove={(id) =>
                setSlides((cur) => (cur ?? []).filter((x) => x.id !== id))
              }
            />
          ))}
        </ul>
      )}
    </div>
  );
}

function SlideCard({
  slide: s,
  readOnly,
  onOpen,
  onChange,
  onRemove,
}: {
  slide: Slide;
  readOnly: boolean;
  onOpen: (s: Slide) => void;
  onChange: (s: Slide) => void;
  onRemove: (id: string) => void;
}) {
  const busy = s.status === "pending" || s.status === "processing";

  return (
    <li className={`slide-card ${s.status}`}>
      <div
        className="slide-thumb"
        onClick={() => s.status === "ready" && onOpen(s)}
        role={s.status === "ready" ? "button" : undefined}
      >
        {s.status === "ready" ? (
          <img src={`${s.thumbnailUrl}?max=512`} alt={s.name} loading="lazy" />
        ) : (
          <div className="thumb-placeholder">
            {busy && (
              <>
                <span className="mono">
                  {s.status === "pending" ? "queued" : "processing"}
                </span>
                <Bar frac={s.status === "pending" ? 0.02 : s.progress} pulse />
                <span className="mono dim">{Math.round(s.progress * 100)}%</span>
              </>
            )}
            {s.status === "failed" && <span className="bad">failed</span>}
          </div>
        )}
      </div>

      <div className="slide-meta">
        <strong>{s.name}</strong>
        <span className="mono dim">
          {s.width && s.height
            ? `${s.width}×${s.height} · ${s.tile_count ?? "?"} tiles`
            : "—"}
        </span>
        <Credit slide={s} />
        {s.status === "failed" && (
          <>
            <span className="bad mono">{s.error}</span>
            {!readOnly && (
            <div className="card-actions">
              <button onClick={() => retrySlide(s.id).then(onChange)}>Retry</button>
              <button
                className="danger"
                onClick={() => deleteSlide(s.id).then(() => onRemove(s.id))}
              >
                Delete
              </button>
            </div>
            )}
          </>
        )}
        {s.status === "ready" && !readOnly && (
          <div className="card-actions">
            <button
              className="danger"
              onClick={() => deleteSlide(s.id).then(() => onRemove(s.id))}
            >
              Delete
            </button>
          </div>
        )}
      </div>
    </li>
  );
}

function Bar({ frac, pulse }: { frac: number; pulse?: boolean }) {
  return (
    <div className={`bar${pulse ? " pulse" : ""}`}>
      <div className="bar-fill" style={{ width: `${Math.max(frac, 0.02) * 100}%` }} />
    </div>
  );
}
