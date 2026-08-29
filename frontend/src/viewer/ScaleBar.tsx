/**
 * Physical scale bar (SPEC.md 6.9). Takes microns-per-pixel and the current
 * screen-px-per-image-px scale and draws a bar of a round physical length. If
 * `mpp` is unknown it degrades to a zoom ratio rather than lying about distance.
 */
const NICE = [1, 2, 5];

function roundPhysicalLength(maxMicrons: number): number {
  const exp = Math.floor(Math.log10(maxMicrons));
  for (let e = exp; e >= exp - 1; e--) {
    for (let i = NICE.length - 1; i >= 0; i--) {
      const v = NICE[i] * 10 ** e;
      if (v <= maxMicrons) return v;
    }
  }
  return 10 ** exp;
}

function formatMicrons(um: number): string {
  if (um >= 1000) return `${um / 1000} mm`;
  if (um >= 1) return `${um} µm`;
  return `${um * 1000} nm`;
}

export function ScaleBar({
  mpp,
  scale,
}: {
  mpp: number | null;
  scale: number; // screen px per image px
}) {
  if (!mpp || mpp <= 0) {
    const ratio = scale >= 1 ? `${scale.toFixed(1)}×` : `1 : ${(1 / scale).toFixed(0)} px`;
    return (
      <div className="scalebar">
        <div className="scalebar-line" style={{ width: 80 }} />
        <span className="mono">{ratio}</span>
      </div>
    );
  }

  const micronsPerScreenPx = mpp / scale;
  const target = roundPhysicalLength(micronsPerScreenPx * 120);
  const widthPx = target / micronsPerScreenPx;

  return (
    <div className="scalebar">
      <div className="scalebar-line" style={{ width: `${widthPx}px` }} />
      <span className="mono">{formatMicrons(target)}</span>
    </div>
  );
}
