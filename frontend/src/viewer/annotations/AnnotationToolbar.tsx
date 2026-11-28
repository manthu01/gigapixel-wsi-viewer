import { geometryToPoints, areaMicrons2, areaPx2 } from "./geometry";
import type { Annotation, Tool } from "./types";

const TOOLS: { id: Tool; label: string; hint: string }[] = [
  { id: "pan", label: "✋", hint: "Pan (H)" },
  { id: "select", label: "▣", hint: "Select / edit (V)" },
  { id: "polygon", label: "⬠", hint: "Polygon — click vertices, double-click to close" },
  { id: "rectangle", label: "▭", hint: "Rectangle — drag" },
  { id: "ellipse", label: "◯", hint: "Ellipse — drag" },
  { id: "polyline", label: "⟋", hint: "Polyline — click, double-click to end" },
  { id: "point", label: "•", hint: "Point — click" },
];

const PALETTE = ["#22d3ee", "#f97316", "#a3e635", "#f43f5e", "#c084fc", "#facc15"];

export function AnnotationToolbar({
  tool,
  setTool,
  selected,
  count,
  mppX,
  mppY,
  onUpdate,
  onDelete,
}: {
  tool: Tool;
  setTool: (t: Tool) => void;
  selected: Annotation | null;
  count: number;
  mppX: number | null;
  mppY: number | null;
  onUpdate: (patch: { label?: string; color?: string; notes?: string }) => void;
  onDelete: () => void;
}) {
  return (
    <div className="annot-toolbar">
      <div className="annot-tools">
        {TOOLS.map((t) => (
          <button
            key={t.id}
            className={tool === t.id ? "active" : ""}
            title={t.hint}
            onClick={() => setTool(t.id)}
          >
            {t.label}
          </button>
        ))}
        <span className="mono dim">{count} shapes</span>
      </div>

      {selected && !selected.editable && (
        <div className="annot-editor">
          <span className="mono">{selected.label || selected.kind}</span>
          <span className="mono dim">{areaText(selected, mppX, mppY)}</span>
          <span className="mono dim">example · read-only</span>
        </div>
      )}

      {selected && selected.editable && (
        <div className="annot-editor">
          <input
            className="annot-label"
            placeholder="label…"
            value={selected.label}
            onChange={(e) => onUpdate({ label: e.target.value })}
          />
          <div className="annot-swatches">
            {PALETTE.map((c) => (
              <button
                key={c}
                className={`swatch${selected.color.toLowerCase() === c ? " on" : ""}`}
                style={{ background: c }}
                onClick={() => onUpdate({ color: c })}
              />
            ))}
          </div>
          <span className="mono dim">{areaText(selected, mppX, mppY)}</span>
          <button className="danger" onClick={onDelete} title="Delete (Del)">
            delete
          </button>
        </div>
      )}
    </div>
  );
}

function areaText(
  a: Annotation,
  mppX: number | null,
  mppY: number | null,
): string {
  const pts = geometryToPoints(a.kind, a.geometry);
  const um2 = areaMicrons2(a.kind, pts, mppX, mppY);
  if (um2 != null) {
    return um2 >= 1e6 ? `${(um2 / 1e6).toFixed(2)} mm²` : `${um2.toFixed(um2 < 100 ? 1 : 0)} µm²`;
  }
  const px2 = areaPx2(a.kind, pts);
  return px2 != null ? `${Math.round(px2).toLocaleString()} px²` : a.kind;
}
