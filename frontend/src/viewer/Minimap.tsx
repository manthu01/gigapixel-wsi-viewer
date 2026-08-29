/**
 * Minimap (SPEC.md 6.9): the slide thumbnail with the current viewport drawn on
 * it. Click to jump the viewport centre there.
 */
import {
  type CanvasSize,
  type SlideGeometry,
  type Viewport,
  clamp,
  viewportImageRect,
} from "./coords";

const MAX_W = 200;

export function Minimap({
  thumbnailUrl,
  geo,
  viewport,
  canvasSize,
  onJump,
}: {
  thumbnailUrl: string;
  geo: SlideGeometry;
  viewport: Viewport;
  canvasSize: CanvasSize;
  onJump: (imgX: number, imgY: number) => void;
}) {
  const w = MAX_W;
  const h = MAX_W * (geo.height / geo.width);
  const k = w / geo.width; // thumbnail px per image px

  const [rx0, ry0, rx1, ry1] = viewportImageRect(viewport, canvasSize);
  const box = {
    left: clamp(rx0 * k, 0, w),
    top: clamp(ry0 * k, 0, h),
    width: clamp((rx1 - rx0) * k, 2, w),
    height: clamp((ry1 - ry0) * k, 2, h),
  };

  const handleClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const fx = (e.clientX - r.left) / r.width;
    const fy = (e.clientY - r.top) / r.height;
    onJump(fx * geo.width, fy * geo.height);
  };

  return (
    <div className="minimap" style={{ width: w, height: h }} onClick={handleClick}>
      <img src={`${thumbnailUrl}?max=256`} alt="" draggable={false} />
      <div
        className="minimap-view"
        style={{
          left: `${box.left}px`,
          top: `${box.top}px`,
          width: `${box.width}px`,
          height: `${box.height}px`,
        }}
      />
    </div>
  );
}
