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

"""Tests for ``geometry.services.geometry`` (issues #13, #60, #78).

Covers both the 2-D plane geometry and the 3-D solid geometry the module
now provides. Each formula in the acceptance criteria gets a
known-input/known-output test:

* 2-D — direction (azimuth), 3-D Euclidean distance, elevation and the
  three-point azimuth/elevation, convexity, 2-D convex hull, signed area,
  the three intersection helpers (line-line, line-polygon, polygon-polygon)
  plus the ray-polygon distance, the two polygon distances, the tangent
  direction, and the vector endpoint.
* 3-D solids — the 3-D convex hull (B-rep facet shell), ball volume /
  surface area / cross-section radius / tangent, cylinder volume / surface
  area / axis vector / planar cross-section classification
  (:data:`CylinderCrossSection`), and Solid volume + centroid, lateral and
  total surface area, and the B-rep face builder (Mirtich 1996 mass
  properties, Wuttke 2021 cross-check).

Inputs are chosen so the expected results are exact (axis-aligned squares,
3-4-5 triangles, unit cubes/tetrahedra) and can be asserted without
depending on floating-point noise beyond a tight tolerance. Far-from-origin
UTM cases additionally lock the numerical precision.
"""

from __future__ import annotations

import logging
import math
from collections import Counter
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Literal

import numpy as np
import pytest
from scipy.spatial import QhullError  # pylint: disable=no-name-in-module

from geometry.models.common import DirectionMode, DirectionUnits
from geometry.models.cylinder import Cylinder
from geometry.models.point import Point
from geometry.models.polygon import Polygon
from geometry.models.solid import Solid
from geometry.services import geometry as geo
from geometry.utils.constants import EPS_DISTANCE, EPS_VOLUME
from geometry.utils.id_factory import IDFactory
from tests.builders import line as _line
from tests.builders import poly as _poly
from tests.builders import pt as _pt
from tests.builders import ray as _ray

# ---------------------------------------------------------------------------
# builders
# ---------------------------------------------------------------------------


def _unit_square(prefix: str = "s") -> tuple[dict[str, Point], Polygon]:
    """CCW unit-ish square with corners at (0,0),(2,0),(2,2),(0,2)."""
    pts = {
        f"{prefix}0": _pt(f"{prefix}0", 0, 0),
        f"{prefix}1": _pt(f"{prefix}1", 2, 0),
        f"{prefix}2": _pt(f"{prefix}2", 2, 2),
        f"{prefix}3": _pt(f"{prefix}3", 0, 2),
    }
    poly = _poly(f"pg_{prefix}", [f"{prefix}0", f"{prefix}1", f"{prefix}2", f"{prefix}3"])
    return pts, poly


# ---------------------------------------------------------------------------
# direction / distance
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("east", "north", "expected"),
    [
        (0.0, 1.0, 0.0),  # due North
        (1.0, 0.0, math.pi / 2),  # due East
        (0.0, -1.0, math.pi),  # due South
        (-1.0, 0.0, 3 * math.pi / 2),  # due West
    ],
)
def test_azimuth_cardinal_directions(east, north, expected):
    a = _pt("a", 0, 0)
    b = _pt("b", east, north)
    result = geo.azimuth(a, b)
    assert isinstance(result, np.float64)
    assert result == pytest.approx(expected)


def test_azimuth_normalized_to_2pi():
    # Due West would be atan2(-1, 0) = -pi/2; must normalize to 3pi/2, not stay negative.
    result = geo.azimuth(_pt("a", 0, 0), _pt("b", -1, 0))
    assert 0.0 <= result < 2 * math.pi


def test_distance_3_4_5():
    result = geo.distance(_pt("a", 0, 0), _pt("b", 3, 4))
    assert isinstance(result, np.float64)
    assert result == pytest.approx(5.0)


def test_distance_zero_for_coincident_points():
    assert geo.distance(_pt("a", 7, 7), _pt("b", 7, 7)) == pytest.approx(0.0)


def test_distance_3d_altitude_component():
    # Pure vertical separation: only altitude differs, so distance == |Δz|.
    result = geo.distance(_pt("a", 0, 0, 0.0), _pt("b", 0, 0, 5.0))
    assert isinstance(result, np.float64)
    assert result == pytest.approx(5.0)


def test_distance_3d_pythagorean_quadruple():
    # 3-4-12-13 Pythagorean quadruple: sqrt(3²+4²+12²) = sqrt(9+16+144) = 13.
    result = geo.distance(_pt("a", 0, 0, 0.0), _pt("b", 3, 4, 12.0))
    assert result == pytest.approx(13.0)


# ---------------------------------------------------------------------------
# horizontal unit vector (both modes)
# ---------------------------------------------------------------------------


def test_horizontal_unit_vector_azimuth_east():
    # Azimuth pi/2 is due East => unit vector (1, 0) in (easting, northing).
    ray = _ray("ry", "o", math.pi / 2, DirectionMode.AZIMUTH)
    vec = geo.horizontal_unit_vector(ray)
    assert vec.shape == (2,)
    assert vec.dtype == np.float64
    assert vec[0] == pytest.approx(1.0)
    assert vec[1] == pytest.approx(0.0)


def test_horizontal_unit_vector_angle_east():
    # Math angle 0 is due East => (cos 0, sin 0) = (1, 0).
    ray = _ray("ry", "o", 0.0, DirectionMode.ANGLE)
    vec = geo.horizontal_unit_vector(ray)
    assert vec[0] == pytest.approx(1.0)
    assert vec[1] == pytest.approx(0.0)


def test_horizontal_unit_vector_angle_north():
    # Math angle pi/2 is due North => (cos, sin) = (0, 1).
    ray = _ray("ry", "o", math.pi / 2, DirectionMode.ANGLE)
    vec = geo.horizontal_unit_vector(ray)
    assert vec[0] == pytest.approx(0.0)
    assert vec[1] == pytest.approx(1.0)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_horizontal_unit_vector_rejects_non_finite_direction(bad):
    # A corrupted (e.g. malformed-JSON) direction must fail loud here rather
    # than propagate a [nan, nan] vector that silently poisons callers. The
    # model now rejects a non-finite direction at construction, so bypass the
    # constructor to exercise the function's own defense-in-depth guard.
    ray = _ray("ry", "o", 0.0)
    ray.direction = bad
    with pytest.raises(ValueError, match="finite"):
        geo.horizontal_unit_vector(ray)


# ---------------------------------------------------------------------------
# signed area
# ---------------------------------------------------------------------------


def test_signed_area_ccw_is_positive():
    pts, poly = _unit_square()
    area = geo.signed_area(poly, pts)
    assert isinstance(area, np.float64)
    assert area == pytest.approx(4.0)  # 2x2 square


def test_signed_area_cw_is_negative():
    pts, poly = _unit_square()
    poly.point_ids = tuple(reversed(poly.point_ids))
    assert geo.signed_area(poly, pts) == pytest.approx(-4.0)


# ---------------------------------------------------------------------------
# convexity
# ---------------------------------------------------------------------------


def test_is_convex_true_for_square():
    pts, poly = _unit_square()
    assert geo.is_convex(poly, pts) is True


def test_is_convex_false_for_concave_arrow():
    # Classic concave "arrowhead": the notch vertex creates a reflex angle.
    pts = {
        "c0": _pt("c0", 0, 0),
        "c1": _pt("c1", 4, 0),
        "c2": _pt("c2", 2, 2),  # reflex notch pulled inward
        "c3": _pt("c3", 4, 4),
        "c4": _pt("c4", 0, 4),
    }
    poly = _poly("pg_c", ["c0", "c1", "c2", "c3", "c4"])
    assert geo.is_convex(poly, pts) is False


def test_is_convex_false_for_concave_with_duplicate_at_reflex_vertex():
    # A duplicated vertex at the reflex notch creates a zero-length edge that
    # straddles the reflex turn. Pairing turns by raw index would mask that
    # turn and wrongly report convex; compacting degenerate edges first keeps
    # the polygon correctly classified as concave.
    pts = {
        "c0": _pt("c0", 0, 0),
        "c1": _pt("c1", 4, 0),
        "c2": _pt("c2", 2, 2),  # reflex notch
        "c2b": _pt("c2b", 2, 2),  # exact duplicate of the notch vertex
        "c3": _pt("c3", 4, 4),
        "c4": _pt("c4", 0, 4),
    }
    poly = _poly("pg_cd", ["c0", "c1", "c2", "c2b", "c3", "c4"])
    assert geo.is_convex(poly, pts) is False


def test_is_convex_true_for_square_with_duplicate_vertex():
    # A redundant duplicated vertex on a convex polygon must not flip the
    # result to concave — the compaction drops the zero-length edge cleanly.
    pts = {
        "s0": _pt("s0", 0, 0),
        "s1": _pt("s1", 2, 0),
        "s1b": _pt("s1b", 2, 0),  # duplicate, mid-boundary
        "s2": _pt("s2", 2, 2),
        "s3": _pt("s3", 0, 2),
    }
    poly = _poly("pg_sd", ["s0", "s1", "s1b", "s2", "s3"])
    assert geo.is_convex(poly, pts) is True


def test_is_convex_false_for_cw_wound_concave():
    # Same arrowhead, but wound clockwise (reversed order). The sign of the
    # turns flips wholesale, yet a reflex vertex still produces a mixed sign,
    # so it must remain concave. Guards the CW branch the creation path can
    # transiently see before signed-area reversal.
    pts = {
        "c0": _pt("c0", 0, 0),
        "c1": _pt("c1", 4, 0),
        "c2": _pt("c2", 2, 2),  # reflex notch
        "c3": _pt("c3", 4, 4),
        "c4": _pt("c4", 0, 4),
    }
    poly = _poly("pg_c", list(reversed(["c0", "c1", "c2", "c3", "c4"])))
    assert geo.is_convex(poly, pts) is False


# ---------------------------------------------------------------------------
# convex hull
# ---------------------------------------------------------------------------


def test_convex_hull_drops_interior_point():
    pts, _ = _unit_square()
    pts["s4"] = _pt("s4", 1, 1)  # interior point
    poly = _poly("pg_h", ["s0", "s1", "s2", "s3", "s4"], name="myshape")

    hull = geo.convex_hull(poly, pts, "pg_999")

    assert isinstance(hull, Polygon)
    assert hull.id == "pg_999"
    assert hull.name == "myshape_convex_hull"
    assert hull.is_convex is True
    assert "s4" not in hull.point_ids
    assert set(hull.point_ids) == {"s0", "s1", "s2", "s3"}


def test_convex_hull_is_ccw():
    pts, _ = _unit_square()
    pts["s4"] = _pt("s4", 1, 1)
    poly = _poly("pg_h", ["s0", "s1", "s2", "s3", "s4"], name="shape")
    hull = geo.convex_hull(poly, pts, "pg_999")
    # CCW winding => positive signed area.
    assert geo.signed_area(hull, pts) > 0


def test_convex_hull_raises_on_collinear():
    # Three collinear points are degenerate for hull construction. Unlike the
    # intersection/distance helpers, convex_hull propagates QhullError.
    pts = {
        "k0": _pt("k0", 0, 0),
        "k1": _pt("k1", 1, 1),
        "k2": _pt("k2", 2, 2),
    }
    poly = _poly("pg_k", ["k0", "k1", "k2"])
    with pytest.raises(QhullError):
        geo.convex_hull(poly, pts, "pg_999")


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf], ids=["nan", "inf", "-inf"])
def test_convex_hull_non_finite_coord_raises(bad):
    # The 2-D ``convex_hull`` has the same up-front ``np.isfinite``
    # screen as ``convex_hull_3d`` so a poisoned vertex fails loud here with an
    # actionable message rather than surfacing as an opaque QHull error.
    # ``Point.__post_init__`` forbids non-finite coordinates, so the corrupt
    # vertex is supplied via a minimal stand-in exposing only the two attributes
    # ``_polygon_coords`` reads — the exact seam the guard exists to catch.
    pts = {
        "g0": _pt("g0", 0, 0),
        "g1": _pt("g1", 1, 0),
        "g2": _pt("g2", 1, 1),
        "g3": SimpleNamespace(easting=bad, northing=0.0),
    }
    poly = _poly("pg_g", ["g0", "g1", "g2", "g3"])
    with pytest.raises(ValueError, match=r"nan or ±inf"):
        geo.convex_hull(poly, pts, "pg_999")


# ---------------------------------------------------------------------------
# line-line intersection
# ---------------------------------------------------------------------------


def test_line_intersection_crossing():
    pts = {
        "a0": _pt("a0", 0, 0),
        "a1": _pt("a1", 2, 0),  # horizontal line y=0
        "b0": _pt("b0", 1, -1),
        "b1": _pt("b1", 1, 1),  # vertical line x=1
    }
    la = _line("ln_a", "a0", "a1")
    lb = _line("ln_b", "b0", "b1")
    result = geo.line_intersection(la, lb, pts)
    assert result is not None
    assert result[0] == pytest.approx(1.0)
    assert result[1] == pytest.approx(0.0)


def test_line_intersection_small_scale_not_falsely_parallel():
    # Genuinely perpendicular lines at sub-millimetre scale. The raw
    # (non-normalized) cross product is |d1||d2|·sin θ, so the tiny |d|
    # factors drag it below EPS_ANGLE and the lines were wrongly judged
    # parallel. Normalizing the directions first makes EPS_ANGLE a true
    # angular tolerance, so a real 90° crossing is always detected.
    s = 2e-5
    pts = {
        "a0": _pt("a0", 0, 0),
        "a1": _pt("a1", s, 0),  # horizontal
        "b0": _pt("b0", 0, -s),
        "b1": _pt("b1", 0, s),  # vertical
    }
    la = _line("ln_a", "a0", "a1")
    lb = _line("ln_b", "b0", "b1")
    result = geo.line_intersection(la, lb, pts)
    assert result is not None
    assert result[0] == pytest.approx(0.0)
    assert result[1] == pytest.approx(0.0)


def test_line_intersection_parallel_returns_none():
    pts = {
        "a0": _pt("a0", 0, 0),
        "a1": _pt("a1", 2, 0),  # y=0
        "b0": _pt("b0", 0, 1),
        "b1": _pt("b1", 2, 1),  # y=1, parallel
    }
    la = _line("ln_a", "a0", "a1")
    lb = _line("ln_b", "b0", "b1")
    assert geo.line_intersection(la, lb, pts) is None


def test_line_intersection_zero_length_line_returns_none():
    # One "line" has coincident defining points, so its direction is zero-length.
    # _unit returns None for it, _are_parallel treats it as parallel to
    # everything, and the function degrades to None rather than dividing by a
    # singular matrix.
    pts = {
        "a0": _pt("a0", 1, 1),
        "a1": _pt("a1", 1, 1),  # coincident => zero-length direction
        "b0": _pt("b0", 0, 0),
        "b1": _pt("b1", 2, 0),
    }
    la = _line("ln_a", "a0", "a1")
    lb = _line("ln_b", "b0", "b1")
    assert geo.line_intersection(la, lb, pts) is None


def test_line_intersection_collinear_returns_none():
    # Two lines on the same infinite line y=0 are collinear: no unique
    # intersection, so the parallel branch returns None.
    pts = {
        "a0": _pt("a0", 0, 0),
        "a1": _pt("a1", 2, 0),
        "b0": _pt("b0", 3, 0),
        "b1": _pt("b1", 5, 0),
    }
    la = _line("ln_a", "a0", "a1")
    lb = _line("ln_b", "b0", "b1")
    assert geo.line_intersection(la, lb, pts) is None


# ---------------------------------------------------------------------------
# line-polygon intersection
# ---------------------------------------------------------------------------


def test_line_polygon_intersections_ordered_along_line():
    pts, poly = _unit_square()
    # Horizontal line y=1 crossing the square left-to-right.
    pts["l0"] = _pt("l0", -1, 1)
    pts["l1"] = _pt("l1", 3, 1)
    line = _line("ln", "l0", "l1")

    result = geo.line_polygon_intersections(line, poly, pts)
    assert len(result) == 2
    # Ordered along the line direction (left to right): (0,1) then (2,1).
    assert result[0][0] == pytest.approx(0.0)
    assert result[0][1] == pytest.approx(1.0)
    assert result[1][0] == pytest.approx(2.0)
    assert result[1][1] == pytest.approx(1.0)


def test_line_polygon_no_intersection():
    pts, poly = _unit_square()
    pts["l0"] = _pt("l0", -1, 5)
    pts["l1"] = _pt("l1", 3, 5)  # y=5, well above the square
    line = _line("ln", "l0", "l1")
    assert not geo.line_polygon_intersections(line, poly, pts)


def test_line_polygon_through_vertices_dedups_to_two():
    # Diagonal through the square's opposite corners (0,0) and (2,2). Each
    # corner lies on two adjacent edges, so the raw crossings are 4; dedup
    # must collapse them to exactly the 2 corner points.
    pts, poly = _unit_square()
    pts["d0"] = _pt("d0", 0, 0)
    pts["d1"] = _pt("d1", 2, 2)
    line = _line("ln", "d0", "d1")

    result = geo.line_polygon_intersections(line, poly, pts)
    assert len(result) == 2
    # Ordered along the line (0,0) -> (2,2).
    assert result[0][0] == pytest.approx(0.0)
    assert result[0][1] == pytest.approx(0.0)
    assert result[1][0] == pytest.approx(2.0)
    assert result[1][1] == pytest.approx(2.0)


def test_line_polygon_collinear_with_edge_returns_overlap_endpoints():
    # Line collinear with the bottom edge y=0 of the square: the crossings are
    # that edge's endpoints (0,0) and (2,0).
    pts, poly = _unit_square()
    pts["e0"] = _pt("e0", -1, 0)
    pts["e1"] = _pt("e1", 3, 0)
    line = _line("ln", "e0", "e1")

    result = geo.line_polygon_intersections(line, poly, pts)
    coords = sorted((round(float(p[0]), 6), round(float(p[1]), 6)) for p in result)
    assert coords == [(0.0, 0.0), (2.0, 0.0)]


def test_line_polygon_intersections_non_convex_multiple_crossings():
    # A non-convex "W" polygon: a zig-zag bottom edge under a flat top. A
    # horizontal line y=2 crosses the two left/right walls plus all four
    # zig-zag legs, giving 6 ordered crossings — exercising the >2-crossing
    # path that a convex polygon can never produce.
    pts = {
        "w0": _pt("w0", 0, 0),
        "w1": _pt("w1", 2, 4),
        "w2": _pt("w2", 4, 0),
        "w3": _pt("w3", 6, 4),
        "w4": _pt("w4", 8, 0),
        "w5": _pt("w5", 8, 5),
        "w6": _pt("w6", 0, 5),
    }
    poly = _poly("pg_w", ["w0", "w1", "w2", "w3", "w4", "w5", "w6"])
    pts["l0"] = _pt("l0", -1, 2)
    pts["l1"] = _pt("l1", 9, 2)
    line = _line("ln", "l0", "l1")

    result = geo.line_polygon_intersections(line, poly, pts)
    eastings = [round(float(p[0]), 6) for p in result]
    assert all(round(float(p[1]), 6) == 2.0 for p in result)
    assert eastings == [0.0, 1.0, 3.0, 5.0, 7.0, 8.0]


def test_line_polygon_zero_length_line_returns_empty():
    # Coincident endpoints give a zero-length direction; the _unit/norm guard
    # short-circuits to an empty result rather than dividing by zero.
    pts, poly = _unit_square()
    pts["z0"] = _pt("z0", 1, 1)
    pts["z1"] = _pt("z1", 1, 1)
    line = _line("ln", "z0", "z1")
    assert not geo.line_polygon_intersections(line, poly, pts)


@pytest.mark.parametrize(
    ("ring", "moved", "through", "expected"),
    [
        ([(0, 0), (5, 2), (18, 16), (6, 20)], (28, 26), [(0, 0), (-6, 12)], [(0, 0)]),
        (
            [(0, 0), (30, 10), (25, 40), (-5, 30)],
            (45, 45),
            [(0, 0), (30, 10)],
            [(0, 0), (30, 10)],
        ),
        ([(0, 0), (5, 2), (18, 16), (6, 20)], (28, 26), [(-18, 12), (-72, 48)], [(0, 0)]),
        (
            [(0, 0), (30, 10), (25, 40), (-5, 30)],
            (45, 45),
            [(-2.1, -0.7), (0.3, 0.1)],
            [(0, 0), (30, 10)],
        ),
    ],
    # From afar the line misses the corners by a rounding error, so only the
    # tolerance finds them.
    ids=["touches-corner", "follows-edge", "touches-corner-from-afar", "follows-edge-from-afar"],
)
def test_line_polygon_crossings_ignore_unrelated_vertices(ring, moved, through, expected):
    origin = np.array([500_000.0, 4_500_000.0])
    for third in (ring[2], moved):
        coords = [*ring[:2], third, ring[3], *through]
        pts = {f"pt_{i:03d}": _pt(f"pt_{i:03d}", *(origin + c)) for i, c in enumerate(coords, 1)}
        polygon = _poly("pg_001", ["pt_001", "pt_002", "pt_003", "pt_004"])
        result = geo.line_polygon_intersections(_line("ln_001", "pt_005", "pt_006"), polygon, pts)
        assert np.array(result) - origin == pytest.approx(np.array(expected, float), abs=1e-6)


# ---------------------------------------------------------------------------
# polygon-polygon intersection
# ---------------------------------------------------------------------------


def test_intersection_crossings_dispatches_by_type():
    pts, square = _unit_square("a")
    for i, (east, north) in enumerate([(-1, 1), (3, 1), (1, -1), (1, 3), (0, 5), (2, 5)]):
        pts[f"l{i}"] = _pt(f"l{i}", east, north)
    for i, (east, north) in enumerate([(1, 1), (3, 1), (3, 3), (1, 3)]):
        pts[f"b{i}"] = _pt(f"b{i}", east, north)
    across, up, parallel = _line("ln", "l0", "l1"), _line("lu", "l2", "l3"), _line("lp", "l4", "l5")
    other = _poly("pg_b", ["b0", "b1", "b2", "b3"])

    def crossings(parent_a, parent_b):
        return [tuple(p) for p in geo.intersection_crossings(parent_a, parent_b, pts)]

    assert crossings(across, up) == [(1.0, 1.0)]
    assert not crossings(across, parallel)
    assert crossings(across, square) == crossings(square, across) == [(0.0, 1.0), (2.0, 1.0)]
    expected = [tuple(p) for p in geo.polygon_polygon_intersections(square, other, pts)]
    assert len(expected) == 2
    assert crossings(square, other) == expected


def test_intersection_crossings_rejects_other_types():
    pts, square = _unit_square()
    with pytest.raises(TypeError, match="Ray"):
        geo.intersection_crossings(_ray("ry", "s0", 0.0), square, pts)  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ([(0, 0), (10, 0)], [(1, 0), (11, 0)], [0, 1]),
        ([(0, 0), (4, 0)], [(3, 0), (100, 0)], [0, 1]),  # smallest total, not nearest first
        ([(0, 0), (10, 0)], [(9, 0)], [None, 0]),  # one crossing left
        ([(0, 0), (10, 0)], [(-20, 0), (-10, 0)], [0, 1]),  # equal totals: keep the order
        ([(0, 0), (10, 0)], [(10, 0), (19, 8)], [1, 0]),  # not the smallest sum of squares
        ([(0, 0), (10, 0)], [(10, 0), (19, 1.4)], [1, 0]),  # 0.3% apart is not a tie
        ([(0, 0), (10_000, 0)], [(10_000, 0), (19_000, 1_400)], [1, 0]),  # at any scale
        # The crossing at 0 goes and one at 30 comes. This looks the same as a slide
        # by 10, so every crossing moves along by one.
        ([(0, 0), (10, 0), (20, 0)], [(10, 0), (20, 0), (30, 0)], [0, 1, 2]),
        ([(5, 5)], [(5, 5)], [0]),  # nothing moved
        ([(0, 0)], [(50, 0), (1, 0)], [1]),  # an extra crossing is ignored
        ([(0, 0), (1, 1)], [], [None, None]),
        ([], [(1, 0)], []),
    ],
)
def test_match_crossings(old, new, expected):
    old_crossings = [np.array(p, float) for p in old]
    new_crossings = [np.array(p, float) for p in new]
    assert geo.match_crossings(old_crossings, new_crossings) == expected


def test_polygon_polygon_intersections():
    pts_a, poly_a = _unit_square("a")  # corners (0,0)-(2,2)
    pts_b = {
        "b0": _pt("b0", 1, 1),
        "b1": _pt("b1", 3, 1),
        "b2": _pt("b2", 3, 3),
        "b3": _pt("b3", 1, 3),
    }
    poly_b = _poly("pg_b", ["b0", "b1", "b2", "b3"])
    pts = {**pts_a, **pts_b}

    result = geo.polygon_polygon_intersections(poly_a, poly_b, pts)
    # The function already returns lexicographic (easting, northing) order;
    # assert against the result directly (no re-sort) so the ordering contract
    # is actually exercised.
    coords = [(round(float(p[0]), 6), round(float(p[1]), 6)) for p in result]
    assert coords == [(1.0, 2.0), (2.0, 1.0)]


def test_polygon_polygon_intersections_secondary_northing_sort():
    # A plus-sign overlap: a vertical bar and a horizontal bar cross at four
    # points that pair up on shared eastings — (1,1),(1,3) and (3,1),(3,3).
    # Lexicographic ordering must use the northing as the tie-breaker, which
    # the (1,2),(2,1) case in the test above never exercises.
    pts = {
        # vertical bar x in [1,3], y in [0,4]
        "v0": _pt("v0", 1, 0),
        "v1": _pt("v1", 3, 0),
        "v2": _pt("v2", 3, 4),
        "v3": _pt("v3", 1, 4),
        # horizontal bar x in [0,4], y in [1,3]
        "h0": _pt("h0", 0, 1),
        "h1": _pt("h1", 4, 1),
        "h2": _pt("h2", 4, 3),
        "h3": _pt("h3", 0, 3),
    }
    vert = _poly("pg_v", ["v0", "v1", "v2", "v3"])
    horiz = _poly("pg_h", ["h0", "h1", "h2", "h3"])

    result = geo.polygon_polygon_intersections(vert, horiz, pts)
    coords = [(round(float(p[0]), 6), round(float(p[1]), 6)) for p in result]
    assert coords == [(1.0, 1.0), (1.0, 3.0), (3.0, 1.0), (3.0, 3.0)]


def test_polygon_polygon_intersections_nested_returns_empty():
    # poly_b strictly inside poly_a with no boundary crossing => no points.
    pts_a, poly_a = _unit_square("a")  # (0,0)-(2,2)
    pts_b = {
        "b0": _pt("b0", 0.5, 0.5),
        "b1": _pt("b1", 1.5, 0.5),
        "b2": _pt("b2", 1.5, 1.5),
        "b3": _pt("b3", 0.5, 1.5),
    }
    poly_b = _poly("pg_b", ["b0", "b1", "b2", "b3"])
    pts = {**pts_a, **pts_b}
    assert not geo.polygon_polygon_intersections(poly_a, poly_b, pts)


def _utm_polygon(pid: str, corners: Sequence[tuple[float, float]]) -> tuple[dict, Polygon]:
    """Polygon at a UTM-sized offset, where a corner on a sloping edge gets rounded."""
    pts = {
        f"{pid}_{i}": _pt(f"{pid}_{i}", 500_000 + e, 4_500_000 + n)
        for i, (e, n) in enumerate(corners)
    }
    return pts, _poly(pid, list(pts))


@pytest.mark.parametrize("end_north", [-9.0, -3.7, 0.0, 1.3, 6.1, 9.9])
def test_polygon_polygon_corner_touching_a_sloping_edge(end_north):
    touch = (30, end_north * 0.3)
    pts_a, poly_a = _utm_polygon("a", [(0, 0), (100, end_north), (100, 60), (0, 60)])
    pts_b, poly_b = _utm_polygon("b", [touch, (10, -70), (50, -70)])
    for first, second in ((poly_a, poly_b), (poly_b, poly_a)):
        result = geo.polygon_polygon_intersections(first, second, {**pts_a, **pts_b})
        assert len(result) == 1
        assert result[0] - (500_000, 4_500_000) == pytest.approx(np.array(touch), abs=1e-6)


def test_polygon_polygon_shared_corners_are_not_doubled():
    # Both ends of the shared edge are vertices of both squares.
    pts_a, poly_a = _utm_polygon("a", [(0, 0), (10, 0), (10, 10), (0, 10)])
    pts_b, poly_b = _utm_polygon("b", [(10, 0), (20, 0), (20, 10), (10, 10)])
    result = geo.polygon_polygon_intersections(poly_a, poly_b, {**pts_a, **pts_b})
    assert np.array(result) - (500_000, 4_500_000) == pytest.approx(np.array([(10, 0), (10, 10)]))


def test_polygon_polygon_nearby_edges_that_do_not_cross():
    # One edge's bounding box overlaps the other's, and its ends lie on opposite sides
    # of the line through the other edge, but the edges themselves do not meet.
    pts_a, poly_a = _utm_polygon("a", [(0, 0), (10, 0), (10, 10)])
    pts_b, poly_b = _utm_polygon("b", [(2, 8), (4, 6), (3, 9)])
    pts = {**pts_a, **pts_b}
    assert not geo.polygon_polygon_intersections(poly_a, poly_b, pts)
    assert not geo.polygon_polygon_intersections(poly_b, poly_a, pts)


def test_polygon_polygon_shallow_touch_gives_one_crossing():
    # The edge also crosses the other one 5 mm from the corner that touches it. The
    # corner already stands for that crossing.
    coords_a = [(0, 0), (20_000, 0), (20_000, -50), (0, -50)]
    coords_b = [(50, -5e-7), (40, 10), (10_050, 1)]
    for ring_a in (coords_a, coords_a[::-1]):
        for ring_b in (coords_b, coords_b[::-1]):
            pts_a, poly_a = _utm_polygon("a", ring_a)
            pts_b, poly_b = _utm_polygon("b", ring_b)
            for first, second in ((poly_a, poly_b), (poly_b, poly_a)):
                result = geo.polygon_polygon_intersections(first, second, {**pts_a, **pts_b})
                assert len(result) == 1
                assert result[0] - (500_000, 4_500_000) == pytest.approx((50, 0), abs=1e-6)


@pytest.mark.parametrize(("gap", "count"), [(5e-7, 1), (1e-4, 0)])
def test_touching_tolerance(gap, count):
    # The corner of b is ``gap`` metres above the top edge of a, and above the line.
    pts_a, poly_a = _utm_polygon("a", [(0, 0), (100, 0), (100, 60), (0, 60)])
    pts_b, poly_b = _utm_polygon("b", [(30, 60 + gap), (50, 90), (10, 90)])
    pts = {**pts_a, **pts_b}
    assert len(geo.polygon_polygon_intersections(poly_a, poly_b, pts)) == count
    assert len(geo.polygon_polygon_intersections(poly_b, poly_a, pts)) == count
    assert len(geo.line_polygon_intersections(_line("ln", "a_3", "a_2"), poly_b, pts)) == count


@pytest.mark.parametrize("end_north", [-9.0, 1.3, 6.1, 33.3])
def test_polygon_polygon_partly_shared_edge_gives_its_ends(end_north):
    ends = [(30, end_north * 0.3), (70, end_north * 0.7)]
    pts_a, poly_a = _utm_polygon("a", [(0, 0), (100, end_north), (100, 60), (0, 60)])
    pts_b, poly_b = _utm_polygon("b", [ends[0], (30, -70), (70, -70), ends[1]])
    result = geo.polygon_polygon_intersections(poly_a, poly_b, {**pts_a, **pts_b})
    assert len(result) == 2
    assert np.array(result) - (500_000, 4_500_000) == pytest.approx(np.array(ends), abs=1e-6)


# ---------------------------------------------------------------------------
# ray-polygon distance
# ---------------------------------------------------------------------------


def test_ray_polygon_distance_hits():
    pts, poly = _unit_square()
    pts["o"] = _pt("o", -1, 1)
    ray = _ray("ry", "o", math.pi / 2)  # azimuth East => +easting
    result = geo.ray_polygon_distance(ray, poly, pts)
    assert result == pytest.approx(1.0)  # origin x=-1, first hit x=0


def test_ray_polygon_distance_misses_is_infinity():
    pts, poly = _unit_square()
    pts["o"] = _pt("o", -1, 1)
    ray = _ray("ry", "o", 3 * math.pi / 2)  # azimuth West => away from square
    assert math.isinf(geo.ray_polygon_distance(ray, poly, pts))


def test_ray_polygon_distance_origin_inside():
    # Origin at the square's center (1,1) firing East. The nearest forward exit
    # edge is x=2, so the distance is 1.0.
    pts, poly = _unit_square()
    pts["o"] = _pt("o", 1, 1)
    ray = _ray("ry", "o", math.pi / 2)  # azimuth East
    assert geo.ray_polygon_distance(ray, poly, pts) == pytest.approx(1.0)


def test_ray_polygon_distance_near_boundary_does_not_return_negative():
    # Origin a sub-tolerance step (EPS_DISTANCE/2) west of the left edge x=0,
    # firing West. The backward graze of the left edge lands in the snap zone
    # t in [-EPS_DISTANCE, 0), which must clamp to 0.0 — never a negative
    # distance — so the "distance or +inf" (non-negative) contract holds and a
    # caller's `d == inf` miss-check is never fooled by a small negative value.
    pts, poly = _unit_square()
    pts["o"] = _pt("o", -EPS_DISTANCE / 2, 1)
    ray = _ray("ry", "o", 3 * math.pi / 2)  # azimuth West
    d = geo.ray_polygon_distance(ray, poly, pts)
    assert d >= 0.0
    assert d == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# point-polygon distance
# ---------------------------------------------------------------------------


def test_point_polygon_distance_inside_is_zero():
    pts, poly = _unit_square()
    assert geo.point_polygon_distance(_pt("p", 1, 1), poly, pts) == pytest.approx(0.0)


def test_point_polygon_distance_outside():
    pts, poly = _unit_square()
    # Point at (3,1): nearest edge is x=2, distance 1.
    assert geo.point_polygon_distance(_pt("p", 3, 1), poly, pts) == pytest.approx(1.0)


def test_point_polygon_distance_on_boundary_is_zero():
    # Point exactly on the bottom edge (1,0). shapely.contains is False for a
    # boundary point, so the distance branch runs — and must still yield 0.
    pts, poly = _unit_square()
    assert geo.point_polygon_distance(_pt("p", 1, 0), poly, pts) == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# polygon-polygon distance
# ---------------------------------------------------------------------------


def test_polygon_polygon_distance_separated():
    pts_a, poly_a = _unit_square("a")  # (0,0)-(2,2)
    pts_b = {
        "b0": _pt("b0", 3, 0),
        "b1": _pt("b1", 5, 0),
        "b2": _pt("b2", 5, 2),
        "b3": _pt("b3", 3, 2),
    }
    poly_b = _poly("pg_b", ["b0", "b1", "b2", "b3"])
    pts = {**pts_a, **pts_b}
    assert geo.polygon_polygon_distance(poly_a, poly_b, pts) == pytest.approx(1.0)


def test_polygon_polygon_distance_nested_is_zero():
    # poly_b fully contained in poly_a (no boundary crossing). shapely.intersects
    # is True for containment, so the distance is 0 — not the min edge gap.
    pts_a, poly_a = _unit_square("a")  # (0,0)-(2,2)
    pts_b = {
        "b0": _pt("b0", 0.5, 0.5),
        "b1": _pt("b1", 1.5, 0.5),
        "b2": _pt("b2", 1.5, 1.5),
        "b3": _pt("b3", 0.5, 1.5),
    }
    poly_b = _poly("pg_b", ["b0", "b1", "b2", "b3"])
    pts = {**pts_a, **pts_b}
    assert geo.polygon_polygon_distance(poly_a, poly_b, pts) == pytest.approx(0.0)


def test_polygon_polygon_distance_touching_is_zero():
    pts_a, poly_a = _unit_square("a")  # (0,0)-(2,2)
    pts_b = {
        "b0": _pt("b0", 2, 0),
        "b1": _pt("b1", 4, 0),
        "b2": _pt("b2", 4, 2),
        "b3": _pt("b3", 2, 2),
    }
    poly_b = _poly("pg_b", ["b0", "b1", "b2", "b3"])  # shares edge x=2
    pts = {**pts_a, **pts_b}
    assert geo.polygon_polygon_distance(poly_a, poly_b, pts) == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# tangent direction
# ---------------------------------------------------------------------------


def test_tangent_direction_north_point():
    # Point due North of center: radius azimuth 0 => tangent azimuth pi/2.
    center = _pt("c", 0, 0)
    point = _pt("p", 0, 1)
    result = geo.tangent_direction(center, point)
    assert isinstance(result, np.float64)
    assert result == pytest.approx(math.pi / 2)


def test_tangent_direction_east_point():
    # Point due East: radius azimuth pi/2 => tangent azimuth pi.
    result = geo.tangent_direction(_pt("c", 0, 0), _pt("p", 1, 0))
    assert result == pytest.approx(math.pi)


def test_tangent_direction_normalizes_negative_wrap():
    # Point SW of center: radius azimuth atan2(-1,-1) = -3pi/4, +pi/2 = -pi/4,
    # which must normalize into [0, 2pi) as 7pi/4. Guards the negative wrap.
    result = geo.tangent_direction(_pt("c", 0, 0), _pt("p", -1, -1))
    assert result == pytest.approx(7 * math.pi / 4)
    assert 0.0 <= result < 2 * math.pi


def test_tangent_direction_rejects_coincident_zero_radius():
    # center == point is a zero-radius circle: the radius has no direction, so
    # the tangent is undefined and must fail loud rather than report pi/2.
    coincident = _pt("p", 5, 5)
    with pytest.raises(ValueError, match="zero-radius"):
        geo.tangent_direction(_pt("c", 5, 5), coincident)


def test_tangent_direction_coincidence_is_altitude_invariant():
    # The coincidence test is purely horizontal (hypot of Δe, Δn): two points
    # sharing (E, N) but differing in altitude have no horizontal separation
    # and thus no defined azimuth, so they must still raise "zero-radius"
    # rather than slip through on the altitude gap.
    center = _pt("c", 5, 5, 0.0)
    same_en_higher = _pt("p", 5, 5, 100.0)
    with pytest.raises(ValueError, match="zero-radius"):
        geo.tangent_direction(center, same_en_higher)


# ---------------------------------------------------------------------------
# vector endpoint
# ---------------------------------------------------------------------------


def test_vector_endpoint_east():
    # Azimuth East (pi/2), zero elevation: endpoint = (L, 0, 0); shape is (3,).
    end = geo.vector_endpoint(_pt("o", 0, 0), 5.0, math.pi / 2)
    assert end.shape == (3,)
    assert end[0] == pytest.approx(5.0)
    assert end[1] == pytest.approx(0.0)
    assert end[2] == pytest.approx(0.0)


def test_vector_endpoint_north():
    # Azimuth North (0), zero elevation: endpoint = (0, L, 0).
    end = geo.vector_endpoint(_pt("o", 0, 0), 5.0, 0.0)
    assert end.shape == (3,)
    assert end[0] == pytest.approx(0.0)
    assert end[1] == pytest.approx(5.0)
    assert end[2] == pytest.approx(0.0)


def test_vector_endpoint_off_axis_azimuth_pins_sin_cos_convention():
    # Off-axis azimuth pi/6 (30 deg): sin != cos, so the intentional sin/cos
    # swap (easting uses sin, northing uses cos) is detectable. The cardinal
    # cases above use values in {0, 1} where a swap is invisible; this pins the
    # convention so a future "correction" to (cos, sin) fails loud.
    end = geo.vector_endpoint(_pt("o", 0, 0), 10.0, math.pi / 6)
    assert end[0] == pytest.approx(10.0 * math.sin(math.pi / 6))  # 5.0
    assert end[1] == pytest.approx(10.0 * math.cos(math.pi / 6))  # ~8.66
    assert end[2] == pytest.approx(0.0)


def test_vector_endpoint_elevation_shortens_horizontal_reach():
    # At el=pi/4, horizontal reach = L*cos(pi/4) = L/sqrt(2);
    # vertical component = L*sin(pi/4) = L/sqrt(2). Azimuth East to keep the
    # horizontal component purely in easting so the formula is easy to check.
    length = 10.0
    el = math.pi / 4
    end = geo.vector_endpoint(_pt("o", 0, 0), length, math.pi / 2, el)
    assert end.shape == (3,)
    assert end[0] == pytest.approx(length * math.cos(el))  # ~7.071 (not 10)
    assert end[1] == pytest.approx(0.0)
    assert end[2] == pytest.approx(length * math.sin(el))  # ~7.071


def test_vector_endpoint_adds_origin_offset_including_altitude():
    # Endpoint is the origin plus the displacement; a non-zero origin (with a
    # non-zero altitude) must shift all three components. Azimuth East at
    # el=pi/6 so easting and altitude both pick up the offset.
    origin = _pt("o", 100.0, 200.0, 30.0)
    length, el = 10.0, math.pi / 6
    end = geo.vector_endpoint(origin, length, math.pi / 2, el)
    assert end[0] == pytest.approx(100.0 + length * math.cos(el))
    assert end[1] == pytest.approx(200.0)
    assert end[2] == pytest.approx(30.0 + length * math.sin(el))


def test_vector_endpoint_negative_elevation_points_down():
    # A negative elevation must drive Z below the origin (guards against an
    # ``abs(sin(el))`` regression that would flip downward vectors upward).
    length, el = 10.0, -math.pi / 6
    end = geo.vector_endpoint(_pt("o", 0, 0, 5.0), length, math.pi / 2, el)
    assert end[2] == pytest.approx(5.0 + length * math.sin(el))
    assert end[2] < 5.0


def test_vector_endpoint_propagates_nan_silently():
    # vector_endpoint carries no finiteness guard by design — non-finite
    # arguments propagate into nan/inf components without raising. Callers
    # from untrusted sources must validate before calling (see docstring).
    end = geo.vector_endpoint(_pt("o", 0, 0), float("nan"), 0.0)
    assert any(math.isnan(v) for v in end)


def test_vector_endpoint_straight_up():
    # At elevation = π/2: cos(el)=0 so no horizontal movement, sin(el)=1 so
    # the full length goes into the Z component. Guards a future sin/cos
    # transposition in the formula.
    end = geo.vector_endpoint(_pt("o", 100.0, 200.0, 30.0), 10.0, math.pi / 2, math.pi / 2)
    assert end[0] == pytest.approx(100.0)
    assert end[1] == pytest.approx(200.0)
    assert end[2] == pytest.approx(40.0)


def test_horizontal_unit_vector_azimuth_north():
    # Azimuth 0.0 is due North. azimuth_to_angle should yield π/2, so the unit
    # vector should be (easting=0.0, northing=1.0). The existing tests cover East
    # via azimuth and North via angle, but not North via azimuth.
    ray = _ray("ry", "o", 0.0, DirectionMode.AZIMUTH)
    vec = geo.horizontal_unit_vector(ray)
    assert vec[0] == pytest.approx(0.0)
    assert vec[1] == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# elevation angle
# ---------------------------------------------------------------------------


def test_elevation_horizontal_is_zero():
    # Two points at the same altitude: the elevation angle is 0 regardless of
    # horizontal separation.
    assert geo.elevation(_pt("a", 0, 0, 5.0), _pt("b", 30, 40, 5.0)) == pytest.approx(0.0)


def test_elevation_straight_up_is_half_pi():
    # Purely vertical, upward separation: elevation is +π/2.
    assert geo.elevation(_pt("a", 7, 7, 0.0), _pt("b", 7, 7, 12.0)) == pytest.approx(math.pi / 2)


def test_elevation_straight_down_is_negative_half_pi():
    # Purely vertical, downward separation: elevation is -π/2.
    assert geo.elevation(_pt("a", 7, 7, 12.0), _pt("b", 7, 7, 0.0)) == pytest.approx(-math.pi / 2)


def test_elevation_forty_five_degrees():
    # Δz equal to the horizontal reach gives a 45° (π/4) elevation. 3-4-5 in the
    # horizontal plane (reach 5) with Δz = 5.
    assert geo.elevation(_pt("a", 0, 0, 0.0), _pt("b", 3, 4, 5.0)) == pytest.approx(math.pi / 4)


def test_elevation_coincident_points_is_zero():
    # No separation at all: atan2(0, 0) is 0.0, not NaN.
    assert geo.elevation(_pt("a", 9, 9, 9.0), _pt("b", 9, 9, 9.0)) == pytest.approx(0.0)


def test_elevation_is_order_antisymmetric():
    # Swapping the endpoints negates the elevation.
    a, b = _pt("a", 0, 0, 0.0), _pt("b", 10, 0, 6.0)
    assert geo.elevation(a, b) == pytest.approx(-geo.elevation(b, a))


# ---------------------------------------------------------------------------
# three-point azimuth & elevation (angle at vertex B)
# ---------------------------------------------------------------------------


def test_three_point_azimuth_north_to_east_is_half_pi():
    # Vertex B at origin; arm B→A points North, arm B→C points East. The
    # directed horizontal turn from BA to BC is +π/2. Both arms are horizontal,
    # so elevation is 0.
    b = _pt("b", 0, 0, 0.0)
    a = _pt("a", 0, 10, 0.0)  # due North of B
    c = _pt("c", 10, 0, 0.0)  # due East of B
    az, el = geo.three_point_azimuth_elevation(a, b, c)
    assert az == pytest.approx(math.pi / 2)
    assert el == pytest.approx(0.0)


def test_three_point_azimuth_ignores_altitude():
    # Azimuth is purely horizontal: lifting C straight up must not change the
    # azimuth (still North→East = π/2), only the elevation.
    b = _pt("b", 0, 0, 0.0)
    a = _pt("a", 0, 10, 0.0)
    c = _pt("c", 10, 0, 100.0)
    az, _el = geo.three_point_azimuth_elevation(a, b, c)
    assert az == pytest.approx(math.pi / 2)


def test_three_point_elevation_is_arm_difference():
    # Arm B→A is horizontal (elev 0); arm B→C rises at 45° (Δz == reach). The
    # reported elevation is elev(BC) − elev(BA) = π/4 − 0.
    b = _pt("b", 0, 0, 0.0)
    a = _pt("a", 10, 0, 0.0)
    c = _pt("c", 5, 0, 5.0)  # East 5, up 5 → 45° elevation
    _az, el = geo.three_point_azimuth_elevation(a, b, c)
    assert el == pytest.approx(math.pi / 4)


def test_three_point_reversed_order_is_explementary_and_negated():
    # Reversing the ordered triple gives the explementary azimuth (2π − az) and
    # the negated elevation. Neutral local names (first/vertex/last) keep the
    # reversed call from tripping pylint's arguments-out-of-order heuristic.
    first = _pt("a", 0, 10, 0.0)
    vertex = _pt("b", 0, 0, 0.0)
    last = _pt("c", 10, 0, 8.0)
    az, el = geo.three_point_azimuth_elevation(first, vertex, last)
    az_rev, el_rev = geo.three_point_azimuth_elevation(last, vertex, first)
    assert az is not None
    assert az_rev == pytest.approx(2 * math.pi - az)
    assert el_rev == pytest.approx(-el)


def test_three_point_azimuth_none_for_vertical_arm():
    # Arm B→C is purely vertical (no horizontal extent): the azimuth is
    # undefined and returned as None, but the elevation is still computed
    # (straight up = +π/2 for the BC arm, BA arm horizontal).
    b = _pt("b", 0, 0, 0.0)
    a = _pt("a", 10, 0, 0.0)
    c = _pt("c", 0, 0, 5.0)  # directly above B
    az, el = geo.three_point_azimuth_elevation(a, b, c)
    assert az is None
    assert el == pytest.approx(math.pi / 2)


def test_three_point_azimuth_none_for_vertical_first_arm():
    # The mirror of the previous case: arm B→A is purely vertical while arm B→C
    # is horizontal. The azimuth ``None`` guard is ``hypot(ba) < EPS or
    # hypot(bc) < EPS``; here only the left operand fires, so this exercises the
    # ba-vertical-alone trigger. The elevation el(BC) − el(BA) is 0 − π/2 = −π/2.
    b = _pt("b", 0, 0, 0.0)
    a = _pt("a", 0, 0, 5.0)  # directly above B
    c = _pt("c", 10, 0, 0.0)  # horizontal from B
    az, el = geo.three_point_azimuth_elevation(a, b, c)
    assert az is None
    assert el == pytest.approx(-math.pi / 2)


def test_three_point_raises_on_zero_length_arm():
    # An arm of zero 3-D length (A coincident with vertex B) leaves the angle
    # undefined and must raise.
    b = _pt("b", 5, 5, 5.0)
    a = _pt("a", 5, 5, 5.0)  # coincident with B
    c = _pt("c", 10, 5, 5.0)
    with pytest.raises(ValueError, match="arm BA"):
        geo.three_point_azimuth_elevation(a, b, c)


def test_three_point_raises_when_last_arm_zero_length():
    # The other half of the zero-length guard: C coincident with vertex B
    # exercises the ``distance(c, b)`` branch of the ``or`` condition. A is well
    # separated so only the BC arm is degenerate.
    b = _pt("b", 5, 5, 5.0)
    a = _pt("a", 10, 5, 5.0)
    c = _pt("c", 5, 5, 5.0)  # coincident with B
    with pytest.raises(ValueError, match="arm BC"):
        geo.three_point_azimuth_elevation(a, b, c)


def test_three_point_elevation_near_pi_when_arms_point_opposite_vertically():
    # Arm B→A plunges almost straight down, arm B→C climbs almost straight up,
    # each keeping a tiny horizontal reach so the azimuth stays defined. The
    # elevation el(BC) − el(BA) approaches +π, exercising the upper end of the
    # [-π, π] range the π/4 case never reaches.
    b = _pt("b", 0, 0, 0.0)
    a = _pt("a", 1, 0, -1000.0)  # reach 1 East, 1000 down
    c = _pt("c", 1, 0, 1000.0)  # reach 1 East, 1000 up
    az, el = geo.three_point_azimuth_elevation(a, b, c)
    # Both arms share the same horizontal bearing (due East), so the turn is 0.
    assert az == pytest.approx(0.0)
    expected = math.atan2(1000.0, 1.0) - math.atan2(-1000.0, 1.0)
    assert el == pytest.approx(expected)
    assert expected == pytest.approx(math.pi, abs=2e-3)


def test_three_point_both_arms_vertical_none_azimuth_and_negative_pi_elevation():
    # Both arms purely vertical (horizontal length < EPS): the undefined branch
    # fires only when BOTH hypots are below EPS, so the azimuth is None. With A
    # straight up (el +π/2) and C straight down (el −π/2), the elevation
    # el(BC) − el(BA) is exactly −π — the lower end of the [-π, π] range.
    b = _pt("b", 0, 0, 0.0)
    a = _pt("a", 0, 0, 10.0)  # directly above B
    c = _pt("c", 0, 0, -10.0)  # directly below B
    az, el = geo.three_point_azimuth_elevation(a, b, c)
    assert az is None
    assert el == pytest.approx(-math.pi)


def test_three_point_azimuth_wraps_negative_raw_difference():
    # When the raw az_BC − az_BA is negative it must wrap into [0, 2π). Arm B→A
    # points East (bearing π/2), arm B→C points North (bearing 0), so the raw
    # difference is 0 − π/2 = −π/2, which normalises to 3π/2.
    b = _pt("b", 0, 0, 0.0)
    a = _pt("a", 10, 0, 0.0)  # due East of B
    c = _pt("c", 0, 10, 0.0)  # due North of B
    az, el = geo.three_point_azimuth_elevation(a, b, c)
    assert az == pytest.approx(3 * math.pi / 2)
    assert el == pytest.approx(0.0)


def test_three_point_tiny_horizontal_extent_still_defines_azimuth():
    # The azimuth ``None`` guard fires only when the horizontal reach is
    # strictly below EPS_DISTANCE. Here each arm keeps a tiny-but-nonzero
    # horizontal reach (10·EPS_DISTANCE) atop a large altitude component, so the
    # 3-D arm clears the zero-length guard and the horizontal hypot
    # (10·EPS ≥ EPS) keeps the azimuth defined. Arm B→A reaches tiny-East
    # (bearing π/2), arm B→C reaches tiny-North (bearing 0), so the raw turn is
    # 0 − π/2 = −π/2, normalising to 3π/2 — defined, not None.
    b = _pt("b", 0, 0, 0.0)
    a = _pt("a", 10 * EPS_DISTANCE, 0, 1000.0)  # tiny-East, far up
    c = _pt("c", 0, 10 * EPS_DISTANCE, 1000.0)  # tiny-North, far up
    az, _el = geo.three_point_azimuth_elevation(a, b, c)
    assert az is not None
    assert az == pytest.approx(3 * math.pi / 2)


def test_three_point_both_arms_vertical_positive_pi_elevation():
    # Symmetric counterpart of the −π case: both arms purely vertical (horizontal
    # length < EPS), so the azimuth is None. With A directly BELOW B (el −π/2)
    # and C directly ABOVE B (el +π/2), the elevation el(BC) − el(BA) is
    # +π/2 − (−π/2) = +π exactly — the upper end of the [-π, π] range.
    b = _pt("b", 0, 0, 0.0)
    a = _pt("a", 0, 0, -10.0)  # directly below B
    c = _pt("c", 0, 0, 10.0)  # directly above B
    az, el = geo.three_point_azimuth_elevation(a, b, c)
    assert az is None
    assert el == pytest.approx(math.pi)


# ---------------------------------------------------------------------------
# 3-D builders (issue #60)
# ---------------------------------------------------------------------------


def _cyl(
    axis_mode: Literal["vertical", "inclined"],
    az: float = 0.0,
    el: float = math.pi / 2,
    radius: float = 2.0,
    height: float = 5.0,
) -> Cylinder:
    return Cylinder(
        id="cy_001",
        name="cyl",
        alpha=1.0,
        visibility=True,
        base_center_id="pt_c",
        radius=radius,
        height=height,
        axis_mode=axis_mode,
        axis_azimuth=az,
        axis_elevation=el,
        direction_mode=DirectionMode.AZIMUTH,
        direction_units=DirectionUnits.RADIANS,
        line_color="#000000",
        fill_color="#cccccc",
    )


def _solid(layers: tuple[str, ...]) -> Solid:
    return Solid(
        id="so_001",
        name="solid",
        alpha=1.0,
        visibility=True,
        layers=layers,
        line_color="#000000",
        fill_color="#cccccc",
    )


def _unit_cube():
    """Return (solid, objects, points) for a unit cube via two square layers."""
    return _stack(_square(0.0), _square(1.0))


def _tetra(height: float = 3.0):
    """Return (solid, objects, points) for a triangular-base pyramid."""
    pts = {
        "pb0": _pt("pb0", 0, 0, 0.0),
        "pb1": _pt("pb1", 1, 0, 0.0),
        "pb2": _pt("pb2", 0, 1, 0.0),
        "pt_apex": _pt("pt_apex", 0, 0, height),
    }
    base = _poly("pg_base", ("pb0", "pb1", "pb2"))
    solid = _solid(("pg_base", "pt_apex"))
    objects = {"pg_base": base}
    return solid, objects, pts


def _wuttke_volume(solid, objects, points) -> float:
    """Wuttke (2021) Eq. 22 cross-check: (1/3) Σ Ar(face)·r_perp.

    This checks the volume *accumulation* by a second formula. It reads the same
    ``solid_faces`` B-rep, so it cannot detect a wrong shell; that is what the
    closed-form volumes and :func:`_assert_closed_outward_shell` are for.
    """
    total = 0.0
    for face in geo.solid_faces(solid, objects, points):
        area_vec = geo._face_area_vector(face)  # pylint: disable=protected-access
        area = float(np.linalg.norm(area_vec))
        if area == 0.0:
            continue
        nhat = area_vec / area
        total += area * float(np.dot(face[0], nhat)) / 3.0
    return abs(total)


def _assert_closed_outward_shell(solid, objects, points) -> None:
    """Assert the B-rep is watertight, consistently wound and faces outward.

    Every directed edge must be matched by its reverse in a neighbouring face,
    and the signed volume (not its magnitude) must be positive.
    """
    faces = geo.solid_faces(solid, objects, points)
    assert all(len(face) >= 3 for face in faces)
    edges = Counter(
        (tuple(face[i]), tuple(face[(i + 1) % len(face)]))
        for face in faces
        for i in range(len(face))
    )
    assert all(edges[(b, a)] == count for (a, b), count in edges.items())
    ref = faces[0][0]
    signed = sum(
        float(np.dot(face[0] - ref, np.cross(face[i] - ref, face[i + 1] - ref))) / 6.0
        for face in faces
        for i in range(1, len(face) - 1)
    )
    assert signed > 0.0


def _stack(*rings):
    """Return (solid, objects, points) for polygon layers given as coordinate rings."""
    pts, objects = {}, {}
    for k, ring in enumerate(rings):
        ids = [f"r{k}v{i}" for i in range(len(ring))]
        pts.update({pid: _pt(pid, *xyz) for pid, xyz in zip(ids, ring)})
        objects[f"pg_{k}"] = _poly(f"pg_{k}", ids)
    return _solid(tuple(objects)), objects, pts


def _square(z: float, size: float = 1.0) -> list[tuple[float, float, float]]:
    return [(0, 0, z), (size, 0, z), (size, size, z), (0, size, z)]


# ---------------------------------------------------------------------------
# Ball geometry
# ---------------------------------------------------------------------------


def test_ball_volume():
    assert geo.ball_volume(2.0) == pytest.approx(4.0 / 3.0 * math.pi * 8.0)


def test_ball_surface_area():
    assert geo.ball_surface_area(3.0) == pytest.approx(4.0 * math.pi * 9.0)


def test_ball_cross_section_radius_through_center():
    assert geo.ball_cross_section_radius(5.0, 0.0) == pytest.approx(5.0)


def test_ball_cross_section_radius_offset():
    assert geo.ball_cross_section_radius(5.0, 3.0) == pytest.approx(4.0)


def test_ball_cross_section_radius_tangent_plane():
    assert geo.ball_cross_section_radius(5.0, 5.0) == pytest.approx(0.0)


def test_ball_cross_section_radius_outside_returns_none():
    assert geo.ball_cross_section_radius(5.0, 6.0) is None
    assert geo.ball_cross_section_radius(5.0, -6.0) is None


@pytest.mark.parametrize(
    "bad", [-1.0, math.nan, math.inf, -math.inf], ids=["neg", "nan", "inf", "-inf"]
)
def test_ball_cross_section_radius_rejects_bad_radius(bad):
    # Without the entry guard a negative radius makes ``abs(distance) > ball_radius``
    # always true and the function silently returns ``None``, masking the corrupt
    # input. The guard raises instead — matching the other ball/cylinder measures.
    with pytest.raises(ValueError, match="Radius"):
        geo.ball_cross_section_radius(bad, 0.0)


def test_ball_cross_section_radius_zero_radius_only_meets_at_center():
    # Radius exactly 0 is permitted (a degenerate point ball): the plane meets it
    # only at distance 0, where the cross-section radius is 0.0; any offset misses.
    assert geo.ball_cross_section_radius(0.0, 0.0) == pytest.approx(0.0)
    assert geo.ball_cross_section_radius(0.0, 1.0) is None


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf], ids=["nan", "inf", "-inf"])
def test_ball_cross_section_radius_rejects_non_finite_distance(bad):
    # A non-finite ``distance_to_plane`` must fail loud. ``nan`` makes the miss
    # guard ``abs(distance) > ball_radius`` evaluate False, so the function would
    # otherwise return ``sqrt(r² − nan) = nan`` and corrupt the
    # ``None``-means-"plane misses ball" contract; ``±inf`` is non-physical for a
    # signed plane distance. The guard rejects all three with a clear message.
    with pytest.raises(ValueError, match="distance_to_plane must be finite"):
        geo.ball_cross_section_radius(5.0, bad)


def test_ball_tangent_direction_azimuth():
    center = _pt("c", 0, 0, 0.0)
    assert geo.ball_tangent_direction(center, _pt("n", 0, 1, 0.0)) == pytest.approx(0.0)
    assert geo.ball_tangent_direction(center, _pt("e", 1, 0, 0.0)) == pytest.approx(math.pi / 2)


def test_ball_tangent_direction_ignores_surface_point_altitude():
    # The returned bearing is the *horizontal* azimuth of the radius and must not
    # depend on the surface point's altitude. A north-and-up surface point yields
    # the same azimuth (0) as a flat one; an east-and-up point yields π/2.
    center = _pt("c", 0, 0, 0.0)
    assert geo.ball_tangent_direction(center, _pt("nu", 0, 1, 7.0)) == pytest.approx(0.0)
    assert geo.ball_tangent_direction(center, _pt("eu", 1, 0, 7.0)) == pytest.approx(math.pi / 2)


# ---------------------------------------------------------------------------
# Cylinder geometry
# ---------------------------------------------------------------------------


def test_cylinder_volume():
    assert geo.cylinder_volume(2.0, 5.0) == pytest.approx(math.pi * 4.0 * 5.0)


def test_cylinder_lateral_surface_area():
    assert geo.cylinder_lateral_surface_area(2.0, 5.0) == pytest.approx(2.0 * math.pi * 2.0 * 5.0)


def test_cylinder_total_surface_area():
    expected = 2.0 * math.pi * 2.0 * 5.0 + 2.0 * math.pi * 4.0
    assert geo.cylinder_total_surface_area(2.0, 5.0) == pytest.approx(expected)


def test_cylinder_axis_vector_vertical():
    assert np.allclose(geo.cylinder_axis_vector(_cyl("vertical")), [0.0, 0.0, 1.0])


def test_cylinder_axis_vector_inclined():
    cyl = _cyl("inclined", az=math.pi / 2, el=math.pi / 4)
    inv_sqrt2 = 1.0 / math.sqrt(2.0)
    assert np.allclose(geo.cylinder_axis_vector(cyl), [inv_sqrt2, 0.0, inv_sqrt2])


def test_cylinder_axis_vector_inclined_pins_sin_cos_swap():
    # az=π/6 gives sin(az)=0.5 ≠ cos(az)=√3/2, both nonzero, so this pins which
    # trig term maps to which axis (domain invariant #7's sin/cos swap): easting
    # is the SIN term, northing the COS term — a case az=π/2 cannot distinguish.
    cyl = _cyl("inclined", az=math.pi / 6, el=math.pi / 6)
    cos_el = math.cos(math.pi / 6)
    expected = [0.5 * cos_el, (math.sqrt(3.0) / 2.0) * cos_el, 0.5]
    assert np.allclose(geo.cylinder_axis_vector(cyl), expected)


def test_cylinder_cross_section_circle():
    cs = geo.cylinder_cross_section(_cyl("vertical"), np.array([0.0, 0.0, 1.0]))
    assert isinstance(cs, geo.CircleSection)
    assert cs.radius == pytest.approx(2.0)


def test_cylinder_cross_section_rectangle():
    cs = geo.cylinder_cross_section(_cyl("vertical"), np.array([1.0, 0.0, 0.0]))
    assert isinstance(cs, geo.RectangleSection)
    assert (cs.width, cs.height) == pytest.approx((4.0, 5.0))


def test_cylinder_cross_section_ellipse():
    # cos θ = 5/13, so semi_major = 2 · 13/5. Not a 45° cut, where r / sin θ would
    # give the same size; and longer than the cylinder's height, which must not cap it.
    cs = geo.cylinder_cross_section(_cyl("vertical"), np.array([12.0, 0.0, 5.0]))
    assert isinstance(cs, geo.EllipseSection)
    assert (cs.semi_major, cs.semi_minor) == pytest.approx((5.2, 2.0))


def test_cylinder_cross_section_zero_normal_raises():
    with pytest.raises(ValueError, match="zero length"):
        geo.cylinder_cross_section(_cyl("vertical"), np.array([0.0, 0.0, 0.0]))


@pytest.mark.parametrize(
    ("normal", "expected"),
    [
        ((0.0, 0.0, -3.0), geo.CircleSection),
        ((1.0, 0.0, -1.0), geo.EllipseSection),
        ((-1.0, 0.0, 0.0), geo.RectangleSection),
        ((0.0, 0.0, 1e200), geo.CircleSection),
        ((0.0, 0.0, 1e-200), geo.CircleSection),
    ],
    ids=["circle", "ellipse", "rectangle", "huge", "tiny"],
)
def test_cylinder_cross_section_ignores_normal_sign_and_length(normal, expected):
    # A plane has two opposite normals; both describe the same cut.
    cyl = _cyl("vertical")
    cs = geo.cylinder_cross_section(cyl, np.array(normal))
    assert isinstance(cs, expected)
    assert cs == geo.cylinder_cross_section(cyl, -np.array(normal))


@pytest.mark.parametrize(
    ("tilt", "expected"),
    [(4.0e-5, geo.CircleSection), (5.0e-5, geo.EllipseSection)],
    ids=["inside", "outside"],
)
def test_cylinder_cross_section_circle_threshold(tilt, expected):
    # 1 - cos(tilt) ≈ tilt²/2 crosses EPS_ANGLE = 1e-9 at tilt ≈ 4.47e-5.
    normal = np.array([math.sin(tilt), 0.0, math.cos(tilt)])
    assert isinstance(geo.cylinder_cross_section(_cyl("vertical"), normal), expected)


@pytest.mark.parametrize(
    ("off", "expected"),
    [(5.0e-10, geo.RectangleSection), (2.0e-9, geo.EllipseSection)],
    ids=["inside", "outside"],
)
def test_cylinder_cross_section_rectangle_threshold(off, expected):
    # cos θ = sin(off) ≈ off crosses EPS_ANGLE = 1e-9.
    normal = np.array([math.cos(off), 0.0, math.sin(off)])
    assert isinstance(geo.cylinder_cross_section(_cyl("vertical"), normal), expected)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf], ids=["nan", "inf", "-inf"])
def test_cylinder_cross_section_non_finite_normal_raises(bad):
    # Without the up-front screen cos θ is nan, both threshold tests are False, and
    # the cut falls through to the ellipse branch with a misleading message.
    normal = np.array([bad, 0.0, 1.0], dtype=np.float64)
    with pytest.raises(ValueError, match=r"nan or ±inf"):
        geo.cylinder_cross_section(_cyl("vertical"), normal)


# ---------------------------------------------------------------------------
# Solid volume / centroid / area (Mirtich 1996)
# ---------------------------------------------------------------------------


def test_solid_volume_unit_cube():
    solid, objects, pts = _unit_cube()
    volume, centroid = geo.solid_volume_centroid(solid, objects, pts)
    assert volume == pytest.approx(1.0)
    assert np.allclose(centroid, [0.5, 0.5, 0.5])


def test_solid_volume_cube_matches_wuttke():
    solid, objects, pts = _unit_cube()
    volume, _ = geo.solid_volume_centroid(solid, objects, pts)
    assert volume == pytest.approx(_wuttke_volume(solid, objects, pts))


def test_solid_volume_tetra_matches_wuttke():
    solid, objects, pts = _tetra(height=2.0)
    volume, _ = geo.solid_volume_centroid(solid, objects, pts)
    assert volume == pytest.approx(_wuttke_volume(solid, objects, pts))


def test_solid_total_surface_area_unit_cube():
    solid, objects, pts = _unit_cube()
    assert geo.solid_total_surface_area(solid, objects, pts) == pytest.approx(6.0)


def test_solid_lateral_surface_area_unit_cube():
    solid, objects, pts = _unit_cube()
    assert geo.solid_lateral_surface_area(solid, objects, pts) == pytest.approx(4.0)


@pytest.mark.parametrize("layers", [("pg_b", "pg_t"), ("pg_t", "pg_b")], ids=["4-3", "3-4"])
@pytest.mark.parametrize(
    "func",
    [
        geo.solid_volume_centroid,
        geo.solid_lateral_surface_area,
        geo.solid_total_surface_area,
    ],
    ids=["volume_centroid", "lateral_area", "total_area"],
)
def test_solid_lateral_band_differing_vertex_counts_raises(func, layers):
    # A 4-vertex square next to a 3-vertex triangle has no defined vertex
    # correspondence. All three measures reach that check, so each must raise.
    pts = {
        "pb0": _pt("pb0", 0, 0, 0.0),
        "pb1": _pt("pb1", 2, 0, 0.0),
        "pb2": _pt("pb2", 2, 2, 0.0),
        "pb3": _pt("pb3", 0, 2, 0.0),
        "pt0": _pt("pt0", 0, 0, 1.0),
        "pt1": _pt("pt1", 1, 0, 1.0),
        "pt2": _pt("pt2", 0, 1, 1.0),
    }
    objects = {
        "pg_b": _poly("pg_b", ("pb0", "pb1", "pb2", "pb3")),
        "pg_t": _poly("pg_t", ("pt0", "pt1", "pt2")),
    }
    with pytest.raises(ValueError, match="differing vertex counts"):
        func(_solid(layers), objects, pts)


def _frustum():
    """Return (solid, objects, points) for a truncated square pyramid (frustum).

    Two *differently sized* squares are stacked with equal vertex counts and
    positional correspondence (``low[i]`` over ``up[i]``): a 2×2 bottom centred
    on the origin at ``z=0`` and a 1×1 top centred on the origin at ``z=1``. The
    existing quad-band fixtures (``_unit_cube``) use two identical footprints, so
    their slanted quads degenerate to vertical rectangles; a frustum forces the
    genuinely *slanted* quad builder to run over non-congruent rings.

    Closed-form volume
    ------------------
    A frustum of height ``h`` between parallel areas ``A₁`` (bottom) and ``A₂``
    (top) has volume ``h/3·(A₁ + A₂ + √(A₁·A₂))``. Here ``A₁ = 4``, ``A₂ = 1``,
    ``h = 1`` → ``1/3·(4 + 1 + 2) = 7/3``.
    """
    pts = {
        "pb0": _pt("pb0", -1, -1, 0.0),
        "pb1": _pt("pb1", 1, -1, 0.0),
        "pb2": _pt("pb2", 1, 1, 0.0),
        "pb3": _pt("pb3", -1, 1, 0.0),
        "pt0": _pt("pt0", -0.5, -0.5, 1.0),
        "pt1": _pt("pt1", 0.5, -0.5, 1.0),
        "pt2": _pt("pt2", 0.5, 0.5, 1.0),
        "pt3": _pt("pt3", -0.5, 0.5, 1.0),
    }
    bottom = _poly("pg_b", ("pb0", "pb1", "pb2", "pb3"))
    top = _poly("pg_t", ("pt0", "pt1", "pt2", "pt3"))
    solid = _solid(("pg_b", "pg_t"))
    objects = {"pg_b": bottom, "pg_t": top}
    return solid, objects, pts


@pytest.mark.parametrize("start", range(4))
def test_solid_measures_do_not_depend_on_ring_start_vertex(start):
    # The same top square listed from any starting vertex is the same frustum.
    _, objects, pts = _frustum()
    ids = ("pt0", "pt1", "pt2", "pt3")
    objects = {**objects, "pg_t": _poly("pg_t", ids[start:] + ids[:start])}
    solid = _solid(("pg_b", "pg_t"))
    volume, centroid = geo.solid_volume_centroid(solid, objects, pts)
    assert volume == pytest.approx(7.0 / 3.0)
    # Frustum centroid height: h/4 · (A1 + 2√(A1·A2) + 3·A2) / (A1 + √(A1·A2) + A2)
    assert centroid == pytest.approx([0.0, 0.0, (4.0 + 4.0 + 3.0) / (4.0 * 7.0)])
    # Slant height √(1² + 0.5²); four trapezoids of mean width 1.5.
    assert geo.solid_lateral_surface_area(solid, objects, pts) == pytest.approx(
        4.0 * 1.5 * math.sqrt(1.25)
    )
    _assert_closed_outward_shell(solid, objects, pts)


@pytest.mark.parametrize("clockwise", [(0,), (1,), (2,), (0, 2), (0, 1, 2)])
def test_solid_normalises_clockwise_layers(clockwise):
    # Stored polygons are counter-clockwise, but one that is not must not flip a
    # cap or a band and silently change the volume.
    rings = [_square(z) for z in (0.0, 1.0, 2.0)]
    for k in clockwise:
        rings[k] = rings[k][::-1]
    solid, objects, pts = _stack(*rings)
    volume, centroid = geo.solid_volume_centroid(solid, objects, pts)
    assert volume == pytest.approx(2.0)
    assert centroid == pytest.approx([0.5, 0.5, 1.0])
    assert geo.solid_total_surface_area(solid, objects, pts) == pytest.approx(10.0)
    _assert_closed_outward_shell(solid, objects, pts)


def test_solid_alignment_never_reverses_a_counter_clockwise_ring():
    # Both triangles are counter-clockwise, but listing the top one backwards
    # would put its vertices strictly closer to the bottom ones. Taking that match
    # turns the shell inside out part-way up (volume 5.5).
    solid, objects, pts = _stack(
        [(1, 4, 0), (2, 0, 0), (3, 3, 0)],
        [(4, 0, 3), (0, 4, 3), (0, 2, 3)],
    )
    volume, _ = geo.solid_volume_centroid(solid, objects, pts)
    assert volume == pytest.approx(16.5)
    _assert_closed_outward_shell(solid, objects, pts)


@pytest.mark.parametrize("lean", [0.0, 0.01, 1.0, -1.0], ids=["vertical", "slight", "out", "in"])
def test_solid_of_near_vertical_layers(lean):
    # A horizontal beam: two 10 × 10 m walls, 20 m apart at the base, leaning away
    # from (or towards) each other by ``lean`` metres at the top. Both are stored
    # counter-clockwise in (E, N), which makes their 3-D winding opposite.
    def wall(east, tilt):
        ring = [(east, 0, 0), (east + tilt, 0, 10), (east + tilt, 10, 10), (east, 10, 0)]
        return ring if tilt >= 0 else ring[::-1]

    solid, objects, pts = _stack(wall(0, -lean), wall(20, lean))
    volume, centroid = geo.solid_volume_centroid(solid, objects, pts)
    # Trapezoidal E-Z section with widths 20 and 20 + 2·lean, extruded 10 m.
    top = 20.0 + 2.0 * lean
    assert volume == pytest.approx(10.0 * 10.0 * (20.0 + top) / 2.0)
    assert centroid == pytest.approx([10.0, 5.0, 10.0 / 3.0 * (20.0 + 2.0 * top) / (20.0 + top)])


@pytest.mark.parametrize("start", range(4))
def test_solid_of_vertical_layers_aligns_starts_by_altitude(start):
    # Two different vertical walls 10 m apart. In plan each wall collapses onto a
    # line, so only a comparison that includes altitude finds which vertices
    # correspond when the second wall is stored from another corner.
    # Simpson's rule gives 10 · (12 + 4·12 + 12) / 6 = 120 for ruled sides; the one
    # non-planar side is split along its diagonal, which cuts off 160/12 = 40/3.
    near = [(0, n, z) for n, z in [(0, 0), (2, 0), (4, 4), (0, 4)]]
    far = [(10, n, z) for n, z in [(0, 0), (4, 0), (2, 4), (0, 4)]]
    volume, _ = geo.solid_volume_centroid(*_stack(near, far[start:] + far[:start]))
    assert volume == pytest.approx(320.0 / 3.0)


def test_solid_arch():
    # A half-torus of major radius 20 and tube radius 2: its cross-sections turn
    # through 180°, from facing up to facing down. Pappus: volume = area · π · R.
    n, tube, major = 24, 2.0, 20.0
    rings = []
    for theta in np.linspace(0.0, math.pi, 61):
        radii = [major + tube * math.cos(2 * math.pi * k / n) for k in range(n)]
        widths = [tube * math.sin(2 * math.pi * k / n) for k in range(n)]
        ring = [(r * math.cos(theta), w, r * math.sin(theta)) for r, w in zip(radii, widths)]
        # Store every layer counter-clockwise in (E, N), as the app does.
        rings.append(ring if math.cos(theta) >= 0 else ring[::-1])
    volume, centroid = geo.solid_volume_centroid(*_stack(*rings))
    area = n / 2 * tube**2 * math.sin(2 * math.pi / n)
    assert volume == pytest.approx(area * math.pi * major, rel=2e-3)
    assert centroid[:2] == pytest.approx([0.0, 0.0], abs=1e-6)


def test_solid_shell_is_closed_for_random_convex_layers():
    # Any pair of counter-clockwise layers, however mismatched, must give a
    # watertight shell: an open one makes the volume meaningless.
    rng = np.random.default_rng(78)
    for n in (3, 4, 5, 6):
        for _ in range(25):
            rings = [
                [(math.cos(a), math.sin(a), z) for a in np.sort(rng.uniform(0, 2 * math.pi, n))]
                for z in (0.0, 1.0, 2.5)
            ]
            _assert_closed_outward_shell(*_stack(*rings))


def test_solid_multi_layer_concave_prism():
    # An L-shaped (concave, 6-vertex) footprint of area 3 through three layers.
    # It starts at a vertex that cannot see the whole L, so its fan triangles
    # overlap and only signed areas add up correctly.
    footprint = [(2, 0), (2, 1), (1, 1), (1, 2), (0, 2), (0, 0)]
    solid, objects, pts = _stack(*[[(e, n, z) for e, n in footprint] for z in (0.0, 1.0, 4.0)])
    volume, centroid = geo.solid_volume_centroid(solid, objects, pts)
    assert volume == pytest.approx(12.0)
    assert centroid == pytest.approx([5.0 / 6.0, 5.0 / 6.0, 2.0])
    assert geo.solid_lateral_surface_area(solid, objects, pts) == pytest.approx(8.0 * 4.0)
    assert geo.solid_total_surface_area(solid, objects, pts) == pytest.approx(8.0 * 4.0 + 2 * 3.0)


@pytest.mark.parametrize(
    ("apex_z", "centroid_z"), [(6.0, 2.0625), (-3.0, 0.9375)], ids=["roof", "nadir"]
)
def test_solid_prism_with_point_end_layer(apex_z, centroid_z):
    # A 2 × 2 × 3 prism (volume 12) with a pyramid of height 3 (volume 4) on its
    # top or bottom. The ring next to the point is stored backwards, so the fan
    # closes the shell only if it uses the matched ring that the band uses.
    low, up = _square(0.0, 2.0), _square(3.0, 2.0)
    if apex_z > 0:
        _, objects, pts = _stack(low, up[::-1])
        solid = _solid(("pg_0", "pg_1", "pt_end"))
    else:
        _, objects, pts = _stack(low[::-1], up)
        solid = _solid(("pt_end", "pg_0", "pg_1"))
    pts["pt_end"] = _pt("pt_end", 1, 1, apex_z)
    volume, centroid = geo.solid_volume_centroid(solid, objects, pts)
    assert volume == pytest.approx(16.0)
    assert centroid == pytest.approx([1.0, 1.0, centroid_z])
    _assert_closed_outward_shell(solid, objects, pts)


def test_solid_layer_resolving_to_non_polygon_raises():
    solid, objects, pts = _unit_cube()
    objects["pg_1"] = _cyl("vertical")
    with pytest.raises(ValueError, match="pg_1"):
        geo.solid_volume_centroid(solid, objects, pts)


def test_solid_middle_layer_shapes_the_volume():
    # Square layers of side 1, 3, 1 (centred, one metre apart): two frusta of
    # volume (1 + 9 + 3)/3 each.
    def ring(half, z):
        return [(-half, -half, z), (half, -half, z), (half, half, z), (-half, half, z)]

    solid, objects, pts = _stack(ring(0.5, 0.0), ring(1.5, 1.0), ring(0.5, 2.0))
    volume, centroid = geo.solid_volume_centroid(solid, objects, pts)
    assert volume == pytest.approx(26.0 / 3.0)
    assert centroid == pytest.approx([0.0, 0.0, 1.0])


@pytest.mark.parametrize("start", range(4))
def test_solid_non_planar_layers_are_triangulated_consistently(start):
    # One raised corner makes both caps non-planar. Extruding vertically by 5 m
    # still sweeps exactly area × height, provided both caps are split along the
    # same diagonal.
    def ring(z):
        return [(0, 0, z), (10, 0, z), (10, 10, z + 1), (0, 10, z)]

    solid, objects, pts = _stack(ring(0.0), ring(5.0)[start:] + ring(5.0)[:start])
    volume, _ = geo.solid_volume_centroid(solid, objects, pts)
    assert volume == pytest.approx(500.0)


def test_solid_lateral_area_of_twisted_quads_sums_their_triangles():
    # A square twisted by 30°: its lateral quads are not planar, so each is
    # measured as the two triangles the volume integrates, not as the smaller
    # projected area.
    def ring(turn, z):
        angles = [turn + k * math.pi / 2 for k in range(4)]
        return [(math.cos(a), math.sin(a), z) for a in angles]

    low, up = ring(0.0, 0.0), ring(math.pi / 6, 1.0)
    solid, objects, pts = _stack(low, up)

    def triangle(a, b, c):
        a, b, c = np.array(a), np.array(b), np.array(c)
        return float(np.linalg.norm(np.cross(b - a, c - a))) / 2.0

    expected = 4.0 * (triangle(low[0], low[1], up[1]) + triangle(low[0], up[1], up[0]))
    assert geo.solid_lateral_surface_area(solid, objects, pts) == pytest.approx(expected)
    # Two square caps inscribed in the unit circle, area 2 each.
    assert geo.solid_total_surface_area(solid, objects, pts) == pytest.approx(expected + 4.0)


def test_solid_total_area_uses_true_area_of_tilted_caps():
    # A unit cube sheared upward by 1 m per metre east: its caps are tilted 45°,
    # so each has area √2, not its (E, N) footprint of 1.
    rings = [[(e, n, z + e) for e, n, z in _square(z)] for z in (0.0, 1.0)]
    solid, objects, pts = _stack(*rings)
    assert geo.solid_total_surface_area(solid, objects, pts) == pytest.approx(
        4.0 + 2.0 * math.sqrt(2.0)
    )


def test_solid_stack_may_share_vertices_between_layers():
    # Three layers hinged on one shared edge: a valid wedge-like stack whose
    # shared vertices appear in every layer. It must not be mistaken for a hull.
    pts = {
        "h0": _pt("h0", 0, 0, 0.0),
        "h1": _pt("h1", 0, 2, 0.0),
        "a0": _pt("a0", 4, 2, 0.0),
        "a1": _pt("a1", 4, 0, 0.0),
        "b0": _pt("b0", 4, 2, 1.0),
        "b1": _pt("b1", 4, 0, 1.0),
        "c0": _pt("c0", 4, 2, 3.0),
        "c1": _pt("c1", 4, 0, 3.0),
    }
    objects = {f"pg_{k}": _poly(f"pg_{k}", ("h0", f"{k}1", f"{k}0", "h1")) for k in "abc"}
    volume, _ = geo.solid_volume_centroid(_solid(("pg_a", "pg_b", "pg_c")), objects, pts)
    assert volume == pytest.approx(0.5 * 4.0 * 3.0 * 2.0)  # triangular prism
    # With two layers the hinge edge is shared by exactly two rings, as every edge
    # of a hull shell is; the other edges still tell the two apart.
    volume, _ = geo.solid_volume_centroid(_solid(("pg_a", "pg_b")), objects, pts)
    assert volume == pytest.approx(0.5 * 4.0 * 1.0 * 2.0)


@pytest.mark.parametrize("missing", ["pt_apex", "pb1"], ids=["apex", "ring-vertex"])
def test_solid_missing_point_id_raises_value_error(missing):
    solid, objects, pts = _tetra()
    del pts[missing]
    with pytest.raises(ValueError, match=missing):
        geo.solid_volume_centroid(solid, objects, pts)


@pytest.mark.parametrize(("height", "is_degenerate"), [(0.5, True), (2.0, False)])
def test_solid_volume_degeneracy_threshold(height, is_degenerate):
    # A 1 m² prism scaled to just under / just over EPS_VOLUME.
    thickness = height * EPS_VOLUME
    volume, centroid = geo.solid_volume_centroid(*_stack(_square(0.0), _square(thickness)))
    assert volume == (0.0 if is_degenerate else pytest.approx(thickness))
    assert np.isnan(centroid).all() == is_degenerate


# ---------------------------------------------------------------------------
# 3-D convex hull
# ---------------------------------------------------------------------------


def _facet_volume(facets, points) -> float:
    """Signed-tetra volume over outward-oriented hull triangle facets."""
    total = 0.0
    for facet in facets:
        v0, v1, v2 = (geo._xyz(points[pid]) for pid in facet.point_ids)  # pylint: disable=protected-access
        total += float(np.dot(v0, np.cross(v1, v2))) / 6.0
    return abs(total)


def test_convex_hull_3d_unit_cube():
    pts = {
        f"p{i}": _pt(f"p{i}", x, y, z)
        for i, (x, y, z) in enumerate(
            [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
        )
    }
    solid, facets, fallback = geo.convex_hull_3d(pts, list(pts), IDFactory())
    assert fallback is geo.HullFallback.NONE  # genuine rank-3 hull, not a fallback
    assert solid.id.startswith("so_")
    assert solid.name == "Convex Hull 3D"
    assert all(f.id.startswith("pg_") and f.name == "hull_facet" for f in facets)
    assert len(solid.layers) == len(facets)
    assert all(len(f.point_ids) == 3 and f.is_convex for f in facets)  # triangles
    assert _facet_volume(facets, pts) == pytest.approx(1.0)


def test_convex_hull_3d_too_few_points_raises():
    pts = {"p0": _pt("p0", 0, 0, 0.0), "p1": _pt("p1", 1, 0, 0.0), "p2": _pt("p2", 0, 1, 0.0)}
    with pytest.raises(ValueError, match="at least 4 distinct points"):
        geo.convex_hull_3d(pts, list(pts), IDFactory())
    # Repeating an ID does not add a point.
    with pytest.raises(ValueError, match="at least 4 distinct points"):
        geo.convex_hull_3d(pts, [*pts, "p0"], IDFactory())


def test_convex_hull_3d_uses_only_the_requested_points():
    # ``points_3d`` may hold more points than ``point_ids`` selects, in any order.
    corners = [(9, 9, 9), (0, 0, 3), (0, 0, 0), (-9, 0, 0), (0, 2, 0), (1, 0, 0)]
    pts = {f"p{i}": _pt(f"p{i}", *xyz) for i, xyz in enumerate(corners)}
    _, facets, _ = geo.convex_hull_3d(pts, ["p5", "p2", "p1", "p4"], IDFactory())
    assert {pid for f in facets for pid in f.point_ids} == {"p1", "p2", "p4", "p5"}
    assert _facet_volume(facets, pts) == pytest.approx(1.0)


@pytest.mark.parametrize(
    "plane",
    [
        pytest.param(lambda u, v: (u, v, 5.0), id="horizontal"),
        pytest.param(lambda u, v: (3.0, u, v), id="vertical-east"),
        # Every (E, N) projection of this plane is collinear.
        pytest.param(lambda u, v: (u, 2.0 * u + 1.0, v), id="vertical-oblique"),
        pytest.param(lambda u, v: (u, v, u + v), id="sloped"),
    ],
)
@pytest.mark.parametrize("scale", [1.0, 1000.0])
def test_convex_hull_3d_coplanar_fallback(plane, scale):
    # The hull is the outer rectangle, in the plane's own axes; the interior point
    # must be dropped. UTM offsets keep rounding noise in play.
    in_plane = [(0, 0), (2, 0), (2, 1), (0, 1), (0.7, 0.6)]
    coords = [np.array(plane(scale * u, scale * v)) + (5e5, 4e6, 100.0) for u, v in in_plane]
    pts = {f"p{i}": _pt(f"p{i}", *map(float, xyz)) for i, xyz in enumerate(coords)}
    solid, polygons, fallback = geo.convex_hull_3d(pts, list(pts), IDFactory())
    assert fallback is geo.HullFallback.COPLANAR
    (polygon,) = polygons
    assert solid.layers == (polygon.id, polygon.id)
    ring = [int(pid[1]) for pid in polygon.point_ids]
    start = ring.index(0)
    assert ring[start:] + ring[:start] in ([0, 1, 2, 3], [0, 3, 2, 1])
    assert polygon.is_convex
    volume, _ = geo.solid_volume_centroid(solid, {polygon.id: polygon}, pts)
    assert volume == 0.0


def test_convex_hull_3d_large_tilted_flat_solid_has_zero_volume():
    # A 1 km hexagon on a slope, where a naive accumulation leaves a residue of
    # ~1e-7 m³: above EPS_VOLUME, so validation would accept the flat Solid.
    pts = {}
    for k in range(6):
        u, v = (1000.0 * f(0.1 + k * math.pi / 3) for f in (math.cos, math.sin))
        pts[f"p{k}"] = _pt(f"p{k}", 5e5 + u, 4e6 + v, 100.0 + u + v)
    solid, polygons, fallback = geo.convex_hull_3d(pts, list(pts), IDFactory())
    assert fallback is geo.HullFallback.COPLANAR
    volume, _ = geo.solid_volume_centroid(solid, {p.id: p for p in polygons}, pts)
    assert volume == 0.0


def test_convex_hull_3d_coplanar_fallback_polygon_is_ccw():
    # Stored polygons are counter-clockwise in (E, N). The handedness of an SVD
    # basis is arbitrary, so sample many clouds rather than one lucky one.
    rng = np.random.default_rng(78)
    for _ in range(40):
        slope = rng.uniform(-2, 2, 2)
        cloud = [(e, n, slope @ (e, n)) for e, n in rng.uniform(0, 50, (8, 2))]
        pts = {f"p{i}": _pt(f"p{i}", *map(float, xyz)) for i, xyz in enumerate(cloud)}
        _, (polygon,), fallback = geo.convex_hull_3d(pts, list(pts), IDFactory())
        assert fallback is geo.HullFallback.COPLANAR
        assert geo.signed_area(polygon, pts) > 0.0


@pytest.mark.parametrize(
    ("lift", "expected"),
    [(1e-7, geo.HullFallback.COPLANAR), (1e-4, geo.HullFallback.NONE)],
    ids=["below-tolerance", "above-tolerance"],
)
def test_convex_hull_3d_coplanarity_tolerance(lift, expected):
    # Rank is judged against EPS_DISTANCE = 1e-6 m.
    # It is absolute: slight relief stays 3-D however wide the set is.
    size = 1e4 if lift > EPS_DISTANCE else 1.0
    corners = [(0, 0, 0), (size, 0, 0), (size, size, 0), (0, size, lift)]
    pts = {f"p{i}": _pt(f"p{i}", *map(float, xyz)) for i, xyz in enumerate(corners)}
    assert geo.convex_hull_3d(pts, list(pts), IDFactory())[2] is expected


def test_convex_hull_3d_qhull_error_routes_to_flat_fallback(monkeypatch, caplog):
    # The coplanar tests above reach the flat fallback via the up-front rank
    # screen. This drives the other route: a rank-3 tetrahedron that passes the
    # screen but trips ``ConvexHull`` itself, which logs a WARNING and falls back
    # to the flat 2-D hull. The branch is simulated by
    # patching ``geo.ConvexHull`` to raise once on the first (3-D) call, then
    # delegate to the real implementation so the fallback's 2-D hull still runs.
    real_convex_hull = geo.ConvexHull
    calls = {"n": 0}

    def flaky_convex_hull(coords, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise QhullError("simulated precision/degeneracy borderline")
        return real_convex_hull(coords, *args, **kwargs)

    monkeypatch.setattr(geo, "ConvexHull", flaky_convex_hull)
    pts = {
        "p0": _pt("p0", 0, 0, 0.0),
        "p1": _pt("p1", 1, 0, 0.0),
        "p2": _pt("p2", 0, 1, 0.0),
        "p3": _pt("p3", 0, 0, 1.0),  # apex lifts the set to full rank-3
    }
    with caplog.at_level(logging.WARNING, logger=geo._logger.name):  # pylint: disable=protected-access
        solid, polygons, fallback = geo.convex_hull_3d(pts, list(pts), IDFactory())

    # The fallback ran (real ConvexHull was reached on the 2-D retry) and
    # produced the degenerate flat Solid: a single facet polygon stored twice.
    # The QHull-failure route is distinguished from the deliberate-coplanar route
    # by the enum, not by parsing the Solid's name.
    assert fallback is geo.HullFallback.QHULL_FAILURE
    assert solid.name == "Convex Hull 3D (degenerate)"
    assert polygons[0].name == "hull_polygon"
    assert calls["n"] == 2
    assert len(polygons) == 1
    assert len(solid.layers) == 2
    assert solid.layers[0] == solid.layers[1]
    objects = {polygons[0].id: polygons[0]}
    volume, _ = geo.solid_volume_centroid(solid, objects, pts)
    assert volume == pytest.approx(0.0)  # zero extent → flagged via EPS_VOLUME

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert any("flat 2-D fallback" in r.getMessage() for r in warnings)


def test_convex_hull_3d_flat_fallback_never_leaks_qhull_error(monkeypatch):
    def failing_convex_hull(*_args, **_kwargs):
        raise QhullError("simulated")

    monkeypatch.setattr(geo, "ConvexHull", failing_convex_hull)
    pts = {f"p{i}": _pt(f"p{i}", e, n, 0.0) for i, (e, n, _) in enumerate(_square(0.0))}
    with pytest.raises(ValueError, match="collinear"):
        geo.convex_hull_3d(pts, list(pts), IDFactory())


@pytest.mark.parametrize(
    "step",
    [(1.0, 1.0, 0.0), (100.0 / 3.0, 100.0 / 7.0, 1.0 / 9.0), (0.0, 0.0, 0.0)],
    ids=["exact", "rounded", "coincident"],
)
def test_convex_hull_3d_collinear_raises(step):
    # At UTM magnitudes the "rounded" points stray ~1e-10 m off their line, which
    # the flat fallback's 2-D QHull would accept as a sliver.
    pts = {
        f"p{i}": _pt(f"p{i}", 5e5 + i * step[0], 4e6 + i * step[1], i * step[2]) for i in range(5)
    }
    with pytest.raises(ValueError, match="collinear"):
        geo.convex_hull_3d(pts, list(pts), IDFactory())


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf], ids=["nan", "inf", "-inf"])
def test_convex_hull_3d_non_finite_coord_raises(bad):
    # The up-front ``np.isfinite`` guard rejects non-finite input so a nan/inf
    # cannot be funnelled into the coplanar fallback and masquerade as flat
    # geometry. ``Point.__post_init__`` forbids non-finite coordinates, so the
    # corrupt vertex is supplied via a minimal stand-in exposing only the three
    # attributes ``_xyz`` reads — the exact seam the defense-in-depth guard
    # exists to catch.
    points = {
        "p0": _pt("p0", 0, 0, 0.0),
        "p1": _pt("p1", 1, 0, 0.0),
        "p2": _pt("p2", 0, 1, 0.0),
        "p3": SimpleNamespace(easting=0.0, northing=0.0, altitude=bad),
    }
    with pytest.raises(ValueError, match=r"nan or ±inf"):
        geo.convex_hull_3d(points, list(points), IDFactory())


def test_convex_hull_3d_overflowing_coordinates_raise():
    # Finite, but their mean overflows; the SVD would then spin on inf/nan.
    big = 1.5e308
    corners = [(big, 0, 0), (big, big, 0), (0, big, 0), (0, 0, big)]
    pts = {f"p{i}": _pt(f"p{i}", *xyz) for i, xyz in enumerate(corners)}
    with pytest.raises(ValueError, match="too large"):
        geo.convex_hull_3d(pts, list(pts), IDFactory())


def test_convex_hull_3d_missing_point_id_raises_value_error():
    # A ``point_ids`` entry absent from ``points_3d`` raises a descriptive
    # ``ValueError`` naming the offending ID rather than a bare ``KeyError``.
    pts = {
        "p0": _pt("p0", 0, 0, 0.0),
        "p1": _pt("p1", 1, 0, 0.0),
        "p2": _pt("p2", 0, 1, 0.0),
        "p3": _pt("p3", 0, 0, 1.0),
    }
    ids = ["p0", "p1", "p2", "p3", "p_missing"]  # 5 ids clears the >=4 guard
    with pytest.raises(ValueError, match="p_missing"):
        geo.convex_hull_3d(pts, ids, IDFactory())


def test_convex_hull_3d_facets_wound_outward():
    # Every facet normal (right-hand rule over its stored vertex order) must
    # point away from the hull interior. The unit-cube test above takes abs() of
    # the volume and so cannot notice a hull wound inside out.
    pts = {
        f"p{i}": _pt(f"p{i}", x, y, z)
        for i, (x, y, z) in enumerate(
            [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
        )
    }
    _solid, facets, fallback = geo.convex_hull_3d(pts, list(pts), IDFactory())
    assert fallback is geo.HullFallback.NONE  # genuine rank-3 hull
    all_coords = np.array(
        [geo._xyz(p) for p in pts.values()],  # pylint: disable=protected-access
        dtype=np.float64,
    )
    hull_centroid = all_coords.mean(axis=0)
    for facet in facets:
        v0, v1, v2 = (geo._xyz(pts[pid]) for pid in facet.point_ids)  # pylint: disable=protected-access
        normal = np.cross(v1 - v0, v2 - v0)
        facet_centroid = (v0 + v1 + v2) / 3.0
        assert float(np.dot(normal, facet_centroid - hull_centroid)) > 0.0


@pytest.mark.parametrize(
    "func",
    [geo.solid_volume_centroid, geo.solid_lateral_surface_area, geo.solid_total_surface_area],
    ids=["volume_centroid", "lateral_area", "total_area"],
)
@pytest.mark.parametrize("n_points", [4, 5, 8], ids=["tetrahedron", "pyramid", "cube"])
def test_solid_measures_reject_hull_facet_shell(func, n_points):
    # convex_hull_3d returns a facet shell, not a cross-section stack. All its
    # facets are triangles, so without a guard the equal-count band builder would
    # accept it and return a meaningless number.
    corners = [
        (0, 0, 0),
        (1, 0, 0),
        (0, 1, 0),
        (0, 0, 1),
        (1, 1, 0),
        (1, 0, 1),
        (0, 1, 1),
        (1, 1, 1),
    ]
    pts = {f"p{i}": _pt(f"p{i}", *xyz) for i, xyz in enumerate(corners[:n_points])}
    solid, facets, _ = geo.convex_hull_3d(pts, list(pts), IDFactory())
    objects = {f.id: f for f in facets}
    with pytest.raises(ValueError, match="facet shell"):
        func(solid, objects, pts)
    # Editing a facet re-winds it counter-clockwise; it is still a facet shell.
    objects[facets[0].id] = _poly(facets[0].id, facets[0].point_ids[::-1])
    with pytest.raises(ValueError, match="facet shell"):
        func(solid, objects, pts)


def test_solid_volume_centroid_missing_layer_id_raises_value_error():
    _, objects, pts = _unit_cube()
    with pytest.raises(ValueError, match="pg_missing"):
        geo.solid_volume_centroid(_solid(("pg_0", "pg_missing")), objects, pts)


def test_solid_volume_centroid_tetrahedron_offcenter():
    # A unit cube's centroid is symmetric, so abs(volume) masks a moment-sign
    # bug. A tetrahedron is asymmetric: its centroid is the mean of its 4
    # vertices — base (0,0,0),(1,0,0),(0,1,0) + apex (0,0,3) → (0.25, 0.25, 0.75)
    # — which exposes any sign error in the centroid moment accumulation.
    solid, objects, pts = _tetra(height=3.0)
    volume, centroid = geo.solid_volume_centroid(solid, objects, pts)
    assert volume == pytest.approx(0.5)
    assert centroid == pytest.approx([0.25, 0.25, 0.75])


def _cube_at(corner: tuple[float, float, float], size: float):
    """Return (solid, objects, points) for a cube with its low corner at ``corner``."""
    rings = [[tuple(map(float, np.add(corner, v))) for v in _square(z, size)] for z in (0.0, size)]
    return _stack(*rings)


def test_solid_volume_centroid_far_from_origin_utm_is_precise():
    # A unit cube placed at a realistic UTM corner
    # (E~5e5, N~4e6, Z~10.5). Without the reference-vertex shift in
    # ``solid_volume_centroid`` the signed-tetra products are ~1e13 and the unit
    # volume emerges as their difference, bleeding ~5 significant digits. The
    # shifted accumulation keeps it exact (~1e-16), so the volume must hold to a
    # TIGHT absolute tolerance and the centroid (cube centre = corner +
    # (0.5,0.5,0.5)) must land on the offset centre even after the offset is
    # added back. The 1e-12 volume tolerance is deliberately tighter than the
    # ~9e-11 error the *unshifted* accumulation incurs at this UTM magnitude, so
    # this test fails loud if the reference-vertex shift is ever removed.
    origin = (500000.0, 4000000.0, 10.5)
    solid, objects, pts = _cube_at(origin, 1.0)
    volume, centroid = geo.solid_volume_centroid(solid, objects, pts)
    assert volume == pytest.approx(1.0, abs=1e-12)
    expected_centroid = [origin[0] + 0.5, origin[1] + 0.5, origin[2] + 0.5]
    assert centroid == pytest.approx(expected_centroid, abs=1e-9)


def test_solid_surface_area_far_from_origin_utm_is_precise():
    # A 0.1 m cube at a UTM corner. Summing absolute-coordinate cross products
    # would be off by ~2e-5 m² here (a 1 m cube happens to cancel exactly, so it
    # would not detect that); relative to a local vertex only the ~1e-10 m
    # rounding of the coordinates themselves remains.
    solid, objects, pts = _cube_at((500_000.0, 4_000_000.0, 10.5), 0.1)
    assert geo.solid_lateral_surface_area(solid, objects, pts) == pytest.approx(0.04, abs=1e-9)
    assert geo.solid_total_surface_area(solid, objects, pts) == pytest.approx(0.06, abs=1e-9)


# ---------------------------------------------------------------------------
# Solid pyramid (apex / point-layer) surface area & volume
# ---------------------------------------------------------------------------


def _square_pyramid(height: float = 4.0):
    """Return (solid, objects, points) for a square pyramid with an apex layer.

    The base is the axis-aligned square ``(0,0)-(2,2)`` at ``z=0`` and the apex
    sits above the base centroid at ``(1, 1, height)``. The Solid stacks the
    square base polygon under a single ``pt_`` apex layer, so it exercises the
    ``_solid_layer_rings`` point-layer branch and the apex-last branch
    of ``_lateral_faces`` (triangle fan from base edges to the apex).

    Closed forms for the chosen base
    --------------------------------
    * base area = ``2 * 2 = 4`` → volume = ``(1/3) * 4 * height``;
    * base apothem (centre→edge midpoint) = ``1`` → slant height
      ``= √(height² + 1)`` → lateral area = ``4 * √(height² + 1)`` (four
      congruent isosceles triangles, each ``½ * 2 * slant``);
    * total surface area = base + lateral = ``4 + 4·√(height² + 1)``.
    """
    pts = {
        "pb0": _pt("pb0", 0, 0, 0.0),
        "pb1": _pt("pb1", 2, 0, 0.0),
        "pb2": _pt("pb2", 2, 2, 0.0),
        "pb3": _pt("pb3", 0, 2, 0.0),
        "pt_apex": _pt("pt_apex", 1, 1, height),
    }
    base = _poly("pg_base", ("pb0", "pb1", "pb2", "pb3"))
    solid = _solid(("pg_base", "pt_apex"))
    objects = {"pg_base": base}
    return solid, objects, pts


def test_solid_volume_square_pyramid():
    # The centroid assertion exercises the apex-fan moment accumulation (the
    # triangle fan from base edges to the apex), not just the
    # scalar volume. For the symmetric base square ``(0,0)-(2,2)`` the centroid
    # sits over the base centre ``(1, 1)`` and a pyramid's centroid lies at 1/4
    # of the height from the base toward the apex, so z = ``height / 4``.
    height = 4.0
    solid, objects, pts = _square_pyramid(height)
    volume, centroid = geo.solid_volume_centroid(solid, objects, pts)
    assert volume == pytest.approx(4.0 * height / 3.0)
    assert centroid == pytest.approx([1.0, 1.0, height / 4.0])
    # The apex fan's winding does not affect any measure here (the reference
    # vertex lies in the base plane), so check the shell itself.
    _assert_closed_outward_shell(solid, objects, pts)


def test_solid_lateral_surface_area_square_pyramid():
    # Four congruent isosceles faces fanned from the base edges to the apex.
    height = 4.0
    solid, objects, pts = _square_pyramid(height)
    expected = 4.0 * math.sqrt(height**2 + 1.0)
    assert geo.solid_lateral_surface_area(solid, objects, pts) == pytest.approx(expected)


def test_solid_total_surface_area_square_pyramid():
    height = 4.0
    solid, objects, pts = _square_pyramid(height)
    expected = 4.0 + 4.0 * math.sqrt(height**2 + 1.0)  # base + lateral
    assert geo.solid_total_surface_area(solid, objects, pts) == pytest.approx(expected)


def test_solid_volume_square_pyramid_matches_wuttke():
    solid, objects, pts = _square_pyramid(height=4.0)
    volume, _ = geo.solid_volume_centroid(solid, objects, pts)
    assert volume == pytest.approx(_wuttke_volume(solid, objects, pts))


def test_solid_volume_pyramid_apex_first_layer_matches():
    # The apex as the FIRST layer (nadir) exercises the apex-first branch of
    # _lateral_faces, the reverse-wound triangle fan. Reordering the same
    # pyramid must not change its volume or surface area.
    _, objects, pts = _square_pyramid(height=4.0)
    flipped = _solid(("pt_apex", "pg_base"))
    # The stack now runs downward, so its shell is wound inward: the centroid must
    # not pick up that sign.
    volume, centroid = geo.solid_volume_centroid(flipped, objects, pts)
    assert volume == pytest.approx(4.0 * 4.0 / 3.0)
    assert centroid == pytest.approx([1.0, 1.0, 1.0])
    expected_total = 4.0 + 4.0 * math.sqrt(4.0**2 + 1.0)
    assert geo.solid_total_surface_area(flipped, objects, pts) == pytest.approx(expected_total)


def test_solid_volume_centroid_degenerate_returns_nan_not_origin():
    # A coplanar, zero-extent Solid (two identical flat layers) returns volume
    # 0.0 paired with a nan-filled centroid — NOT a fabricated (0,0,0), which in
    # UTM metres would plant the centroid hundreds of km away in the ocean.
    pts = {
        "fb0": _pt("fb0", 0, 0, 0.0),
        "fb1": _pt("fb1", 2, 0, 0.0),
        "fb2": _pt("fb2", 2, 2, 0.0),
        "fb3": _pt("fb3", 0, 2, 0.0),
    }
    flat = _poly("pg_flat", ("fb0", "fb1", "fb2", "fb3"))
    objects = {"pg_flat": flat}
    volume, centroid = geo.solid_volume_centroid(_solid(("pg_flat", "pg_flat")), objects, pts)
    assert volume == pytest.approx(0.0)
    assert np.isnan(centroid).all()


@pytest.mark.parametrize("size", [1e78, 1e160], ids=["moment-overflows", "volume-overflows"])
def test_solid_volume_centroid_overflow_raises(size):
    # Unlike a zero-extent solid, an overflowing accumulation is corrupt and must
    # raise. The first moment scales as size⁴, so it overflows before the volume.
    with (
        np.errstate(over="ignore", invalid="ignore"),
        pytest.raises(ValueError, match="too large"),
    ):
        geo.solid_volume_centroid(*_stack(_square(0.0, size), _square(size, size)))


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf], ids=["nan", "inf", "-inf"])
@pytest.mark.parametrize(
    "func",
    [geo.solid_lateral_surface_area, geo.solid_total_surface_area, geo.solid_faces],
    ids=["lateral_area", "total_area", "faces"],
)
def test_solid_layer_rings_non_finite_vertex_makes_area_raise(func, bad):
    # A nan/inf vertex must fail loud instead of flowing through the area sum as a
    # silent ``nan``. ``Point`` forbids non-finite coordinates, so a corrupt vertex
    # is injected via a minimal stand-in exposing only easting/northing/altitude.
    pts = {
        "rb0": _pt("rb0", 0, 0, 0.0),
        "rb1": _pt("rb1", 1, 0, 0.0),
        "rb2": _pt("rb2", 1, 1, 0.0),
        "rb3": _pt("rb3", 0, 1, 0.0),
        "rt0": _pt("rt0", 0, 0, 1.0),
        "rt1": _pt("rt1", 1, 0, 1.0),
        "rt2": _pt("rt2", 1, 1, 1.0),
        "rt3": SimpleNamespace(easting=0.0, northing=1.0, altitude=bad),
    }
    bottom = _poly("pg_b", ("rb0", "rb1", "rb2", "rb3"))
    top = _poly("pg_t", ("rt0", "rt1", "rt2", "rt3"))
    objects = {"pg_b": bottom, "pg_t": top}
    with pytest.raises(ValueError, match=r"nan or ±inf"):
        func(_solid(("pg_b", "pg_t")), objects, pts)


# ---------------------------------------------------------------------------
# Ball / cylinder measurement guards (non-finite, negative, exact-zero)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "func",
    [geo.ball_volume, geo.ball_surface_area],
    ids=["volume", "surface_area"],
)
@pytest.mark.parametrize(
    "bad", [-1.0, math.nan, math.inf, -math.inf], ids=["neg", "nan", "inf", "-inf"]
)
def test_ball_measure_rejects_bad_radius(func, bad):
    with pytest.raises(ValueError, match="Radius"):
        func(bad)


@pytest.mark.parametrize(
    ("func", "expected"),
    [(geo.ball_volume, 0.0), (geo.ball_surface_area, 0.0)],
    ids=["volume", "surface_area"],
)
def test_ball_measure_zero_radius_is_zero(func, expected):
    assert func(0.0) == pytest.approx(expected)


@pytest.mark.parametrize(
    "func",
    [
        geo.cylinder_volume,
        geo.cylinder_lateral_surface_area,
        geo.cylinder_total_surface_area,
    ],
    ids=["volume", "lateral", "total"],
)
@pytest.mark.parametrize(
    "bad", [-1.0, math.nan, math.inf, -math.inf], ids=["neg", "nan", "inf", "-inf"]
)
def test_cylinder_measure_rejects_bad_radius(func, bad):
    with pytest.raises(ValueError, match="Radius"):
        func(bad, 5.0)


@pytest.mark.parametrize(
    "func",
    [
        geo.cylinder_volume,
        geo.cylinder_lateral_surface_area,
        geo.cylinder_total_surface_area,
    ],
    ids=["volume", "lateral", "total"],
)
@pytest.mark.parametrize(
    "bad", [-1.0, math.nan, math.inf, -math.inf], ids=["neg", "nan", "inf", "-inf"]
)
def test_cylinder_measure_rejects_bad_height(func, bad):
    with pytest.raises(ValueError, match="Height"):
        func(2.0, bad)


@pytest.mark.parametrize(
    "func",
    [
        geo.cylinder_volume,
        geo.cylinder_lateral_surface_area,
        geo.cylinder_total_surface_area,
    ],
    ids=["volume", "lateral", "total"],
)
def test_cylinder_measure_zero_radius_is_zero(func):
    # Radius exactly 0 collapses the cylinder to its axis segment: every
    # measure is a well-defined 0.0, not a raise.
    assert func(0.0, 5.0) == pytest.approx(0.0)


def test_cylinder_measure_zero_height():
    # Height 0 zeros the volume and the lateral wall, but the total surface
    # area keeps the two end caps: 2*pi*r**2.
    assert geo.cylinder_volume(2.0, 0.0) == pytest.approx(0.0)
    assert geo.cylinder_lateral_surface_area(2.0, 0.0) == pytest.approx(0.0)
    assert geo.cylinder_total_surface_area(2.0, 0.0) == pytest.approx(2 * math.pi * 4.0)


# ---------------------------------------------------------------------------
# Cross-section type invariants
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ctor", "dimensions"),
    [
        (geo.CircleSection, (0.0,)),
        (geo.CircleSection, (-1.0,)),
        (geo.EllipseSection, (2.0, 0.0)),
        (geo.RectangleSection, (-4.0, 5.0)),
        (geo.RectangleSection, (4.0, math.inf)),
    ],
    ids=["circle-zero", "circle-neg", "ellipse-zero", "rect-neg", "rect-inf"],
)
def test_cylinder_cross_section_rejects_non_positive_dimensions(ctor, dimensions):
    with pytest.raises(ValueError, match="finite and > 0"):
        ctor(*dimensions)


def test_cylinder_cross_section_rejects_ellipse_semi_major_lt_minor():
    with pytest.raises(ValueError, match="semi_major must be >= semi_minor"):
        geo.EllipseSection(1.0, 2.0)


def test_cylinder_cross_section_allows_ellipse_equal_axes():
    cs = geo.EllipseSection(2.0, 2.0)
    assert cs.semi_major == 2.0
    assert cs.semi_minor == 2.0


# ---------------------------------------------------------------------------
# Inclined-cylinder cross-section (axis → θ interaction)
# ---------------------------------------------------------------------------


def test_cylinder_cross_section_inclined_axis_circle_along_axis():
    # Cutting an inclined cylinder with a plane whose normal IS the axis
    # direction gives cos_theta = 1 → a circle of the cylinder radius,
    # regardless of the (non-vertical) axis tilt.
    cyl = _cyl("inclined", az=math.pi / 2, el=math.pi / 4)
    axis = geo.cylinder_axis_vector(cyl)  # (1/√2, 0, 1/√2)
    cs = geo.cylinder_cross_section(cyl, axis)
    assert isinstance(cs, geo.CircleSection)
    assert cs.radius == pytest.approx(2.0)


def test_cylinder_cross_section_inclined_axis_horizontal_plane_is_ellipse():
    # The inclined axis (1/√2, 0, 1/√2) cut by a horizontal plane normal
    # (0,0,1): cos_theta = 1/√2 → θ = π/4 → ellipse with
    # semi_major = r / cos(π/4) = r·√2 and semi_minor = r. This pins the
    # axis→θ interaction for a non-vertical cylinder.
    cyl = _cyl("inclined", az=math.pi / 2, el=math.pi / 4)
    cs = geo.cylinder_cross_section(cyl, np.array([0.0, 0.0, 1.0]))
    assert isinstance(cs, geo.EllipseSection)
    assert cs.semi_major == pytest.approx(2.0 * math.sqrt(2.0))
    assert cs.semi_minor == pytest.approx(2.0)


def test_cylinder_cross_section_inclined_axis_perpendicular_plane_is_rectangle():
    # A plane whose normal is perpendicular to the inclined axis cuts parallel
    # to it → a rectangle 2r wide by h tall. The axis is (1/√2, 0, 1/√2); the
    # easting unit vector (1,0,0) is not perpendicular to it, but (1,0,-1)/√2
    # is (dot = 0), so use that.
    cyl = _cyl("inclined", az=math.pi / 2, el=math.pi / 4)
    perp = np.array([1.0, 0.0, -1.0], dtype=np.float64)  # ⟂ to (1,0,1)
    cs = geo.cylinder_cross_section(cyl, perp)
    assert isinstance(cs, geo.RectangleSection)
    assert (cs.width, cs.height) == pytest.approx((4.0, 5.0))


# ---------------------------------------------------------------------------
# Ball extras: symmetric in-range cross-section, non-cardinal tangent azimuth
# ---------------------------------------------------------------------------


def test_ball_cross_section_radius_negative_distance_is_symmetric():
    # The cross-section radius depends on |d|, so a negative in-range distance
    # yields the same radius as its positive mirror (√(r² − d²) is even in d).
    pos = geo.ball_cross_section_radius(5.0, 3.0)
    neg = geo.ball_cross_section_radius(5.0, -3.0)
    assert neg == pytest.approx(4.0)
    assert neg == pytest.approx(pos)


def test_ball_tangent_direction_non_cardinal_azimuth():
    # A surface point NE of the centre (Δe = Δn = 1) has radius azimuth
    # atan2(1, 1) = π/4 — a non-cardinal bearing the existing N/E cases miss.
    center = _pt("c", 0, 0, 0.0)
    ne = _pt("ne", 1, 1, 0.0)
    assert geo.ball_tangent_direction(center, ne) == pytest.approx(math.pi / 4)


def test_ball_tangent_direction_at_pole_is_zero_by_convention():
    # Straight above the centre the radius is vertical and has no bearing.
    # An offset below EPS_DISTANCE is rounding noise, not a bearing.
    center = _pt("c", 0, 0, 0.0)
    assert geo.ball_tangent_direction(center, _pt("pole", 0, 0, 5.0)) == 0.0
    assert geo.ball_tangent_direction(center, _pt("near", 5e-7, 0, 5.0)) == 0.0
    beyond = geo.ball_tangent_direction(center, _pt("beyond", 2e-6, 0, 5.0))
    assert beyond == pytest.approx(math.pi / 2)


def test_ball_tangent_direction_rejects_coincident_point():
    with pytest.raises(ValueError, match="coincides"):
        geo.ball_tangent_direction(_pt("c", 1, 2, 3.0), _pt("same", 1, 2, 3.0))
