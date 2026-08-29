import { useEffect, useRef, useState } from "react";
import OpenSeadragon from "openseadragon";
import type { Slide } from "./api";

/**
 * Phase 2 reference viewer. OpenSeadragon is pointed straight at our `slide.dzi`
 * so that the pyramid and the naive tile server are proven correct against a
 * known-good implementation before the custom canvas viewer (Phase 3) is built.
 * When the custom viewer misbehaves, the bug is then known to be in the viewer.
 */
export function OsdViewer({ slide, onBack }: { slide: Slide; onBack: () => void }) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(1);
  const [tilesLoaded, setTilesLoaded] = useState(0);

  useEffect(() => {
    if (!hostRef.current) return;

    const viewer = OpenSeadragon({
      element: hostRef.current,
      tileSources: slide.dziUrl,
      prefixUrl: "", // no nav-button images bundled; controls are disabled below
      showNavigationControl: false,
      showNavigator: false,
      animationTime: 0.4,
      blendTime: 0.1,
      immediateRender: false,
      maxZoomPixelRatio: 4,
      visibilityRatio: 1,
      constrainDuringPan: true,
      gestureSettingsMouse: { clickToZoom: false },
    });

    const onZoom = () => setZoom(viewer.viewport.getZoom(true));
    viewer.addHandler("zoom", onZoom);
    viewer.addHandler("animation", onZoom);
    viewer.addHandler("tile-loaded", () => setTilesLoaded((n) => n + 1));

    // The host starts at zero height (React mounts it before layout settles);
    // once OSD's autoResize picks up the real size, nudge it to lay the image
    // out and paint, otherwise the first frame stays blank until the user
    // interacts.
    viewer.addHandler("open", () => {
      requestAnimationFrame(() => {
        viewer.viewport.goHome(true);
        viewer.forceRedraw();
        onZoom();
      });
    });

    return () => viewer.destroy();
  }, [slide.dziUrl]);

  const mag =
    slide.objective && slide.maxLevel
      ? (zoom * slide.objective).toFixed(1)
      : null;

  return (
    <div className="viewer">
      <div ref={hostRef} className="osd-host" />
      <div className="hud">
        <button onClick={onBack}>&larr; slides</button>
        <span className="hud-name">{slide.name}</span>
        <span className="mono">
          {slide.width}&times;{slide.height}px &nbsp; L0&ndash;{slide.maxLevel}
        </span>
        <span className="mono">zoom {zoom.toFixed(3)}{mag ? ` · ~${mag}x` : ""}</span>
        <span className="mono">tiles loaded {tilesLoaded}</span>
        <span className="hud-tag">OpenSeadragon (reference)</span>
      </div>
    </div>
  );
}
