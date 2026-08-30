import { useEffect, useState } from "react";
import { SlideList } from "./SlideList";
import { SlideViewer } from "./viewer/SlideViewer";
import { getSlide, type Slide } from "./api";

function slideIdFromHash(): string | null {
  return new URLSearchParams(window.location.hash.replace(/^#/, "")).get("slide");
}

export function App() {
  const [open, setOpen] = useState<Slide | null>(null);

  // Restore the open slide on a hard refresh (SPEC.md success criterion 5). The
  // viewport (x/y/z) is restored by SlideViewer from the same hash.
  useEffect(() => {
    const id = slideIdFromHash();
    if (id && !open) {
      getSlide(id)
        .then(setOpen)
        .catch(() => {
          history.replaceState(null, "", window.location.pathname);
        });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const openSlide = (s: Slide) => {
    history.replaceState(null, "", `#slide=${s.id}`);
    setOpen(s);
  };

  const closeSlide = () => {
    history.replaceState(null, "", window.location.pathname);
    setOpen(null);
  };

  if (open) {
    return <SlideViewer slide={open} onBack={closeSlide} />;
  }

  return (
    <main className="shell">
      <h1>WSI Viewer</h1>
      <p className="sub">
        Upload a whole-slide image and watch it ingest, then click it to open
        the deep-zoom viewer.
      </p>
      <SlideList onOpen={openSlide} />
    </main>
  );
}
