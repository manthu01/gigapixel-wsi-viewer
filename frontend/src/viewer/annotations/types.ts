export type AnnotationKind =
  | "polygon"
  | "rectangle"
  | "ellipse"
  | "point"
  | "polyline";

export interface Geometry {
  type: string;
  /** Always level-0 image pixels. Shape depends on `type` (see backend model). */
  coordinates: number[] | number[][] | number[][][];
}

export interface Annotation {
  id: string;
  slide: string;
  kind: AnnotationKind;
  geometry: Geometry;
  label: string;
  color: string;
  notes: string;
  bbox: [number, number, number, number];
  /** false = this visitor may not change it (seeded shapes in the public demo). */
  editable: boolean;
  created_at: string;
  updated_at: string;
}

/** A shape being drawn or edited before it is persisted. */
export interface Draft {
  kind: AnnotationKind;
  points: Array<[number, number]>; // image coords
  color: string;
  /** true once the pointer is down for drag-kinds / after the first vertex */
  active: boolean;
  /** live cursor position (image coords) for the rubber-band segment */
  cursor?: [number, number];
}

export const DRAW_TOOLS: AnnotationKind[] = [
  "polygon",
  "rectangle",
  "ellipse",
  "polyline",
  "point",
];

export type Tool = "pan" | "select" | AnnotationKind;
