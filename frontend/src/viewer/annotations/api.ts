import type { Annotation, AnnotationKind, Geometry } from "./types";

export async function listAnnotations(slideId: string): Promise<Annotation[]> {
  const r = await fetch(`/api/slides/${slideId}/annotations/`);
  if (!r.ok) throw new Error(`GET annotations -> ${r.status}`);
  return r.json();
}

export interface AnnotationInput {
  kind: AnnotationKind;
  geometry: Geometry;
  label?: string;
  color?: string;
  notes?: string;
}

export async function createAnnotation(
  slideId: string,
  body: AnnotationInput,
): Promise<Annotation> {
  const r = await fetch(`/api/slides/${slideId}/annotations/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error(`POST annotation -> ${r.status}: ${await r.text()}`);
  return r.json();
}

export async function patchAnnotation(
  id: string,
  body: Partial<AnnotationInput>,
): Promise<Annotation> {
  const r = await fetch(`/api/annotations/${id}/`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error(`PATCH annotation -> ${r.status}`);
  return r.json();
}

export async function deleteAnnotation(id: string): Promise<void> {
  const r = await fetch(`/api/annotations/${id}/`, { method: "DELETE" });
  if (!r.ok && r.status !== 404) throw new Error(`DELETE annotation -> ${r.status}`);
}
