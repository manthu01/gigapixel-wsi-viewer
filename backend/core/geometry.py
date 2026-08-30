"""Validation for annotation geometry.

Geometry is GeoJSON-shaped and always in level-0 image pixels (SPEC.md 5.1).
This checks structure and finiteness per kind; it does not clamp to the slide
(a shape may legitimately sit a little past an edge).
"""
from __future__ import annotations

import math

_PAIR_KINDS = {"rectangle", "ellipse"}
_RING_KINDS = {"polygon", "polyline"}


class GeometryError(ValueError):
    pass


def _finite_pair(p) -> tuple[float, float]:
    if (
        not isinstance(p, (list, tuple))
        or len(p) != 2
        or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in p)
    ):
        raise GeometryError(f"expected a finite [x, y] pair, got {p!r}")
    return float(p[0]), float(p[1])


def validate_geometry(kind: str, geometry) -> dict:
    if not isinstance(geometry, dict):
        raise GeometryError("geometry must be an object")
    coords = geometry.get("coordinates")
    if coords is None:
        raise GeometryError("geometry.coordinates is required")

    if kind == "point":
        _finite_pair(coords)
        return {"type": "Point", "coordinates": list(_finite_pair(coords))}

    if kind in _PAIR_KINDS:
        if not isinstance(coords, list) or len(coords) != 2:
            raise GeometryError(f"{kind} needs exactly two corner points")
        (x0, y0), (x1, y1) = _finite_pair(coords[0]), _finite_pair(coords[1])
        # normalise so x0<=x1, y0<=y1
        return {
            "type": kind.capitalize(),
            "coordinates": [
                [min(x0, x1), min(y0, y1)],
                [max(x0, x1), max(y0, y1)],
            ],
        }

    if kind in _RING_KINDS:
        # Accept a bare list of points, or GeoJSON's Polygon nesting [[ ... ]].
        ring = coords
        if ring and isinstance(ring[0], list) and ring[0] and isinstance(ring[0][0], list):
            ring = ring[0]
        pts = [list(_finite_pair(p)) for p in ring]
        minimum = 3 if kind == "polygon" else 2
        if len(pts) < minimum:
            raise GeometryError(f"{kind} needs at least {minimum} points")
        gtype = "Polygon" if kind == "polygon" else "LineString"
        return {"type": gtype, "coordinates": [pts] if kind == "polygon" else pts}

    raise GeometryError(f"unknown kind {kind!r}")
