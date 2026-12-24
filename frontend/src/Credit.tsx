import type { Slide } from "./api";

/** "Image: <source>" for slides that carry a credit (e.g. the OpenSlide test
 *  slide in the public demo). Renders nothing when there is none. */
export function Credit({ slide }: { slide: Slide }) {
  if (!slide.attribution) return null;
  return (
    <span className="credit dim">
      Image:{" "}
      {slide.attributionUrl ? (
        <a href={slide.attributionUrl} target="_blank" rel="noreferrer">
          {slide.attribution}
        </a>
      ) : (
        slide.attribution
      )}
    </span>
  );
}
