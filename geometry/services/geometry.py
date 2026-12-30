# Copyright 2026 David Wies
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Pure geometric calculations for GeoSketch.

This module is the single home for every numeric geometry operation in the
app, spanning both 2-D and 3-D/solid work.

**2-D:** direction (azimuth), Euclidean distance, polygon signed area and
convexity, the 2-D convex hull, the direction unit vector, three intersection
functions (line–line, line–polygon, polygon–polygon) with a dispatcher over
them, the matching of crossings before and after an edit, the ray-polygon
distance, the point/polygon and polygon/polygon distances, the tangent
direction, the vector endpoint, and the scalar measurements (polygon and circle
area and perimeter, the two extruded volumes, and the angle between
directions).

**3-D / solids:** the 3-D convex hull (:func:`convex_hull_3d`, with the
coplanar/precision flat-Solid fallback), ball and cylinder measures, cylinder
cross-section classification (:data:`CylinderCrossSection`), solid B-rep faces,
solid volume + centroid (Mirtich 1996 polyhedral mass properties), and solid
lateral/total surface area.

It depends only on the model dataclasses (:mod:`geometry.models`) and the math
utilities (:mod:`geometry.utils`); it imports neither ``tkinter`` nor
``matplotlib``.

Conventions
-----------
* Coordinates are UTM metres expressed as ``(easting, northing)`` — easting
  first. All coordinate arrays returned by this module follow that order.
* Scalar results are returned as :class:`numpy.float64` so they drop straight
  into further NumPy expressions without an implicit cast. 2-D coordinate
  results (e.g. intersection points) are returned as ``numpy.ndarray`` of
  shape ``(2,)``; 3-D coordinate results (e.g. :func:`vector_endpoint`) use
  shape ``(3,)``.
* Functions that consume polygons or direction-bearing objects take a
  ``points`` mapping (``id -> Point``) and resolve coordinates on demand. No
  function caches geometry — shapely objects are built at the call boundary
  and discarded, per the design doc, so stale wrappers cannot accumulate.
* This module computes raw coordinates for intersections rather than minting
  new :class:`~geometry.models.point.Point` objects: ID allocation and object
  creation belong to the command layer. The two hull functions are the
  exceptions: :func:`convex_hull` returns a
  :class:`~geometry.models.polygon.Polygon` under a caller-supplied ID, and
  :func:`convex_hull_3d` mints its own Solid and Polygon IDs from an injected
  factory. Both reuse the *existing* vertex Point IDs (no points are created).

Notes
-----
NumPy 2.x deprecated ``np.cross`` on 2-D vectors, so the 2-D cross product is
computed explicitly via :func:`_cross2d` (``ux*vy - uy*vx``). The result is
mathematically identical to the deprecated call but emits no warning.

Failure contracts are **not uniform**. The intersection and distance
functions degrade gracefully — they return ``None`` (no unique line-line
intersection), ``[]`` (no boundary crossings), or ``numpy.float64(inf)`` (a
ray that misses) rather than raising; :func:`intersection_crossings` adds only a
``TypeError`` for objects it cannot intersect. :func:`convex_hull` is the deliberate
exception: it *propagates* :class:`scipy.spatial.QhullError` on degenerate
input (collinear or too-few vertices), because a hull over a degenerate
polygon is undefined. :func:`convex_hull_3d` never leaks that error: it returns
a flagged flat Solid or raises ``ValueError``. The ball, cylinder and solid
measures raise ``ValueError`` on corrupt input, with two non-raising signals:
:func:`ball_cross_section_radius` returns ``None`` when the plane misses, and
:func:`solid_volume_centroid` returns a ``nan`` centroid for a zero-volume Solid.
Among the 2-D scalar measurements, the circle measures, the two extruded volumes
and :func:`angle_between_directions` likewise raise ``ValueError`` on a bad
radius, height or direction. The polygon measures do not check vertex
coordinates: like :func:`signed_area`, they return a non-finite result for a
non-finite vertex.

Referenced IDs are **fail-loud**: a missing ID raises rather than being guessed
or skipped. The 2-D functions let the ``KeyError`` from ``points[pid]``
propagate; :func:`convex_hull_3d` and the ``solid_*`` functions raise a
``ValueError`` naming the missing ID. Upstream referential integrity (cascading
delete, validation) is assumed to guarantee that every referenced ID is present,
so either error signals a bug in that invariant, not a recoverable condition.
"""

from __future__ import annotations

import enum
import itertools
import logging
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import shapely
from scipy.optimize import linear_sum_assignment
from scipy.spatial import ConvexHull, QhullError  # pylint: disable=no-name-in-module
from scipy.spatial.distance import cdist

from geometry.models.common import DirectionMode, ElevatedObject, GeoObject
from geometry.models.cylinder import Cylinder
from geometry.models.line import Line
from geometry.models.point import Point
from geometry.models.polygon import Polygon
from geometry.models.ray import Ray
from geometry.models.solid import Solid
from geometry.utils.angles import azimuth_to_angle, normalize_to_2pi
from geometry.utils.constants import EPS_ANGLE, EPS_AREA, EPS_DISTANCE, EPS_PARAM, EPS_VOLUME
from geometry.utils.id_factory import IDFactory

__all__ = [
    "CircleSection",
    "CylinderCrossSection",
    "EllipseSection",
    "HullFallback",
    "RectangleSection",
    "angle_between_directions",
    "azimuth",
    "ball_cross_section_radius",
    "ball_surface_area",
    "ball_tangent_direction",
    "ball_volume",
    "circle_area",
    "circle_circumference",
    "circle_cylinder_volume",
    "convex_hull",
    "convex_hull_3d",
    "cylinder_axis_vector",
    "cylinder_cross_section",
    "cylinder_lateral_surface_area",
    "cylinder_total_surface_area",
    "cylinder_volume",
    "distance",
    "elevation",
    "horizontal_unit_vector",
    "intersection_crossings",
    "is_convex",
    "line_intersection",
    "line_polygon_intersections",
    "match_crossings",
    "point_polygon_distance",
    "polygon_area",
    "polygon_perimeter",
    "polygon_polygon_distance",
    "polygon_polygon_intersections",
    "polygon_prism_volume",
    "ray_polygon_distance",
    "signed_area",
    "solid_faces",
    "solid_lateral_surface_area",
    "solid_total_surface_area",
    "solid_volume_centroid",
    "tangent_direction",
    "three_point_azimuth_elevation",
    "vector_endpoint",
]

_logger = logging.getLogger(__name__)

_HALF_PI = math.pi / 2.0

# Weight of the squared distances in :func:`match_crossings`. When crossings slide
# along a line, several assignments have the same total distance, and only the sum
# of squares prefers the one that keeps their order. The weight is small enough to
# decide only between totals that differ by about a millionth of the longest
# distance or less. For very close crossings it is too small to outvote rounding,
# and they can swap: for example a pair 2 cm apart that slides 500 m while another
# crossing is 10 km away.
_TIE_BREAK_WEIGHT = 1e-6


# ---------------------------------------------------------------------------
# internal helpers
# ---------------------------------------------------------------------------


def _xy(point: Point) -> np.ndarray:
    """Return ``point`` as a ``float64`` ``(easting, northing)`` array."""
    return np.array([point.easting, point.northing], dtype=np.float64)


def _xyz(point: Point) -> np.ndarray:
    """Return ``point`` as a ``float64`` ``(easting, northing, altitude)`` array.

    The 3-D sibling of :func:`_xy`, used by the 3-D operations
    (:func:`elevation`) so the easting-first, altitude-last ordering lives in
    one place.
    """
    return np.array([point.easting, point.northing, point.altitude], dtype=np.float64)


def _delta(a: Point, b: Point) -> tuple[float, float]:
    """Return ``(Δeasting, Δnorthing)`` from ``a`` to ``b``.

    Centralises the ``b - a`` component subtraction used directly by
    :func:`azimuth` and :func:`distance` (and indirectly by
    :func:`tangent_direction` via :func:`azimuth`) so the easting-first
    convention lives in exactly one place.
    """
    return (b.easting - a.easting, b.northing - a.northing)


def _cross2d(u: np.ndarray, v: np.ndarray) -> np.float64:
    """2-D scalar cross product ``ux*vy - uy*vx``.

    Used instead of ``np.cross`` because NumPy 2.x deprecated the 2-D form of
    ``np.cross``; the explicit determinant is identical and warning-free.
    """
    return u[0] * v[1] - u[1] * v[0]


def _unit(v: np.ndarray) -> np.ndarray | None:
    """Return ``v`` scaled to unit length, or ``None`` if it is ~zero-length.

    A vector shorter than :data:`EPS_DISTANCE` has no well-defined direction
    (e.g. a duplicated vertex producing a zero-length edge), so callers treat
    ``None`` as "no direction".
    """
    norm = float(np.hypot(v[0], v[1]))
    if norm < EPS_DISTANCE:
        return None
    return v / norm


def _are_parallel(u: np.ndarray, v: np.ndarray) -> bool:
    """Whether directions ``u`` and ``v`` are parallel within :data:`EPS_ANGLE`.

    The test is performed on the **unit** directions, so ``|cross(û, v̂)| =
    |sin θ|`` and :data:`EPS_ANGLE` is a genuine angular tolerance rather than
    one that silently scales with the input vectors' magnitudes. A vector with
    no defined direction (``_unit`` returns ``None``) is treated as parallel to
    everything, which collapses degenerate inputs to the "no unique
    intersection" branch its callers already handle.
    """
    u_hat = _unit(u)
    v_hat = _unit(v)
    if u_hat is None or v_hat is None:
        return True
    return bool(abs(_cross2d(u_hat, v_hat)) < EPS_ANGLE)


def _polygon_coords(polygon: Polygon, points: Mapping[str, Point]) -> np.ndarray:
    """Resolve a polygon's vertices to an ``(N, 2)`` ``float64`` array."""
    return np.array(
        [[points[pid].easting, points[pid].northing] for pid in polygon.point_ids], dtype=np.float64
    )


def _shapely_polygon(polygon: Polygon, points: Mapping[str, Point]) -> shapely.Polygon:
    """Build a shapely polygon from the project's in-memory coordinates."""
    return shapely.Polygon(_polygon_coords(polygon, points))


def _line_endpoints(line: Line, points: Mapping[str, Point]) -> tuple[np.ndarray, np.ndarray]:
    """Return the two defining endpoints of ``line`` as coordinate arrays."""
    return _xy(points[line.point_a_id]), _xy(points[line.point_b_id])


# ---------------------------------------------------------------------------
# direction / distance
# ---------------------------------------------------------------------------


def azimuth(pt_a: Point, pt_b: Point) -> np.float64:
    """Azimuth from ``pt_a`` to ``pt_b`` in radians, normalised to ``[0, 2π)``.

    Azimuth is measured clockwise from North, so the easting delta is the
    first argument to ``arctan2`` and the northing delta the second
    (``atan2(Δe, Δn)``) — the swap relative to the standard math angle is
    intentional and matches the spec.

    Parameters
    ----------
    pt_a, pt_b : Point
        Start and end points.

    Returns
    -------
    numpy.float64
        Azimuth in radians in ``[0, 2π)``.
    """
    d_e, d_n = _delta(pt_a, pt_b)
    return normalize_to_2pi(np.arctan2(d_e, d_n))


def distance(pt_a: Point, pt_b: Point) -> np.float64:
    """3-D Euclidean distance between two points (float64).

    Computes ``√[(Δe)²+(Δn)²+(Δz)²]`` per the domain rule that distance
    between two Points is always 3-D. This matches the Vector ``length``
    formula and the spec's point-import text format.

    Parameters
    ----------
    pt_a, pt_b : Point
        Start and end points, each with an ``altitude`` field.

    Returns
    -------
    numpy.float64
        3-D Euclidean distance in metres.
    """
    d_e, d_n = _delta(pt_a, pt_b)
    d_z = pt_b.altitude - pt_a.altitude
    return np.sqrt(d_e**2 + d_n**2 + d_z**2)


def elevation(pt_a: Point, pt_b: Point) -> np.float64:
    """Elevation angle from ``pt_a`` to ``pt_b`` in radians.

    The elevation is the angle of the arm ``pt_a → pt_b`` above the horizontal
    plane, ``atan2(Δz, √(Δe²+Δn²))``. It is the vertical counterpart of
    :func:`azimuth`: azimuth answers *which horizontal bearing*, elevation
    answers *how steeply up or down*.

    Parameters
    ----------
    pt_a, pt_b : Point
        Start and end points, each with an ``altitude`` field.

    Returns
    -------
    numpy.float64
        Elevation in radians in ``[-π/2, π/2]``. Positive when ``pt_b`` is
        higher than ``pt_a``, negative when lower, ``±π/2`` for a purely
        vertical arm, and ``0.0`` when the two points are coincident (the
        ``atan2(0, 0)`` degenerate case is well-defined as ``0.0``).
    """
    d_e, d_n, d_z = _xyz(pt_b) - _xyz(pt_a)
    return np.arctan2(d_z, np.hypot(d_e, d_n))


# ---------------------------------------------------------------------------
# polygon scalars
# ---------------------------------------------------------------------------


def signed_area(polygon: Polygon, points: Mapping[str, Point]) -> np.float64:
    """Signed shoelace area of ``polygon`` (positive when CCW).

    Computed as ``0.5 * (e · roll(n, -1) - n · roll(e, -1))``. The sign
    encodes winding order — positive for counter-clockwise vertices — and is
    what the polygon-creation path uses to decide whether to reverse the
    boundary. The magnitude is the polygon's area, which the degeneracy test in
    :func:`geometry.services.validation.validate_polygon_non_degenerate` uses.

    Returns
    -------
    numpy.float64
        Signed area in square metres.
    """
    coords = _polygon_coords(polygon, points)
    # Area does not depend on the origin. Raw UTM products reach ~1e13, where
    # float64 resolves only ~2e-3 m², so measure from the first vertex instead.
    coords = coords - coords[0]
    e = coords[:, 0]
    n = coords[:, 1]
    return np.float64(0.5) * (np.dot(e, np.roll(n, -1)) - np.dot(n, np.roll(e, -1)))


def is_convex(polygon: Polygon, points: Mapping[str, Point]) -> bool:
    """Return ``True`` if ``polygon`` is convex.

    Walks the consecutive edge pairs and takes the 2-D cross product of each
    pair of **unit** edge directions (so the comparison is ``sin θ`` and
    :data:`EPS_ANGLE` is a true angular tolerance regardless of edge length).
    A polygon is convex iff every turn has the same orientation (all cross
    products non-negative or all non-positive); near-collinear triplets
    (``|sin θ| < EPS_ANGLE``) are ignored so that redundant boundary vertices
    do not flip the result.

    Zero-length edges from duplicated vertices have no direction and are
    **compacted out before turns are paired**, not merely skipped index-wise.
    Pairing by raw index would mask the turn that straddles a duplicated vertex
    (the real turn spans the zero-length edge) and could misclassify a concave
    polygon as convex; pairing consecutive *surviving* edges measures it.

    Returns
    -------
    bool
        ``True`` if convex, ``False`` if concave.
    """
    coords = _polygon_coords(polygon, points)
    if len(coords) < 3:
        return False
    edges = np.roll(coords, -1, axis=0) - coords  # shape (N, 2)
    norms = np.hypot(edges[:, 0], edges[:, 1])  # shape (N,)
    valid = norms >= EPS_DISTANCE
    # Keep only real (non-degenerate) edge directions, in cyclic order, then
    # pair *consecutive surviving* edges so a reflex turn hidden behind a
    # duplicated vertex is still measured.
    unit_e = edges[valid, 0] / norms[valid]
    unit_n = edges[valid, 1] / norms[valid]
    if unit_e.shape[0] < 3:
        return False  # fewer than three real edges → degenerate, not convex
    # cross[i] = 2D cross product of surviving unit_edge[i] with unit_edge[i+1]
    crosses = unit_e * np.roll(unit_n, -1) - unit_n * np.roll(unit_e, -1)
    has_pos = bool(np.any(crosses > EPS_ANGLE))
    has_neg = bool(np.any(crosses < -EPS_ANGLE))
    return not (has_pos and has_neg)


def convex_hull(polygon: Polygon, points: Mapping[str, Point], new_id: str) -> Polygon:
    """Return the convex hull of ``polygon`` as a new CCW polygon.

    Uses :class:`scipy.spatial.ConvexHull`, whose ``vertices`` attribute gives
    the indices of the hull points in counter-clockwise order. Those indices
    map back onto the original vertex Point IDs, so the hull reuses the
    existing points (no new geometry is minted) and its winding is CCW to
    match the storage convention. The result is named
    ``"<original_name>_convex_hull"`` and copies the source polygon's display
    attributes.

    Parameters
    ----------
    polygon : Polygon
        The source polygon.
    points : Mapping[str, Point]
        Point lookup covering every ID in ``polygon.point_ids``.
    new_id : str
        ID to assign to the returned hull polygon (allocated by the caller).

    Returns
    -------
    Polygon
        A new convex polygon over the subset of original vertices that lie on
        the hull, with ``is_convex=True``.

    Raises
    ------
    ValueError
        If any vertex coordinate is non-finite (``nan``/``±inf``). Mirrors the
        up-front screen in :func:`convex_hull_3d`: without it a poisoned vertex
        would surface as an opaque QHull message rather than an actionable
        error pinned to the input.
    scipy.spatial.QhullError
        If the input is degenerate for hull construction (fewer than three
        vertices, or all vertices collinear). Unlike the intersection/distance
        functions — which degrade to ``None``/``inf``/``[]`` — this propagates
        the error, because a hull over a degenerate polygon is undefined.
        Callers that create a polygon must reject a degenerate one first
        (:func:`geometry.services.validation.validate_polygon_non_degenerate`).
        For a validated polygon, expect this only after one of its vertices
        moved, directly or as an intersection point that followed its parents;
        polygons that :func:`convex_hull_3d` produced are not validated.
    """
    coords = _polygon_coords(polygon, points)
    if not np.all(np.isfinite(coords)):
        raise ValueError("convex_hull: input coordinates contain nan or ±inf")
    hull = ConvexHull(coords)
    hull_point_ids = tuple(polygon.point_ids[int(i)] for i in hull.vertices)
    return Polygon(
        id=new_id,
        name=f"{polygon.name}_convex_hull",
        alpha=polygon.alpha,
        visibility=polygon.visibility,
        point_ids=hull_point_ids,
        is_convex=True,
        line_color=polygon.line_color,
        fill_color=polygon.fill_color,
    )


# ---------------------------------------------------------------------------
# direction vectors
# ---------------------------------------------------------------------------


def horizontal_unit_vector(obj: ElevatedObject) -> np.ndarray:
    """Horizontal unit ``(easting, northing)`` vector for a direction-bearing object.

    Computes a **2-D horizontal projection** of the bearing stored in
    ``obj.direction``, deliberately ignoring ``obj.elevation``. This is the
    correct input for 2-D geometry operations such as ray-polygon distance,
    where the plane geometry is independent of the ray's vertical tilt.

    ``obj.direction`` is stored in radians but means either an azimuth
    (CW from North) or a math angle (CCW from East) depending on
    ``obj.direction_mode``. This normalises both to a math angle and returns
    ``(cos θ, sin θ)`` in ``(easting, northing)`` order, which is consistent
    with the azimuth-based vector-endpoint formula
    (``(sin az, cos az) == (cos angle, sin angle)``).

    Returns
    -------
    numpy.ndarray
        Horizontal unit direction vector, shape ``(2,)``.

    Raises
    ------
    ValueError
        If ``obj.direction`` is not finite (``nan``/``inf``). Without this
        guard ``np.cos``/``np.sin`` would propagate ``nan`` into a
        ``[nan, nan]`` vector that silently poisons downstream callers (e.g.
        :func:`ray_polygon_distance` would return ``+∞``, indistinguishable
        from a legitimate miss). Failing loud here pins the corruption — most
        plausibly a malformed JSON deserialisation — to the right callsite.
    """
    if not math.isfinite(obj.direction):
        raise ValueError(
            f"horizontal_unit_vector: obj.direction is {obj.direction!r}; "
            "expected a finite radian value"
        )
    if obj.direction_mode is DirectionMode.AZIMUTH:
        angle = azimuth_to_angle(obj.direction)
    else:
        angle = np.float64(obj.direction)
    return np.array([np.cos(angle), np.sin(angle)], dtype=np.float64)


# ---------------------------------------------------------------------------
# intersections
# ---------------------------------------------------------------------------


def line_intersection(line_a: Line, line_b: Line, points: Mapping[str, Point]) -> np.ndarray | None:
    """Intersection point of two infinite lines, or ``None`` if parallel.

    Each line is treated as the infinite line through its two defining points.
    The intersection is found by the parametric solve
    ``A1 + t·d1 == A2 + s·d2`` via Cramer's rule on the 2×2 system. Parallelism is
    tested by :func:`_are_parallel`, which normalises both directions to
    **unit** vectors before taking the cross product, so the comparison is
    ``|sin θ|`` against :data:`EPS_ANGLE` — a genuine angular tolerance that
    does not scale with the input magnitudes, consistent with
    :func:`_are_parallel` and :func:`is_convex`. Parallel lines have no unique
    solution and return ``None``.

    Returns
    -------
    numpy.ndarray or None
        The ``(easting, northing)`` intersection, or ``None`` for parallel
        (including collinear) lines.
    """
    a1, b1 = _line_endpoints(line_a, points)
    a2, b2 = _line_endpoints(line_b, points)
    d1 = b1 - a1
    d2 = b2 - a2
    if _are_parallel(d1, d2):
        return None
    # Solve [d1, -d2] · [t, s]^T = (a2 - a1) via Cramer's rule.
    rhs = a2 - a1
    det = d2[0] * d1[1] - d1[0] * d2[1]
    t = (d2[0] * rhs[1] - rhs[0] * d2[1]) / det
    return a1 + t * d1


def _dedup(pts: Sequence[np.ndarray]) -> list[np.ndarray]:
    """Drop points that coincide within :data:`EPS_DISTANCE`."""
    unique: list[np.ndarray] = []
    for p in pts:
        if not any(np.hypot(p[0] - q[0], p[1] - q[1]) < EPS_DISTANCE for q in unique):
            unique.append(p)
    return unique


def line_polygon_intersections(
    line: Line, polygon: Polygon, points: Mapping[str, Point]
) -> list[np.ndarray]:
    """Points where an infinite line crosses a polygon boundary, ordered along the line.

    Each vertex is classified by its signed distance from the line, and one
    closer than :data:`EPS_DISTANCE` counts as on it. The crossings are the
    vertices on the line, plus one interpolated point on each edge whose ends lie
    on opposite sides. Rounding therefore cannot hide a corner the line touches,
    and an edge that lies on the line gives its two ends. Results are
    de-duplicated and ordered by their projection parameter along the line's
    direction, so the returned list reads in travel order from the line's first
    defining point toward the second. Note the ordering rule differs from
    :func:`polygon_polygon_intersections`, which orders lexicographically by
    ``(easting, northing)`` rather than along a travel direction.

    Returns
    -------
    list[numpy.ndarray]
        Ordered ``(easting, northing)`` crossings; empty if the line misses.
    """
    a, b = _line_endpoints(line, points)
    unit = _unit(b - a)
    if unit is None:
        return []
    coords = _polygon_coords(polygon, points)
    offsets = np.asarray(_cross2d(unit, (coords - a).T))
    offsets[np.abs(offsets) < EPS_DISTANCE] = 0.0
    hits: list[np.ndarray] = []
    for start, end, offset, end_offset in zip(
        coords, np.roll(coords, -1, axis=0), offsets, np.roll(offsets, -1), strict=True
    ):
        if offset == 0.0:
            hits.append(start)
        elif offset * end_offset < 0.0:
            hits.append(start + (end - start) * (offset / (offset - end_offset)))
    unique = _dedup(hits)
    unique.sort(key=lambda p: float(np.dot(p - a, unit)))
    return unique


def _polygon_edges(polygon: Polygon, points: Mapping[str, Point]) -> np.ndarray:
    """Edges of a polygon as an ``(edges, 2, 2)`` array; edge ``i`` starts at vertex ``i``."""
    starts = _polygon_coords(polygon, points)
    return np.stack([starts, np.roll(starts, -1, axis=0)], axis=1)


def _nearby_edges(edges_a: np.ndarray, edges_b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Indices of the pairs of edges that may come within :data:`EPS_DISTANCE`.

    The filter compares bounding boxes, so it can return edges that are further
    apart, but it never misses a close pair. Without it, every edge would have to be
    tested against every other one, which is too slow for imported polygons. The
    pairs are sorted.
    """

    def boxes(edges: np.ndarray, margin: float) -> np.ndarray:
        low, high = edges.min(axis=1) - margin, edges.max(axis=1) + margin
        return np.asarray(shapely.box(low[:, 0], low[:, 1], high[:, 0], high[:, 1]))

    # The margin is twice the tolerance, so that rounding cannot drop a pair.
    pairs = shapely.STRtree(boxes(edges_b, 0.0)).query(boxes(edges_a, 2.0 * EPS_DISTANCE))
    in_a, in_b = pairs[:, np.lexsort((pairs[1], pairs[0]))]
    return in_a, in_b


def _ends_on(edges: np.ndarray, others: np.ndarray) -> np.ndarray:
    """Whether each end of each edge is closer than :data:`EPS_DISTANCE` to its other edge.

    Row ``i`` of ``edges`` is compared with row ``i`` of ``others``. The result is a
    ``(pairs, 2)`` table: start, end.
    """
    segments = np.asarray(shapely.linestrings(others))
    return np.asarray(shapely.distance(shapely.points(edges), segments[:, np.newaxis])) < (
        EPS_DISTANCE
    )


def _end_sides(edges: np.ndarray, others: np.ndarray) -> np.ndarray:
    """Which side of its other edge each end of each edge is on, as in :func:`_ends_on`.

    The entries are cross products: positive to the left of the other edge, and
    proportional to the distance from it.
    """
    along = others[:, 1:] - others[:, :1]
    offsets = edges - others[:, :1]
    return along[..., 0] * offsets[..., 1] - along[..., 1] * offsets[..., 0]


def _proper_crossings(edges_a: np.ndarray, edges_b: np.ndarray, touching: np.ndarray) -> np.ndarray:
    """Crossing of the two edges in each row whose ends lie on opposite sides of each other.

    Rows marked in ``touching`` are left out, because the end that lies on the other
    edge already stands for their crossing.
    """
    a_sides, b_sides = _end_sides(edges_a, edges_b), _end_sides(edges_b, edges_a)
    crossing = (a_sides.prod(axis=1) < 0.0) & (b_sides.prod(axis=1) < 0.0) & ~touching
    sides, starts, ends = a_sides[crossing], edges_a[crossing, 0], edges_a[crossing, 1]
    return starts + (ends - starts) * (sides[:, :1] / (sides[:, :1] - sides[:, 1:]))


def polygon_polygon_intersections(
    poly_a: Polygon, poly_b: Polygon, points: Mapping[str, Point]
) -> list[np.ndarray]:
    """Points where two polygon boundaries cross.

    A vertex of either polygon closer than :data:`EPS_DISTANCE` to an edge of the
    other counts as on it. The crossings are those vertices, plus one interpolated
    point for each pair of edges that cross with no end of one on the other.
    Rounding therefore cannot hide a corner that touches the other polygon, and a
    shared stretch of boundary gives its ends and any vertices in between. Results
    are de-duplicated and ordered lexicographically by ``(easting, northing)`` for
    deterministic output. Note the ordering rule differs from
    :func:`line_polygon_intersections`, which orders along the line's travel
    direction; a caller expecting entry/exit pairing from this result should not
    assume that ordering here.

    Returns
    -------
    list[numpy.ndarray]
        Ordered ``(easting, northing)`` crossings; empty if the boundaries
        do not cross.
    """
    edges_a, edges_b = _polygon_edges(poly_a, points), _polygon_edges(poly_b, points)
    in_a, in_b = _nearby_edges(edges_a, edges_b)
    near_a, near_b = edges_a[in_a], edges_b[in_b]
    a_on, b_on = _ends_on(near_a, near_b), _ends_on(near_b, near_a)
    unique = _dedup(
        [
            # Every vertex starts exactly one edge, so the starts cover them all.
            *edges_a[np.unique(in_a[a_on[:, 0]]), 0],
            *edges_b[np.unique(in_b[b_on[:, 0]]), 0],
            *_proper_crossings(near_a, near_b, np.asarray((a_on | b_on).any(axis=1))),
        ]
    )
    unique.sort(key=lambda p: (float(p[0]), float(p[1])))
    return unique


def intersection_crossings(
    parent_a: Line | Polygon, parent_b: Line | Polygon, points: Mapping[str, Point]
) -> list[np.ndarray]:
    """Every point where two objects, each a Line or a Polygon, intersect.

    Dispatches to :func:`line_intersection`, :func:`line_polygon_intersections`
    or :func:`polygon_polygon_intersections`, and keeps the order of the function
    it calls.

    Returns
    -------
    list[numpy.ndarray]
        The ``(easting, northing)`` crossings; empty if there are none,
        including for parallel lines.

    Raises
    ------
    TypeError
        If either object is neither a Line nor a Polygon.
    """
    match parent_a, parent_b:
        case Line(), Line():
            crossing = line_intersection(parent_a, parent_b, points)
            return [] if crossing is None else [crossing]
        case Line(), Polygon():
            return line_polygon_intersections(parent_a, parent_b, points)
        case Polygon(), Line():
            return line_polygon_intersections(parent_b, parent_a, points)
        case Polygon(), Polygon():
            return polygon_polygon_intersections(parent_a, parent_b, points)
        case _:
            raise TypeError(
                f"cannot intersect a {type(parent_a).__name__} with a "
                f"{type(parent_b).__name__}; each must be a Line or a Polygon"
            )


def match_crossings(old: Sequence[np.ndarray], new: Sequence[np.ndarray]) -> list[int | None]:
    """Match the crossings before an edit to those after it.

    The matching is one-to-one and has the smallest total distance. Totals that
    differ by no more than about a millionth of the longest distance count as a
    tie, which goes to the smallest total *squared* distance. That keeps crossings
    that slide along a line in their order, except very close ones after a long
    slide, where rounding can outweigh the tie-break. Positions alone cannot tell such a
    slide from an edit that removes the crossing at one end of a line and adds one
    at the other, so there too every crossing moves along by one.

    When there are fewer new crossings than old ones, some old crossings stay
    unmatched: those are gone. ``old`` must therefore hold *every* crossing before
    the edit, not only those that have a point, or a point whose crossing vanished
    would jump to an unrelated one.

    Parameters
    ----------
    old : Sequence[numpy.ndarray]
        All ``(easting, northing)`` crossings before the edit.
    new : Sequence[numpy.ndarray]
        All ``(easting, northing)`` crossings after the edit.

    Returns
    -------
    list[int or None]
        For each old crossing, the index of its new crossing, or ``None`` if it
        is gone.
    """
    matches: list[int | None] = [None] * len(old)
    if not old or not new:  # cdist rejects an empty sequence
        return matches
    distances = cdist(old, new)
    longest = distances.max()
    if longest > 0.0:  # the squares are scaled so that the weight is unit-free
        distances += _TIE_BREAK_WEIGHT * distances**2 / longest
    rows, columns = linear_sum_assignment(distances)
    for row, column in zip(rows, columns, strict=True):
        matches[int(row)] = int(column)
    return matches


def _ray_edge_t(origin: np.ndarray, unit: np.ndarray, a: np.ndarray, b: np.ndarray) -> float | None:
    """Forward distance ``t`` where ray ``origin + t·unit`` meets segment ``a``→``b``.

    Because ``unit`` is a unit vector, ``t`` is a metric distance in metres,
    so the forward-hit gate uses :data:`EPS_DISTANCE` (the metric tolerance).
    The edge-span parameter ``s`` is dimensionless (``s ∈ [0, 1]`` spans the
    edge), so its clip uses the dimensionless :data:`EPS_PARAM`.

    Returns ``None`` when the ray is parallel to the edge, the hit is behind
    the origin (``t < -EPS_DISTANCE``), or it falls outside the edge span. A
    hit in the snap zone ``t ∈ [-EPS_DISTANCE, 0)`` — an origin sitting a
    sub-tolerance step outside the boundary — is clamped to ``0.0`` so the
    returned value is never negative, preserving the caller's "distance or
    ``+∞``" (non-negative) contract.
    """
    edge = b - a
    if _are_parallel(unit, edge):
        return None  # ray parallel to this edge
    # Solve [unit, -edge] · [t, s]^T = (a - origin) via Cramer's rule.
    rhs = a - origin
    det = edge[0] * unit[1] - unit[0] * edge[1]
    t = (edge[0] * rhs[1] - rhs[0] * edge[1]) / det
    s = (unit[0] * rhs[1] - rhs[0] * unit[1]) / det
    if t >= -EPS_DISTANCE and -EPS_PARAM <= s <= 1.0 + EPS_PARAM:
        return max(0.0, float(t))
    return None


def ray_polygon_distance(ray: Ray, polygon: Polygon, points: Mapping[str, Point]) -> np.float64:
    """Distance from a ray's origin to the nearest polygon-boundary hit.

    The ray is ``origin + t · direction`` with ``t ≥ 0`` and a unit direction
    vector, so ``t`` is the distance in metres. Each polygon edge is solved
    parametrically against the ray; only forward hits (``t ≥ -EPS_DISTANCE``,
    a metric tolerance because ``t`` is a distance) that land within the edge
    (the dimensionless span ``s ∈ [-EPS_PARAM, 1 + EPS_PARAM]``) count. The
    smallest such ``t`` is the answer; a ray that never meets the polygon
    returns ``+∞``.

    Returns
    -------
    numpy.float64
        Distance to the nearest intersection, or ``numpy.float64(inf)``.
    """
    origin = _xy(points[ray.origin_id])
    unit = horizontal_unit_vector(ray)
    coords = _polygon_coords(polygon, points)
    n = len(coords)
    best = math.inf
    for i, vertex in enumerate(coords):
        t = _ray_edge_t(origin, unit, vertex, coords[(i + 1) % n])
        if t is not None:
            best = min(best, t)
    return np.float64(best)


# ---------------------------------------------------------------------------
# distances involving polygons
# ---------------------------------------------------------------------------


def point_polygon_distance(
    point: Point, polygon: Polygon, points: Mapping[str, Point]
) -> np.float64:
    """Distance from a point to a polygon: ``0`` if inside, else nearest edge.

    Returns
    -------
    numpy.float64
        ``0`` when the point is inside the polygon, otherwise the minimum
        distance to its boundary.

    Notes
    -----
    Assumes ``polygon`` is a valid (simple, closed) ring; results are
    undefined for self-intersecting boundaries. Simplicity is enforced
    upstream at polygon-creation time, so this function does not re-validate.
    """
    sp_poly = _shapely_polygon(polygon, points)
    sp_point = shapely.Point(point.easting, point.northing)
    # explicit: shapely.distance already returns 0 here; kept to document intent.
    if shapely.contains(sp_poly, sp_point):
        return np.float64(0.0)
    return np.float64(shapely.distance(sp_poly, sp_point))


def polygon_polygon_distance(
    poly_a: Polygon, poly_b: Polygon, points: Mapping[str, Point]
) -> np.float64:
    """Distance between two polygons: ``0`` if they touch/overlap, else min gap.

    Returns
    -------
    numpy.float64
        ``0`` when the polygons intersect or touch, otherwise the minimum
        edge-to-edge distance.

    Notes
    -----
    Assumes both polygons are valid (simple, closed) rings; results are
    undefined for self-intersecting boundaries. Simplicity is enforced
    upstream at polygon-creation time, so this function does not re-validate.
    """
    sp_a = _shapely_polygon(poly_a, points)
    sp_b = _shapely_polygon(poly_b, points)
    # explicit: shapely.distance already returns 0 here; kept to document intent.
    if shapely.intersects(sp_a, sp_b):
        return np.float64(0.0)
    return np.float64(shapely.distance(sp_a, sp_b))


# ---------------------------------------------------------------------------
# 2-D measurements
# ---------------------------------------------------------------------------


def _require_positive_height(height: float) -> None:
    """Reject a non-finite or non-positive extrusion height.

    Stricter than :func:`_require_non_negative`: the height of an extruded
    measurement is typed by the user for that one query, and the spec requires a
    positive value, so ``0`` is a mistake rather than a flat shape to report.
    """
    if not math.isfinite(height) or height <= 0.0:
        raise ValueError(f"Height must be finite and > 0; got {height!r}")


def polygon_area(polygon: Polygon, points: Mapping[str, Point]) -> np.float64:
    """Unsigned area of ``polygon`` from ``(easting, northing)``; altitude is ignored.

    Returns
    -------
    numpy.float64
        Area in square metres.

    Raises
    ------
    KeyError
        If a referenced point ID is missing from ``points``.
    """
    return np.abs(signed_area(polygon, points))


def polygon_perimeter(polygon: Polygon, points: Mapping[str, Point]) -> np.float64:
    """Total edge length of the closed ring of ``polygon``.

    Lengths are measured in ``(easting, northing)`` only; altitude is ignored.

    Returns
    -------
    numpy.float64
        Perimeter in metres.

    Raises
    ------
    KeyError
        If a referenced point ID is missing from ``points``.
    """
    coords = _polygon_coords(polygon, points)
    edges = np.roll(coords, -1, axis=0) - coords
    return np.sum(np.hypot(edges[:, 0], edges[:, 1]))


def circle_area(radius: float) -> np.float64:
    """Area of a circle of the given radius: ``π·r²``.

    Raises
    ------
    ValueError
        If ``radius`` is non-finite or negative.
    """
    _require_non_negative("Radius", radius)
    return np.float64(math.pi * radius**2)


def circle_circumference(radius: float) -> np.float64:
    """Circumference of a circle of the given radius: ``2·π·r``.

    Raises
    ------
    ValueError
        If ``radius`` is non-finite or negative.
    """
    _require_non_negative("Radius", radius)
    return np.float64(2.0 * math.pi * radius)


def polygon_prism_volume(
    polygon: Polygon, points: Mapping[str, Point], height: float
) -> np.float64:
    """Volume of the vertical prism extruded from ``polygon``: ``area · height``.

    ``height`` is supplied by the user and is independent of the vertex
    altitudes.

    Returns
    -------
    numpy.float64
        Volume in cubic metres.

    Raises
    ------
    ValueError
        If ``height`` is non-finite or not strictly positive.
    KeyError
        If a referenced point ID is missing from ``points``.
    """
    _require_positive_height(height)
    return polygon_area(polygon, points) * height


def circle_cylinder_volume(radius: float, height: float) -> np.float64:
    """Volume of the vertical cylinder extruded from a circle: ``π·r²·h``.

    Unlike :func:`cylinder_volume`, which measures a stored Cylinder's height
    and permits ``0`` as a well-defined zero measure, ``height`` here is typed
    by the user for this measurement and must be strictly positive.

    Returns
    -------
    numpy.float64
        Volume in cubic metres.

    Raises
    ------
    ValueError
        If ``radius`` is non-finite or negative, or ``height`` is non-finite or
        not strictly positive.
    """
    _require_positive_height(height)
    return cylinder_volume(radius, height)


def angle_between_directions(obj_a: ElevatedObject, obj_b: ElevatedObject) -> np.float64:
    """Unsigned angle between the horizontal lines two objects lie on.

    Each object is read as an infinite line, so opposite directions give ``0``.
    The two objects may use different direction modes; elevation is ignored.

    The spec states the result as ``arccos(|cos(d₁ − d₂)|)``, with both
    directions converted to the same convention. That form is
    ill-conditioned near parallel, where rounding in the cosine yields about
    ``1e-8`` rad instead of ``0``, so the mathematically equal
    ``atan2(|cross|, |dot|)`` of the two unit vectors is computed instead.

    Returns
    -------
    numpy.float64
        Angle in radians, in ``[0, π/2]``.

    Raises
    ------
    ValueError
        If either direction is not finite.
    """
    u = horizontal_unit_vector(obj_a)
    v = horizontal_unit_vector(obj_b)
    return np.arctan2(np.abs(_cross2d(u, v)), np.abs(np.dot(u, v)))


# ---------------------------------------------------------------------------
# tangent / vector
# ---------------------------------------------------------------------------


def tangent_direction(center: Point, point: Point) -> np.float64:
    """Azimuth of the tangent to a circle at ``point`` on its circumference.

    The tangent is perpendicular to the radius, so its azimuth is the radius
    azimuth plus ``π/2`` (mod ``2π``). The radius azimuth is obtained from
    :func:`azimuth` (``center`` → ``point``), which already normalises into
    ``[0, 2π)``; adding ``π/2`` and re-normalising is always valid since the
    result is brought back into ``[0, 2π)``. The opposite-facing direction
    (``+π``) is geometrically equivalent; this returns the canonical one per
    the spec.

    Returns
    -------
    numpy.float64
        Tangent azimuth in radians in ``[0, 2π)``.

    Raises
    ------
    ValueError
        If ``center`` and ``point`` are coincident within
        :data:`EPS_DISTANCE` in the **horizontal (2D) plane** (a zero-radius
        circle). The coincidence test uses only ``(easting, northing)`` because
        ``azimuth`` — and therefore the tangent direction — is a 2-D quantity;
        two points that differ only in altitude have no horizontal separation and
        thus no well-defined azimuth. Reporting ``π/2`` would be a silent
        fiction, so this raises instead.
    """
    d_e, d_n = _delta(center, point)
    if math.hypot(d_e, d_n) < EPS_DISTANCE:
        raise ValueError(
            "tangent_direction: center and circumference point are coincident; "
            "a zero-radius circle has no tangent"
        )
    return normalize_to_2pi(azimuth(center, point) + _HALF_PI)


def vector_endpoint(origin: Point, length: float, az: float, el: float = 0.0) -> np.ndarray:
    """3-D endpoint of a vector from ``origin`` of the given ``length``, azimuth, and elevation.

    Uses the azimuth + elevation convention from the spec::

        E = origin_e + length·sin(az)·cos(el)
        N = origin_n + length·cos(az)·cos(el)
        Z = origin_z + length·sin(el)

    The ``sin``/``cos`` swap between easting and northing is intentional
    (azimuth is CW from North) and must not be "corrected". The elevation term
    shortens the horizontal reach by ``cos(el)`` and adds a vertical component
    via ``sin(el)``.

    Parameters
    ----------
    origin : Point
        Vector origin (provides easting, northing, altitude).
    length : float
        Vector magnitude in metres.
    az : float
        Azimuth in radians.
    el : float, optional
        Elevation angle above the horizontal plane in radians; default 0.0
        (horizontal).  The caller is responsible for keeping this in
        ``[-π/2, π/2]``; values outside that range are not rejected here.

    Returns
    -------
    numpy.ndarray
        The ``(easting, northing, altitude)`` endpoint, shape ``(3,)``.

    Notes
    -----
    ``az`` is **azimuth-only**. Unlike :func:`horizontal_unit_vector` — which is
    mode-aware and resolves ``direction_mode`` — this function does *not* look
    at ``direction_mode`` and always interprets ``az`` as an azimuth. For a
    :class:`~geometry.models.common.ElevatedObject` whose ``direction_mode`` is
    :attr:`DirectionMode.ANGLE`, callers must convert ``direction`` to an
    azimuth first (e.g. via :func:`~geometry.utils.angles.angle_to_azimuth`) or
    use :func:`horizontal_unit_vector` instead; passing a raw ANGLE-mode
    ``direction`` here yields a wrong endpoint.

    ``az``, ``el``, and ``length`` are assumed **finite**. This function
    intentionally carries no ``math.isfinite`` guard — unlike
    :func:`horizontal_unit_vector`, which validates because it resolves a stored
    ``direction`` that may have been corrupted on deserialisation.
    ``vector_endpoint`` takes plain scalar arguments, so the validation
    responsibility sits with the caller. A non-finite argument propagates
    silently into a ``nan``/``inf`` endpoint array; callers passing values from
    an untrusted source must check them before calling.
    """
    sin_az = math.sin(az)
    cos_az = math.cos(az)
    sin_el = math.sin(el)
    cos_el = math.cos(el)
    h = length * cos_el
    return np.array(
        [
            origin.easting + h * sin_az,
            origin.northing + h * cos_az,
            origin.altitude + length * sin_el,
        ],
        dtype=np.float64,
    )


# ---------------------------------------------------------------------------
# angle measurements
# ---------------------------------------------------------------------------


def three_point_azimuth_elevation(
    a: Point, b: Point, c: Point
) -> tuple[np.float64 | None, np.float64]:
    """Azimuth and elevation of the angle at vertex ``b`` for the ordered triple.

    The vertex is ``b``; the two arms are ``b → a`` and ``b → c``. The result is
    the *directed* turn from arm ``BA`` to arm ``BC``, split into a horizontal
    component (azimuth) and a vertical component (elevation). This is the
    three-point sibling of :func:`azimuth`/:func:`elevation`, surfaced by the
    *Angle at Vertex* measurement.

    The triple is **ordered**: swapping ``a`` and ``c`` yields the explementary
    azimuth (``2π − az``, for a non-zero turn) and the negated elevation.

    Parameters
    ----------
    a, b, c : Point
        The first arm endpoint, the vertex, and the second arm endpoint.

    Returns
    -------
    tuple[numpy.float64 | None, numpy.float64]
        ``(azimuth, elevation)`` in radians.

        ``azimuth`` is the horizontal turn from ``BA`` to ``BC``, altitude
        ignored, normalised to ``[0, 2π)``. It is ``None`` when either arm has
        no horizontal extent (a purely vertical arm whose horizontal length is
        ``< EPS_DISTANCE``) — the bearing is undefined there.

        ``elevation`` is ``elevation(b, c) − elevation(b, a)`` in ``[-π, π]``;
        always defined when the arms have non-zero 3-D length.

    Raises
    ------
    ValueError
        If either arm has zero 3-D length (``distance(a, b)`` or
        ``distance(c, b)`` ``< EPS_DISTANCE``) — the angle is undefined.
    """
    # The arm deltas are recomputed across distance() (guard), the inline
    # azimuth below, and elevation() (return). That redundancy is intentional:
    # this runs once per measurement, so the few extra subtractions cost
    # nothing, and delegating to distance()/elevation() keeps those formulas
    # single-sourced rather than duplicating them here.
    if distance(a, b) < EPS_DISTANCE:
        raise ValueError("three_point_azimuth_elevation: arm BA has zero length")
    if distance(c, b) < EPS_DISTANCE:
        raise ValueError("three_point_azimuth_elevation: arm BC has zero length")

    ba_e, ba_n = a.easting - b.easting, a.northing - b.northing
    bc_e, bc_n = c.easting - b.easting, c.northing - b.northing
    if np.hypot(ba_e, ba_n) < EPS_DISTANCE or np.hypot(bc_e, bc_n) < EPS_DISTANCE:
        azimuth_turn = None
    else:
        azimuth_turn = normalize_to_2pi(np.arctan2(bc_e, bc_n) - np.arctan2(ba_e, ba_n))

    return azimuth_turn, elevation(b, c) - elevation(b, a)


# ---------------------------------------------------------------------------
# 3-D convex hull → Solid
# ---------------------------------------------------------------------------


class HullFallback(enum.Enum):
    """Which path :func:`convex_hull_3d` took to produce its Solid.

    Returned as the third element of the :func:`convex_hull_3d` tuple so a
    caller can tell a genuine 3-D hull apart from the two degenerate flat-Solid
    fallbacks. Branch on this, not on the Solid's ``name``, which is a display
    label. It is transient: it is not stored on the Solid or persisted.

    Fields
    ------
    value : str
        The machine-readable tag for this path (``"none"``, ``"coplanar"``,
        ``"qhull_failure"``), suitable for logging.

    Members
    -------
    NONE
        A genuine rank-3 convex hull was built: the Solid is a B-rep facet shell.
    COPLANAR
        The points lie on one plane, so the Solid is a flat, zero-extent wrapper
        around their 2-D hull (the expected flat-input outcome).
    QHULL_FAILURE
        A rank-3 point set that QHull nonetheless rejected on a
        precision/degeneracy borderline, flattened onto its best-fit plane.
    """

    NONE = "none"
    COPLANAR = "coplanar"
    QHULL_FAILURE = "qhull_failure"


def _principal_axes(centered: np.ndarray) -> tuple[int, np.ndarray]:
    """Return ``(rank, axes)`` of a mean-centred 3-D point cloud.

    ``rank`` counts the principal axes along which some point lies farther than
    ``EPS_DISTANCE`` from the mean: 3 for a cloud with volume, 2 for a coplanar
    one, 1 for a collinear one, 0 for coincident points. The absolute metre
    tolerance keeps UTM rounding noise (~1e-9 m) from promoting a flat or
    collinear set to a higher rank.

    ``axes`` has shape ``(2, 3)``: an orthonormal basis of the best-fit plane.
    SVD leaves the basis handedness arbitrary, so it is fixed here to have an
    upward normal. A ring that is counter-clockwise in this basis is therefore
    also counter-clockwise in ``(easting, northing)``, the polygon storage
    convention. (For a vertical plane the ``(E, N)`` winding is undefined.)
    """
    _, _, axes = np.linalg.svd(centered, full_matrices=False)
    extents = np.max(np.abs(centered @ axes.T), axis=0)
    basis = axes[:2]
    if _cross2d(basis[0, :2], basis[1, :2]) < 0.0:  # altitude of basis[0] × basis[1]
        basis[1] = -basis[1]
    return int(np.count_nonzero(extents > EPS_DISTANCE)), basis


def _hull_solid(name: str, layers: tuple[str, ...], id_factory: IDFactory) -> Solid:
    """Mint the hull Solid with the default hull appearance."""
    return Solid(
        id=id_factory.next_id("so"),
        name=name,
        layers=layers,
        alpha=1.0,
        visibility=True,
        line_color="#000000",
        fill_color="#808080",
    )


def _hull_polygon(name: str, point_ids: tuple[str, ...], id_factory: IDFactory) -> Polygon:
    """Mint one hull Polygon with the default hull appearance."""
    return Polygon(
        id=id_factory.next_id("pg"),
        name=name,
        alpha=1.0,
        visibility=True,
        point_ids=point_ids,
        is_convex=True,
        line_color="#000000",
        fill_color="#808080",
    )


def _hull_facets(
    hull: ConvexHull,
    coords: np.ndarray,
    ids: Sequence[str],
    id_factory: IDFactory,
) -> list[Polygon]:
    """Triangle :class:`Polygon` facets of a 3-D :class:`scipy.spatial.ConvexHull`.

    Each QHull simplex becomes one triangle Polygon referencing the original
    vertex Point IDs (``ids`` indexes into the input set, so no new points are
    minted). The triangle is wound so its right-hand normal agrees with QHull's
    outward facet normal (``hull.equations``); QHull's own simplex vertex order
    is not consistently oriented.

    Parameters
    ----------
    hull : scipy.spatial.ConvexHull
        The computed 3-D hull.
    coords : numpy.ndarray
        Point cloud, shape ``(n, 3)``, aligned with ``ids``.
    ids : Sequence[str]
        Point IDs aligned with ``coords`` rows.
    id_factory : IDFactory
        Source of the new facet Polygon IDs.
    """
    facets: list[Polygon] = []
    for simplex, equation in zip(hull.simplices, hull.equations):
        tri = list(simplex)
        normal = equation[:3]
        # NOTE: hull facets are wound by 3-D OUTWARD NORMAL, deliberately NOT by
        # 2-D CCW (invariant #3). Do not "fix" this by running facets through
        # 2-D CCW normalization — that would corrupt the shell's orientation.
        v0, v1, v2 = (coords[tri[0]], coords[tri[1]], coords[tri[2]])
        if float(np.dot(np.cross(v1 - v0, v2 - v0), normal)) < 0.0:
            tri = [tri[0], tri[2], tri[1]]
        facets.append(_hull_polygon("hull_facet", tuple(ids[int(i)] for i in tri), id_factory))
    return facets


def convex_hull_3d(
    points_3d: Mapping[str, Point],
    point_ids: Sequence[str],
    id_factory: IDFactory,
) -> tuple[Solid, list[Polygon], HullFallback]:
    """Convex hull of a 3-D point set as a :class:`Solid` of triangular facets.

    Runs :class:`scipy.spatial.ConvexHull` on the ``(easting, northing,
    altitude)`` coordinates of the named points (QHull is the Quickhull
    implementation, Barber et al. 1996). Each hull facet becomes a new triangle
    :class:`Polygon` referencing the original vertex Point IDs (QHull's
    ``simplices`` index into the input set, so no new points are minted); the
    returned :class:`Solid` lists those facet polygons as its ``layers``.

    .. warning::
       The returned Solid is a **boundary-representation (B-rep) shell** of
       triangular facets, *not* the ordered bottom-to-top cross-section *stack*
       that :func:`solid_volume_centroid`, :func:`solid_faces`, and
       :func:`solid_lateral_surface_area` consume. Its ``layers`` are facets,
       not stacked cross-sections, so feeding this Solid to those functions is a
       category error — they detect the facet shell and raise ``ValueError``
       rather than return a wrong number. Use the per-facet geometry directly
       (or a dedicated B-rep volume routine) to measure a hull.

    This is the one service function permitted to mint IDs (design doc
    ``docs/implementation-design.md`` §13.12):
    the number of facets is unknown until QHull runs, so the function takes an
    :class:`~geometry.utils.id_factory.IDFactory` and calls ``next_id`` for the
    Solid (``so``) and each facet Polygon (``pg``). Callers pass their
    ``project.id_factory``.

    Facet triangles are wound so their right-hand normal points out of the hull.

    Coplanar fallback (design doc ``docs/implementation-design.md`` §13.7):
    coplanarity is detected up front from the rank of the mean-centred
    coordinates rather than inferred from a QHull exception, which also fires for
    unrelated precision failures. A coplanar set yields a *degenerate* Solid: the
    2-D hull, taken within the points' own plane so vertical and sloped planes
    work too, stored as two identical Polygon layers (hence zero volume). The
    caller is expected to flag it via
    :func:`geometry.services.validation.validate_solid_non_degenerate` against
    :data:`~geometry.utils.constants.EPS_VOLUME` and warn the user rather than
    silently storing an invisible zero-extent Solid.

    The Solid carries a generic name. The caller renames it to the spec's
    ``"[original_name]_convex_hull_3d"``, since only it knows the original object.

    Parameters
    ----------
    points_3d : Mapping[str, Point]
        Point lookup covering every ID in ``point_ids``.
    point_ids : Sequence[str]
        IDs of the input points (a subset of ``points_3d``). At least 4 distinct
        IDs are required for a 3-D hull; repeats are ignored.
    id_factory : IDFactory
        Allocator for the new Solid and facet Polygon IDs.

    Returns
    -------
    tuple[Solid, list[Polygon], HullFallback]
        The hull Solid, the list of its facet Polygons (for the caller to insert
        into the project store), and the :class:`HullFallback` naming which path
        produced the Solid.

    Raises
    ------
    ValueError
        If fewer than 4 distinct point IDs are supplied, if a point ID is absent from
        ``points_3d``, if any input coordinate is non-finite (``nan`` or
        ``±inf``) or too large to centre, or if all points are collinear (or
        coincident).
    """
    ids = list(dict.fromkeys(point_ids))
    if len(ids) < 4:
        raise ValueError(f"convex_hull_3d requires at least 4 distinct points; got {len(ids)}")
    try:
        coords = np.array([_xyz(points_3d[pid]) for pid in ids], dtype=np.float64)
    except KeyError as exc:
        raise ValueError(
            f"convex_hull_3d: point ID {exc.args[0]!r} is not present in points_3d"
        ) from exc

    if not np.all(np.isfinite(coords)):
        raise ValueError("convex_hull_3d: input coordinates contain nan or ±inf")

    # Work relative to the mean: the rank test needs centred points, and QHull
    # keeps more precision near the origin than at UTM magnitudes.
    with np.errstate(over="ignore", invalid="ignore"):
        coords = coords - coords.mean(axis=0)
    if not np.all(np.isfinite(coords)):  # the SVD would not terminate on inf/nan
        raise ValueError("convex_hull_3d: input coordinates are too large")

    rank, plane_axes = _principal_axes(coords)
    if rank < 2:
        raise ValueError("convex_hull_3d: input points are collinear; no hull exists")
    if rank == 2:
        solid, facets = _flat_hull_solid(coords, ids, plane_axes, id_factory)
        return solid, facets, HullFallback.COPLANAR

    try:
        hull = ConvexHull(coords)
    except QhullError as exc:
        _logger.warning(
            "convex_hull_3d: a rank-3 point set failed QHull on a "
            "precision/degeneracy borderline; routing to the flat 2-D fallback.",
            exc_info=exc,
        )
        solid, facets = _flat_hull_solid(coords, ids, plane_axes, id_factory)
        return solid, facets, HullFallback.QHULL_FAILURE

    facets = _hull_facets(hull, coords, ids, id_factory)

    solid = _hull_solid("Convex Hull 3D", tuple(f.id for f in facets), id_factory)
    return solid, facets, HullFallback.NONE


def _flat_hull_solid(
    coords: np.ndarray,
    ids: Sequence[str],
    plane_axes: np.ndarray,
    id_factory: IDFactory,
) -> tuple[Solid, list[Polygon]]:
    """Degenerate flat Solid for the two :func:`convex_hull_3d` fallbacks.

    Takes the 2-D hull of the points projected onto ``plane_axes`` and wraps it
    in a Solid with two identical Polygon layers (zero extent → zero volume).

    Parameters
    ----------
    coords : numpy.ndarray
        Mean-centred point cloud, shape ``(n, 3)`` in ``(easting, northing,
        altitude)`` order.
    ids : Sequence[str]
        Point IDs aligned with ``coords`` rows.
    plane_axes : numpy.ndarray
        In-plane basis from :func:`_principal_axes`; its upward normal makes the
        hull ring counter-clockwise in ``(E, N)`` (undefined for a vertical
        plane, whose ``(E, N)`` area is zero).
    id_factory : IDFactory
        Source of the new Polygon and Solid IDs.

    Returns
    -------
    tuple[Solid, list[Polygon]]
        The flat Solid and its single hull Polygon.

    Raises
    ------
    ValueError
        If QHull rejects the projected points as too close to collinear.
    """
    try:
        flat = ConvexHull(coords @ plane_axes.T)
    except QhullError as exc:
        raise ValueError("convex_hull_3d: input points are collinear; no hull exists") from exc
    polygon = _hull_polygon("hull_polygon", tuple(ids[int(i)] for i in flat.vertices), id_factory)
    # The same polygon ID twice, on purpose: identical layers give zero extent. The
    # object store / cascading delete must therefore tolerate a layer ID appearing
    # more than once within a single Solid.
    layers = (polygon.id, polygon.id)
    return _hull_solid("Convex Hull 3D (degenerate)", layers, id_factory), [polygon]


# ---------------------------------------------------------------------------
# Ball geometry
# ---------------------------------------------------------------------------


def _require_non_negative(name: str, value: float) -> None:
    """Reject a non-finite or negative dimension before a volume/area formula.

    Without it a corrupt radius or height would turn into a wrong-signed or
    ``nan`` measure with no error. Exactly ``0`` is permitted (a well-defined
    zero measure), unlike the validators in :mod:`geometry.services.validation`,
    which forbid *constructing* an object with a zero dimension.
    """
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite; got {value!r}")
    if value < 0.0:
        raise ValueError(f"{name} must be >= 0; got {value!r}")


def ball_volume(radius: float) -> np.float64:
    """Volume of a ball of the given radius: ``(4/3)·π·r³``.

    Raises
    ------
    ValueError
        If ``radius`` is non-finite or negative (defense-in-depth: a corrupt
        radius would otherwise yield a ``nan`` or negative volume silently).
    """
    _require_non_negative("Radius", radius)
    return np.float64(4.0 / 3.0 * math.pi * radius**3)


def ball_surface_area(radius: float) -> np.float64:
    """Surface area of a ball of the given radius: ``4·π·r²``.

    Raises
    ------
    ValueError
        If ``radius`` is non-finite or negative.
    """
    _require_non_negative("Radius", radius)
    return np.float64(4.0 * math.pi * radius**2)


def ball_cross_section_radius(ball_radius: float, distance_to_plane: float) -> np.float64 | None:
    """Radius of a ball's circular cross-section at a given plane distance.

    The intersection of a ball (radius ``r``) with a plane at signed distance
    ``d`` from its centre is a circle of radius ``√(r² − d²)`` when ``|d| ≤ r``.
    Returns ``None`` when ``|d| > r`` (the plane misses the ball) so the Slice
    renderer can skip the ball rather than feed a negative radicand to ``sqrt``
    (``docs/implementation-design.md`` §13.3). A plane tangent to the ball
    (``|d| = r``) yields ``0.0``.

    Parameters
    ----------
    ball_radius : float
        Ball radius in metres.
    distance_to_plane : float
        Signed distance from the ball centre to the cutting plane.

    Returns
    -------
    numpy.float64 or None
        The cross-section radius, or ``None`` if the plane does not meet the
        ball.

    Raises
    ------
    ValueError
        If ``ball_radius`` is non-finite or negative. Without this guard a
        negative radius would make ``abs(distance_to_plane) > ball_radius``
        always true and the function would silently return ``None``, masking
        the corrupt input instead of rejecting it (consistent with
        :func:`ball_volume` and the other ball/cylinder measures).
    ValueError
        If ``distance_to_plane`` is non-finite. A ``nan`` distance makes the
        miss-guard ``abs(distance_to_plane) > ball_radius`` evaluate ``False``,
        so the function would return ``sqrt(r² − nan) = nan`` and corrupt the
        ``None``-means-"plane misses ball" contract.
    """
    _require_non_negative("Radius", ball_radius)
    if not math.isfinite(distance_to_plane):
        raise ValueError(f"distance_to_plane must be finite; got {distance_to_plane!r}")
    if abs(distance_to_plane) > ball_radius:
        return None
    return np.sqrt(np.float64(ball_radius) ** 2 - np.float64(distance_to_plane) ** 2)


def ball_tangent_direction(center: Point, surface_point: Point) -> np.float64:
    """Azimuth of the radius from a ball's centre to a point on its surface.

    A ball tangent at ``surface_point`` must be perpendicular to this radius;
    :func:`geometry.services.validation.validate_ball_tangent_perpendicular`
    enforces that in 3-D. This returns only the horizontal bearing of the radius,
    delegating to :func:`azimuth`. At the ball's poles (horizontal offset
    ``< EPS_DISTANCE``) the radius is vertical and has no bearing; ``0.0`` is
    returned there by convention.

    Returns
    -------
    numpy.float64
        Radius azimuth in radians in ``[0, 2π)``.

    Raises
    ------
    ValueError
        If the two points coincide (3-D distance ``< EPS_DISTANCE``), so there
        is no radius.
    """
    if distance(center, surface_point) < EPS_DISTANCE:
        raise ValueError("ball_tangent_direction: surface_point coincides with the ball's centre")
    if np.hypot(*_delta(center, surface_point)) < EPS_DISTANCE:
        return np.float64(0.0)
    return azimuth(center, surface_point)


# ---------------------------------------------------------------------------
# Cylinder geometry
# ---------------------------------------------------------------------------


def cylinder_volume(radius: float, height: float) -> np.float64:
    """Volume of a right cylinder: ``π·r²·h``.

    Raises
    ------
    ValueError
        If ``radius`` or ``height`` is non-finite or negative (defense-in-depth:
        a corrupt input would otherwise yield a ``nan`` or negative volume).
    """
    _require_non_negative("Radius", radius)
    _require_non_negative("Height", height)
    return np.float64(math.pi * radius**2 * height)


def cylinder_lateral_surface_area(radius: float, height: float) -> np.float64:
    """Lateral (side) surface area of a cylinder: ``2·π·r·h``.

    Raises
    ------
    ValueError
        If ``radius`` or ``height`` is non-finite or negative.
    """
    _require_non_negative("Radius", radius)
    _require_non_negative("Height", height)
    return np.float64(2.0 * math.pi * radius * height)


def cylinder_total_surface_area(radius: float, height: float) -> np.float64:
    """Total surface area of a closed cylinder: ``2·π·r·h + 2·π·r²``.

    Raises
    ------
    ValueError
        If ``radius`` or ``height`` is non-finite or negative.
    """
    _require_non_negative("Radius", radius)
    _require_non_negative("Height", height)
    return np.float64(2.0 * math.pi * radius * height + 2.0 * math.pi * radius**2)


def cylinder_axis_vector(cylinder: Cylinder) -> np.ndarray:
    """Unit vector along a cylinder's axis in ``(easting, northing, altitude)``.

    Vertical cylinders short-circuit to ``(0, 0, 1)`` without touching
    ``axis_azimuth`` — which is meaningless in vertical mode and stored as
    ``0.0`` (``docs/implementation-design.md`` §13.2). Inclined cylinders use
    the azimuth + elevation
    convention ``(sin(az)·cos(el), cos(az)·cos(el), sin(el))``, matching
    :func:`vector_endpoint`.

    Returns
    -------
    numpy.ndarray
        Unit axis vector, shape ``(3,)``.
    """
    if cylinder.axis_mode == "vertical":
        return np.array([0.0, 0.0, 1.0], dtype=np.float64)
    az = cylinder.axis_azimuth
    el = cylinder.axis_elevation
    cos_el = math.cos(el)
    return np.array(
        [math.sin(az) * cos_el, math.cos(az) * cos_el, math.sin(el)],
        dtype=np.float64,
    )


def _require_positive_dimensions(*values: float) -> None:
    """Reject a non-finite or non-positive cross-section dimension."""
    if not all(math.isfinite(value) and value > 0.0 for value in values):
        raise ValueError(f"cross-section dimensions must be finite and > 0; got {values!r}")


@dataclass(frozen=True)
class CircleSection:
    """Circular slice of a cylinder: a cut perpendicular to its axis.

    Fields
    ------
    radius : float
        The cylinder radius. Must be finite and ``> 0`` (``ValueError``).
    """

    radius: float

    def __post_init__(self) -> None:
        _require_positive_dimensions(self.radius)


@dataclass(frozen=True)
class EllipseSection:
    """Elliptical slice of a cylinder: a cut oblique to its axis.

    Fields
    ------
    semi_major : float
        ``radius / cos(θ)`` for the angle ``θ`` between the plane normal and the
        cylinder axis. Must be ``>= semi_minor`` (``ValueError``).
    semi_minor : float
        The cylinder radius. Must be finite and ``> 0`` (``ValueError``).
    """

    semi_major: float
    semi_minor: float

    def __post_init__(self) -> None:
        _require_positive_dimensions(self.semi_major, self.semi_minor)
        if self.semi_major < self.semi_minor:
            raise ValueError(
                "ellipse semi_major must be >= semi_minor; "
                f"got {self.semi_major!r} < {self.semi_minor!r}"
            )


@dataclass(frozen=True)
class RectangleSection:
    """Rectangular slice of a cylinder: a cut parallel to its axis.

    Fields
    ------
    width : float
        ``2 · radius``, the chord for a plane containing the axis. Must be
        finite and ``> 0`` (``ValueError``).
    height : float
        The cylinder height. Must be finite and ``> 0`` (``ValueError``).
    """

    width: float
    height: float

    def __post_init__(self) -> None:
        _require_positive_dimensions(self.width, self.height)


CylinderCrossSection = CircleSection | EllipseSection | RectangleSection
"""Any planar slice of a cylinder; dispatch on the concrete class."""


def cylinder_cross_section(cylinder: Cylinder, plane_normal: np.ndarray) -> CylinderCrossSection:
    """Classify and size the cross-section of a cylinder cut by a plane.

    The shape is governed by the angle ``θ`` between the cutting plane's normal
    and the cylinder axis:

    * normal **parallel** to the axis (cut perpendicular to the axis) → a
      **circle** of radius ``r``;
    * normal **perpendicular** to the axis (cut parallel to the axis) → a
      **rectangle** ``2r`` wide and ``h`` tall;
    * otherwise → an **ellipse** with semi-minor axis ``r`` and semi-major axis
      ``r / cos(θ)``.

    Classification tests ``cos θ`` directly — **circle** when
    ``(1 − cos θ) < EPS_ANGLE``, **rectangle** when ``cos θ < EPS_ANGLE`` — and
    **not** the ``acos`` output. ``acos`` is ill-conditioned as ``cos θ → 1``, so
    a tolerance of ``EPS_ANGLE`` on ``θ`` would demand ``cos θ`` within ~5e-19 of
    1.0, finer than float64 resolves, and a trig-derived normal along the axis
    would misclassify as an ellipse.

    Parameters
    ----------
    cylinder : Cylinder
        Source cylinder (provides ``radius``, ``height``, and axis).
    plane_normal : numpy.ndarray
        Normal vector of the cutting plane, shape ``(3,)``. Need not be unit
        length; it is normalised internally.

    Returns
    -------
    CylinderCrossSection
        A :class:`CircleSection`, :class:`EllipseSection` or
        :class:`RectangleSection`.

    Raises
    ------
    ValueError
        If ``plane_normal`` contains a non-finite component, or is the zero
        vector so that the cut angle is undefined.

    Notes
    -----
    Only the plane's *normal* is consumed, not its position, so the sizes are
    idealised in two ways:

    * **Rectangle** — the width assumes a plane containing the axis. A parallel
      plane at perpendicular distance ``d`` cuts the narrower chord
      ``2·√(r² − d²)``.
    * **Ellipse** — the axes are those of the *infinite* cylinder, and do not
      depend on where the plane crosses the axis. On a finite cylinder a steep
      cut runs into the end caps, which truncate the ellipse; a near-parallel
      cut can report a ``semi_major`` far longer than the cylinder.

    The circle is exact for any perpendicular plane that meets the cylinder.
    """
    axis = cylinder_axis_vector(cylinder)
    normal = np.asarray(plane_normal, dtype=np.float64)
    if not np.all(np.isfinite(normal)):
        raise ValueError(
            f"cylinder_cross_section: plane_normal contains nan or ±inf; got {plane_normal!r}"
        )
    largest = float(np.max(np.abs(normal)))
    if largest == 0.0:
        raise ValueError("cylinder_cross_section: plane_normal has zero length")
    normal = normal / largest  # keeps the norm from over- or underflowing
    cos_theta = abs(float(np.dot(axis, normal))) / float(np.linalg.norm(normal))
    r = float(cylinder.radius)
    if (1.0 - cos_theta) < EPS_ANGLE:  # normal ∥ axis → perpendicular cut
        return CircleSection(r)
    if cos_theta < EPS_ANGLE:  # normal ⊥ axis → parallel cut
        return RectangleSection(2.0 * r, float(cylinder.height))
    return EllipseSection(r / cos_theta, r)


# ---------------------------------------------------------------------------
# Solid geometry (Mirtich 1996 polyhedral mass properties)
# ---------------------------------------------------------------------------


def _is_facet_shell(rings: Sequence[Sequence[str]]) -> bool:
    """Whether polygon layers form a closed facet shell rather than a stack.

    ``Solid.layers`` normally holds an ordered bottom-to-top stack of
    cross-sections, but :func:`convex_hull_3d` stores the triangular *facets* of
    a closed shell there. Integrating a shell as a stack would pair facet *i*
    with facet *i+1* and return a meaningless volume, so callers reject it.

    In a closed shell the facets are all different and every edge joins exactly
    two of them. A cross-section stack never satisfies that, even when layers
    share vertices or edges; the flat hull fallback does not either, because its
    two layers are the same polygon. Edge direction is ignored on purpose: a
    facet may be re-wound to counter-clockwise when its polygon is edited.
    """
    edges = Counter(frozenset(edge) for ring in rings for edge in zip(ring, (*ring[1:], *ring[:1])))
    distinct = {frozenset(ring) for ring in rings}
    return len(distinct) == len(rings) and all(count == 2 for count in edges.values())


def _solid_layer_rings(
    solid: Solid,
    objects: Mapping[str, GeoObject],
    points: Mapping[str, Point],
) -> list[list[np.ndarray]]:
    """Resolve a Solid's layer stack to one ring of ``(3,)`` vertices per layer.

    Vertices are in stored order. A one-vertex ring is a point (apex/nadir)
    layer; polygon layers always have at least three.

    Raises
    ------
    ValueError
        If a layer or vertex ID does not resolve, if the layers form a
        convex-hull facet shell (see :func:`_is_facet_shell`), or if any vertex
        is non-finite.
    """
    id_rings: list[tuple[str, ...]] = []
    for layer_id in solid.layers:
        if layer_id.startswith("pt_"):
            id_rings.append((layer_id,))
            continue
        polygon = objects.get(layer_id)
        if not isinstance(polygon, Polygon):
            raise ValueError(  # noqa: TRY004 - a dangling reference, not a bad argument
                f"Solid {solid.id!r}: layer {layer_id!r} does not resolve to a stored Polygon"
            )
        id_rings.append(polygon.point_ids)
    if _is_facet_shell(id_rings):
        raise ValueError(
            f"Solid {solid.id!r} is a convex-hull facet shell, not a bottom-to-top "
            "cross-section stack; measure the hull's facets directly"
        )
    try:
        rings = [[_xyz(points[pid]) for pid in ids] for ids in id_rings]
    except KeyError as exc:
        raise ValueError(
            f"Solid {solid.id!r}: point ID {exc.args[0]!r} is not present in points"
        ) from exc
    if not all(np.all(np.isfinite(np.asarray(ring))) for ring in rings):
        raise ValueError(f"Solid {solid.id!r}: layer vertices contain nan or ±inf")
    return rings


def _reversed_ring(ring: Sequence[np.ndarray]) -> list[np.ndarray]:
    """Reverse a ring's winding while keeping its first vertex first.

    Keeping the first vertex means a fan triangulation of the reversed ring uses
    the same diagonals as the original, so the two describe the same surface even
    when the ring is not planar.
    """
    return [ring[0], *reversed(ring[1:])]


def _align_ring(low: list[np.ndarray], up: list[np.ndarray]) -> list[np.ndarray]:
    """Rotate ``up`` so its vertices correspond positionally to ``low``.

    Equal-size rings may start at different vertices. Of the ``n`` cyclic
    rotations this returns the one with the smallest total squared distance
    between ``low[i]`` and ``up[i]`` (the earliest on a tie). Winding is never
    changed; the caller has already made it agree.
    """
    n = len(low)
    low_coords = np.array(low)
    doubled = np.array(up + up)
    scores = [np.sum((low_coords - doubled[k : k + n]) ** 2) for k in range(n)]
    k = int(np.argmin(scores))
    return up[k:] + up[:k]


def _match_rings(rings: list[list[np.ndarray]]) -> list[list[np.ndarray]]:
    """Make each polygon ring agree with the one below in winding, then in start.

    The first polygon ring is made counter-clockwise in ``(E, N)``. Each later
    one is reversed if its 3-D normal opposes the ring below. Judging every ring
    by its own ``(E, N)`` winding is not enough: two near-vertical cross-sections
    that lean opposite ways are both counter-clockwise there, yet wind oppositely
    around the solid, and joining them would fold the shell through itself.

    Comparing normals identifies the right winding only while adjacent layers
    turn by less than 90° (see :func:`solid_faces`).

    Raises
    ------
    ValueError
        If two adjacent polygon rings have differing vertex counts, for which no
        vertex correspondence is defined.
    """
    matched: list[list[np.ndarray]] = []
    below: list[np.ndarray] | None = None
    for ring in rings:
        if len(ring) > 1:  # a point layer has no winding or start to match
            normal = _face_area_vector(ring)
            if below is None:
                if normal[2] < -EPS_AREA:
                    ring = _reversed_ring(ring)
            else:
                if len(below) != len(ring):
                    raise ValueError(
                        "solid lateral band between polygons of differing vertex counts "
                        "is not supported"
                    )
                if float(np.dot(normal, _face_area_vector(below))) < 0.0:
                    ring = _reversed_ring(ring)
                ring = _align_ring(below, ring)
            below = ring
        matched.append(ring)
    return matched


def _lateral_faces(low: list[np.ndarray], up: list[np.ndarray]) -> list[list[np.ndarray]]:
    """Lateral faces between two adjacent layers from :func:`_match_rings`.

    Two polygon layers yield one quad per edge; a point layer on either side
    yields a triangle fan.
    """
    n = max(len(low), len(up))
    if len(up) == 1:
        return [[low[i], low[(i + 1) % n], up[0]] for i in range(n)]
    if len(low) == 1:
        return [[low[0], up[(i + 1) % n], up[i]] for i in range(n)]
    return [[low[i], low[(i + 1) % n], up[(i + 1) % n], up[i]] for i in range(n)]


def solid_faces(
    solid: Solid,
    objects: Mapping[str, GeoObject],
    points: Mapping[str, Point],
) -> list[list[np.ndarray]]:
    """Closed B-rep of a Solid as a list of consistently wound polygon faces.

    Builds the boundary representation from the layer stack
    (``docs/implementation-design.md`` §13.8): a bottom cap (first layer,
    reversed so its normal faces down), a top cap (last layer, counter-clockwise
    so its normal faces up), and the lateral faces between every pair of adjacent
    layers. Point (apex/nadir) end layers have no cap; their band is a triangle
    fan. Normals point outward for a stack ordered bottom to top. If the stack
    runs downward (or sideways, away from the first layer's upward normal), every
    face points inward instead; the winding is uniform either way.

    .. warning::
       Adjacent polygon layers must turn by less than 90° relative to each other.
       At or beyond a right angle their relative winding is ambiguous: the shell
       still closes, but it is folded and its volume and areas are wrong, with no
       error raised. Insert an intermediate layer to split a sharper bend.

    Adjacent polygon layers are matched by the cyclic rotation that brings their
    vertices closest together, whichever vertex each polygon is stored from. The
    stored starting vertices matter in two cases only:

    * two rotations are equally close (a square under the same square turned by
      exactly 45°), so the correspondence is ambiguous;
    * an end layer is not planar, so its cap has no unique surface: it is split
      along the diagonals from its first vertex. For the top cap that is the
      vertex matched to the first vertex of the first polygon layer.

    A deliberate twist beyond the nearest match cannot be expressed.

    Parameters
    ----------
    solid : Solid
        The solid whose layer stack is converted.
    objects : Mapping[str, GeoObject]
        Object lookup resolving each polygon layer ID to its Polygon.
    points : Mapping[str, Point]
        Point lookup resolving every vertex ID.

    Returns
    -------
    list[list[numpy.ndarray]]
        Faces, each a list of ``(3,)`` vertex arrays. A face need not be planar
        (for example a lateral quad between twisted layers); read it as the
        triangle fan from its first vertex.

    Raises
    ------
    ValueError
        If a layer or vertex ID does not resolve, a vertex is non-finite, the
        layers are a convex-hull facet shell rather than a cross-section stack,
        or adjacent polygon layers have differing vertex counts.
    """
    caps, laterals = _solid_brep(solid, objects, points)
    return caps + laterals


def _solid_brep(
    solid: Solid,
    objects: Mapping[str, GeoObject],
    points: Mapping[str, Point],
) -> tuple[list[list[np.ndarray]], list[list[np.ndarray]]]:
    """Return ``(cap_faces, lateral_faces)`` of a Solid's closed B-rep.

    Each ring is matched *once* (:func:`_match_rings`), and the caps and both
    neighbouring bands all use that ring. Matching per band instead would let
    faces disagree about a shared ring and leave the shell open. Raises as
    documented on :func:`solid_faces`.
    """
    rings = _match_rings(_solid_layer_rings(solid, objects, points))
    caps: list[list[np.ndarray]] = []
    if len(rings[0]) > 1:
        caps.append(_reversed_ring(rings[0]))
    if len(rings[-1]) > 1:
        caps.append(rings[-1])
    laterals = [face for low, up in itertools.pairwise(rings) for face in _lateral_faces(low, up)]
    return caps, laterals


def _face_area_vector(face: Sequence[np.ndarray]) -> np.ndarray:
    """Newell area vector of a polygon face (½·Σ vᵢ × vᵢ₊₁).

    Accumulated relative to the first vertex. The sum is translation-invariant,
    but at absolute UTM coordinates its terms reach ~1e12 and cancel down to the
    face area, costing small faces most of their significant digits.
    """
    fan = np.asarray(face) - face[0]
    return 0.5 * np.cross(fan[1:-1], fan[2:]).sum(axis=0)


def _planar_area(face: Sequence[np.ndarray]) -> float:
    """Area of a planar face, convex or concave.

    A non-planar ring yields its area projected along its area vector.
    """
    return float(np.linalg.norm(_face_area_vector(face)))


def _lateral_area(face: Sequence[np.ndarray]) -> float:
    """Area of a lateral triangle or quad, summed over its fan triangles.

    A quad between twisted or lofted layers is not planar, and its Newell vector
    would give only the projected area. The triangles are the same ones
    :func:`solid_volume_centroid` integrates, so area and volume describe one
    surface.
    """
    return sum(_planar_area((face[0], b, c)) for b, c in itertools.pairwise(face[1:]))


def solid_volume_centroid(
    solid: Solid,
    objects: Mapping[str, GeoObject],
    points: Mapping[str, Point],
) -> tuple[np.float64, np.ndarray]:
    """Volume and centroid of a Solid (Mirtich 1996 polyhedral mass properties).

    Builds the closed B-rep via :func:`solid_faces`, fan-triangulates each face,
    and accumulates the signed-tetrahedron decomposition — the divergence-theorem
    surface integral underlying Mirtich's method. The volume is
    ``Σ (p₀ · (p₁ × p₂)) / 6`` over the triangles; the centroid is the
    volume-weighted mean of the tetra centroids ``(p₀+p₁+p₂)/4``.

    The sum is accumulated relative to a reference vertex rather than the UTM
    origin. The decomposition is translation-invariant, but at E~5e5, N~4e6 the
    unshifted products reach ~1e13 for a metre-scale solid and the volume would
    emerge as their tiny difference. The offset is added back to the centroid.

    Because every face is consistently wound, the signed volume's sign is
    uniform: the reported volume is its magnitude, and the centroid ``ΣC / ΣV``
    is correct whether the shell is globally outward- or inward-oriented.

    A degenerate (zero-extent) Solid returns volume ``0.0`` paired with a
    **nan-filled centroid**, not a fabricated ``(0, 0, 0)``, which in UTM metres
    is a real place far from the geometry. Callers gate on volume via
    :func:`geometry.services.validation.validate_solid_non_degenerate` against
    :data:`~geometry.utils.constants.EPS_VOLUME`. Identical layers, and flat
    layers at one constant altitude, cancel exactly. Distinct layers in one
    *tilted* plane may leave a rounding residue slightly above the threshold.

    Parameters
    ----------
    solid : Solid
        The solid to measure.
    objects : Mapping[str, GeoObject]
        Object lookup resolving polygon layers.
    points : Mapping[str, Point]
        Point lookup resolving vertices.

    Returns
    -------
    tuple[numpy.float64, numpy.ndarray]
        ``(volume, centroid)`` — non-negative volume in cubic metres and the
        ``(easting, northing, altitude)`` centroid, shape ``(3,)``. When
        ``|volume| < EPS_VOLUME`` the result is ``(0.0, np.full(3, nan))``.

    Raises
    ------
    ValueError
        For any reason documented on :func:`solid_faces`, or if the accumulation
        overflows (extents of roughly 1e77 m and beyond).
    """
    faces = solid_faces(solid, objects, points)
    ref = faces[0][0]
    signed_v = 0.0
    moment = np.zeros(3, dtype=np.float64)
    for face in faces:
        v0 = face[0] - ref
        for b, c in itertools.pairwise(face[1:]):
            # Edge vectors from face[0] make a zero-area triangle contribute
            # exactly 0, so a Solid of two identical layers (the flat hull
            # fallback) cancels exactly instead of leaving a rounding residue
            # above EPS_VOLUME.
            tetra = float(np.dot(v0, np.cross(b - face[0], c - face[0]))) / 6.0
            signed_v += tetra
            moment += tetra * (v0 + (b - ref) + (c - ref)) / 4.0
    # Fail loud on overflow: ``nan < EPS_VOLUME`` is False, so a corrupt sum would
    # otherwise be returned as if it were a volume.
    if not (math.isfinite(signed_v) and np.all(np.isfinite(moment))):
        raise ValueError(
            "solid_volume_centroid: non-finite accumulation "
            f"(signed volume {signed_v!r}); the coordinates are too large"
        )
    if abs(signed_v) < EPS_VOLUME:
        return np.float64(0.0), np.full(3, np.nan, dtype=np.float64)
    return np.float64(abs(signed_v)), moment / signed_v + ref


def solid_lateral_surface_area(
    solid: Solid,
    objects: Mapping[str, GeoObject],
    points: Mapping[str, Point],
) -> np.float64:
    """Total area of a Solid's lateral faces (the bands between layers).

    A non-planar quad (twisted or lofted layers) is measured as its two
    triangles, the same surface :func:`solid_volume_centroid` integrates.

    Raises
    ------
    ValueError
        For any reason documented on :func:`solid_faces`.
    """
    _, laterals = _solid_brep(solid, objects, points)
    return np.float64(sum(_lateral_area(face) for face in laterals))


def solid_total_surface_area(
    solid: Solid,
    objects: Mapping[str, GeoObject],
    points: Mapping[str, Point],
) -> np.float64:
    """Total surface area of a Solid: lateral bands plus the cap faces.

    Caps are measured as planar polygons; a cap whose vertices are not coplanar
    contributes its projected area onto its mean plane.

    Raises
    ------
    ValueError
        For any reason documented on :func:`solid_faces`.
    """
    caps, laterals = _solid_brep(solid, objects, points)
    return np.float64(
        sum(_planar_area(face) for face in caps) + sum(_lateral_area(face) for face in laterals)
    )
