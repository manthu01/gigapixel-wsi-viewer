"""What the public demo ships with (DEPLOY_DEMO_SPEC.md Phase 3).

Used by ``python manage.py setup_demo``. Each slide is either generated
(``make_fixture``, no licensing questions) or downloaded and checksum-verified.
Seeded annotations have no ``owner_sid``: every visitor sees them, nobody can
change them, and ``purge_demo_annotations`` never deletes them.

Annotation coordinates are written as **fractions of the slide's width and
height** and converted to level-0 pixels once the slide is ingested, so the
shapes still land in the same place if a fixture's size is changed.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# kind, label, colour, notes, points as (fx, fy) fractions of width/height.
# rectangle/ellipse: two corners. point: one point. polygon/polyline: a list.
Shape = tuple[str, str, str, str, list[tuple[float, float]]]


@dataclass(frozen=True)
class DemoSlide:
    key: str
    name: str
    filename: str  # under <UPLOAD_ROOT>/demo/
    # Exactly one of these two:
    fixture: dict | None = None  # make_fixture options
    url: str | None = None
    sha256: str | None = None
    attribution: str = ""
    attribution_url: str = ""
    annotations: list[Shape] = field(default_factory=list)


CYAN, AMBER, PINK, GREEN = "#22D3EE", "#F59E0B", "#F472B6", "#4ADE80"

# Listed in display order: the slide list is newest first, so setup_demo
# creates the rows in reverse.
DEMO_SLIDES: list[DemoSlide] = [
    DemoSlide(
        key="cmu-1",
        name="CMU-1 — Aperio H&E (real slide)",
        filename="CMU-1.svs",
        url="https://openslide.cs.cmu.edu/download/openslide-testdata/Aperio/CMU-1.svs",
        sha256="00a3d54482cd707abf254fe69dccc8d06b8ff757a1663f1290c23418c480eb30",
        attribution="OpenSlide test data (Carnegie Mellon University), CC0",
        attribution_url="https://openslide.cs.cmu.edu/download/openslide-testdata/Aperio/",
        annotations=[
            # Placed by eye on a thumbnail of the slide; check there if you move them.
            ("polygon", "Tissue section (example)", CYAN,
             "Outline drawn on the full-resolution image. Zoom in: it stays on the same cells.",
             [(0.206, 0.447), (0.231, 0.426), (0.263, 0.416), (0.294, 0.423), (0.331, 0.451),
              (0.316, 0.494), (0.294, 0.534), (0.266, 0.575), (0.236, 0.606), (0.217, 0.662),
              (0.188, 0.721), (0.173, 0.762), (0.165, 0.809), (0.134, 0.837), (0.106, 0.848),
              (0.078, 0.828), (0.058, 0.777), (0.053, 0.716), (0.058, 0.657), (0.074, 0.599),
              (0.100, 0.554), (0.128, 0.517), (0.163, 0.479)]),
            ("rectangle", "Region of interest (example)", AMBER,
             "Area is computed from the slide's microns-per-pixel.",
             [(0.659, 0.205), (0.725, 0.271)]),
            ("ellipse", "Folded tissue (example)", PINK,
             "The dark band is where the section folded over itself.",
             [(0.765, 0.127), (0.910, 0.196)]),
            ("point", "Point of interest", GREEN, "", [(0.140, 0.551)]),
        ],
    ),
    DemoSlide(
        key="synthetic-he",
        name="Synthetic H&E — 768 MP (generated)",
        filename="synthetic-he.tif",
        fixture={"width": 32000, "height": 24000, "stain": "he"},
        annotations=[
            ("polygon", "Example region", CYAN, "Seeded example; draw your own with the toolbar.",
             [(0.30, 0.30), (0.45, 0.22), (0.60, 0.32), (0.58, 0.55),
              (0.42, 0.62), (0.28, 0.50)]),
            ("rectangle", "Example rectangle", AMBER, "", [(0.65, 0.60), (0.80, 0.78)]),
            ("polyline", "Example path", PINK, "",
             [(0.10, 0.80), (0.20, 0.72), (0.32, 0.78), (0.44, 0.70)]),
        ],
    ),
    DemoSlide(
        key="synthetic-1p5gp",
        name="Synthetic 1.5 GP — 46000 × 32914 (generated)",
        filename="synthetic-1p5gp.tif",
        fixture={"width": 46000, "height": 32914, "stain": "plain"},
        annotations=[
            ("rectangle", "Example rectangle", CYAN,
             "1.5 gigapixels, ~31k tiles. Only the ones in view are ever fetched.",
             [(0.40, 0.40), (0.60, 0.60)]),
            ("point", "Centre", AMBER, "", [(0.50, 0.50)]),
        ],
    ),
]


def shape_geometry(kind: str, points: list[tuple[float, float]], width: int, height: int):
    """Fractions -> level-0 pixel geometry in the shape the API stores."""
    px = [[round(fx * width, 1), round(fy * height, 1)] for fx, fy in points]
    if kind == "point":
        return {"type": "Point", "coordinates": px[0]}
    if kind in ("rectangle", "ellipse"):
        return {"type": kind.capitalize(), "coordinates": px}
    if kind == "polygon":
        return {"type": "Polygon", "coordinates": [px]}
    return {"type": "LineString", "coordinates": px}
