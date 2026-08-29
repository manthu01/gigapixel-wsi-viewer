import { useState } from "react";
import { SlideList } from "./SlideList";
import { OsdViewer } from "./OsdViewer";
import type { Slide } from "./api";

export function App() {
  const [open, setOpen] = useState<Slide | null>(null);

  if (open) {
    return <OsdViewer slide={open} onBack={() => setOpen(null)} />;
  }

  return (
    <main className="shell">
      <h1>WSI Viewer</h1>
      <p className="sub">
        Phase 2 — tile server. Click a slide to open it in OpenSeadragon (the
        reference viewer, used to prove the pyramid and server before the custom
        canvas viewer in Phase 3).
      </p>
      <SlideList onOpen={setOpen} />
    </main>
  );
}
