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

"""Tests for the scalar measurements of ``geometry.services.geometry`` (issue #109).

Expected values come from ``spec/MVP.md`` §Measurements. The large-coordinate
cases also lock the precision of ``signed_area``, which the area measurements use.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from geometry.models.common import DirectionMode
from geometry.models.line import Line
from geometry.models.ray import Ray
from geometry.models.tangent import Tangent
from geometry.models.vector import Vector
from geometry.services import geometry as geo
from tests.builders import elevated_kwargs as _elevated_kwargs
from tests.builders import ray as _ray
from tests.builders import ring as _ring

# An L shape: a 4x4 square with its 2x2 top-right corner cut away.
_L_SHAPE = ((0, 0), (4, 0), (4, 2), (2, 2), (2, 4), (0, 4))


@pytest.mark.parametrize("order", [1, -1], ids=["ccw", "cw"])
@pytest.mark.parametrize(
    ("coords", "area", "perimeter"),
    [
        (_L_SHAPE, 12.0, 16.0),
        # The 5 m hypotenuse is the closing edge (last vertex back to first).
        (((0, 0), (3, 0), (3, 4)), 6.0, 12.0),
    ],
    ids=["concave-l", "triangle"],
)
def test_polygon_area_and_perimeter_known_shapes(coords, area, perimeter, order):
    pts, poly = _ring(coords[::order])
    measured_area = geo.polygon_area(poly, pts)
    measured_perimeter = geo.polygon_perimeter(poly, pts)
    assert isinstance(measured_area, np.float64)
    assert isinstance(measured_perimeter, np.float64)
    assert measured_area == pytest.approx(area)
    assert measured_perimeter == pytest.approx(perimeter)


def test_polygon_measurements_ignore_altitude():
    # Sloping the triangle must not lengthen its edges or enlarge its area.
    pts, poly = _ring(((0, 0), (3, 0), (3, 4)), altitudes=(0.0, 100.0, -50.0))
    assert geo.polygon_area(poly, pts) == pytest.approx(6.0)
    assert geo.polygon_perimeter(poly, pts) == pytest.approx(12.0)
    assert geo.polygon_prism_volume(poly, pts, 2.0) == pytest.approx(12.0)


_POLYGON_MEASURES = pytest.mark.parametrize(
    "measure",
    [
        geo.polygon_area,
        geo.polygon_perimeter,
        lambda poly, pts: geo.polygon_prism_volume(poly, pts, 2.0),
    ],
    ids=["area", "perimeter", "prism-volume"],
)


@_POLYGON_MEASURES
def test_polygon_measurements_raise_on_missing_vertex(measure):
    pts, poly = _ring(_L_SHAPE)
    del pts["m2"]
    with pytest.raises(KeyError, match="m2"):
        measure(poly, pts)


@_POLYGON_MEASURES
def test_polygon_measurements_propagate_non_finite_vertex(measure):
    # A mutated vertex must not yield a plausible number.
    pts, poly = _ring(_L_SHAPE)
    pts["m2"].easting = math.nan
    assert not math.isfinite(measure(poly, pts))


def test_polygon_measurements_keep_precision_at_utm_scale():
    # Northings near 4e6 are spaced 4.7e-10 m apart, so a 10 m square is good to
    # about 1e-8. A shoelace on the raw coordinates rounds products of about
    # 2e12 (spacing 2.4e-4) and would miss these bounds.
    east, north = 500000.3, 4000000.7
    pts, poly = _ring(
        ((east, north), (east + 10.1, north), (east + 10.1, north + 10.1), (east, north + 10.1))
    )
    assert geo.polygon_area(poly, pts) == pytest.approx(10.1 * 10.1, abs=1e-7)
    assert geo.polygon_perimeter(poly, pts) == pytest.approx(40.4, abs=1e-8)


@pytest.mark.parametrize("radius", [0.0, 1.0, 2.5])
def test_circle_area_and_circumference(radius):
    area = geo.circle_area(radius)
    circumference = geo.circle_circumference(radius)
    assert isinstance(area, np.float64)
    assert isinstance(circumference, np.float64)
    assert area == pytest.approx(math.pi * radius * radius)
    assert circumference == pytest.approx(2.0 * math.pi * radius)


@pytest.mark.parametrize("radius", [-1.0, math.nan, math.inf, -math.inf])
@pytest.mark.parametrize(
    "measure",
    [geo.circle_area, geo.circle_circumference, lambda r: geo.circle_cylinder_volume(r, 1.0)],
    ids=["area", "circumference", "cylinder-volume"],
)
def test_circle_measurements_reject_bad_radius(measure, radius):
    with pytest.raises(ValueError):
        measure(radius)


def test_prism_and_cylinder_volumes():
    pts, poly = _ring(_L_SHAPE[::-1])  # CW input: the volume must stay positive
    prism = geo.polygon_prism_volume(poly, pts, 2.5)
    cylinder = geo.circle_cylinder_volume(2.0, 3.0)
    assert isinstance(prism, np.float64)
    assert isinstance(cylinder, np.float64)
    assert prism == pytest.approx(30.0)
    assert cylinder == pytest.approx(12.0 * math.pi)
    assert geo.circle_cylinder_volume(0.0, 3.0) == 0.0
    # Any positive height is allowed; no tolerance applies.
    assert geo.circle_cylinder_volume(1.0, 1e-9) == pytest.approx(math.pi * 1e-9)


@pytest.mark.parametrize("height", [0.0, -1.0, math.nan, math.inf, -math.inf])
@pytest.mark.parametrize("shape", ["prism", "cylinder"])
def test_volumes_reject_height_that_is_not_positive_and_finite(shape, height):
    pts, poly = _ring(_L_SHAPE)
    with pytest.raises(ValueError, match="^Height must be"):
        if shape == "prism":
            geo.polygon_prism_volume(poly, pts, height)
        else:
            geo.circle_cylinder_volume(1.0, height)


_AZ = DirectionMode.AZIMUTH
_ANG = DirectionMode.ANGLE


@pytest.mark.parametrize(
    ("d_a", "mode_a", "d_b", "mode_b", "expected"),
    [
        (1.2, _AZ, 1.2, _AZ, 0.0),
        (0.4, _AZ, 0.4 + math.pi, _AZ, 0.0),
        (0.3, _AZ, 0.3 + math.pi / 2, _AZ, math.pi / 2),
        (0.0, _AZ, 2.5, _AZ, math.pi - 2.5),
        (0.01, _AZ, 2 * math.pi - 0.01, _AZ, 0.02),
        (0.2, _ANG, 0.9, _ANG, 0.7),
        # Azimuth 30 deg and math angle 60 deg are the same bearing.
        (math.pi / 6, _AZ, math.pi / 3, _ANG, 0.0),
        # Equal stored numbers in different modes: azimuth 30 deg is angle 60 deg.
        (math.pi / 6, _AZ, math.pi / 6, _ANG, math.pi / 6),
    ],
    ids=[
        "parallel",
        "flipped",
        "perpendicular",
        "obtuse-folds",
        "wraps-zero",
        "angle-mode",
        "mixed-agree",
        "mixed-differ",
    ],
)
def test_angle_between_directions_is_unsigned_acute(d_a, mode_a, d_b, mode_b, expected):
    ray_a = _ray("ry_a", "o", d_a, mode_a)
    ray_b = _ray("ry_b", "o", d_b, mode_b)
    for first, second in ((ray_a, ray_b), (ray_b, ray_a)):
        result = geo.angle_between_directions(first, second)
        assert isinstance(result, np.float64)
        assert 0.0 <= result <= math.pi / 2
        assert result == pytest.approx(expected, abs=1e-12)


@pytest.mark.parametrize("mode_b", [_AZ, _ANG], ids=["same-mode", "mixed-mode"])
@pytest.mark.parametrize("flip", [0.0, math.pi], ids=["near-parallel", "near-antiparallel"])
def test_angle_between_directions_recovers_tiny_difference(mode_b, flip):
    # cos(1e-9) rounds to 1.0, so a literal arccos(|cos|) would report 0.
    gap = 1e-9
    bearing = 1.0 + flip + gap
    stored = bearing if mode_b is _AZ else math.pi / 2 - bearing
    result = geo.angle_between_directions(
        _ray("ry_a", "o", 1.0, _AZ), _ray("ry_b", "o", stored, mode_b)
    )
    # Double rounding of the inputs is about 1e-15, far below the 1e-12 bound.
    assert result == pytest.approx(gap, abs=1e-12)


@pytest.mark.parametrize("mode_b", [_AZ, _ANG], ids=["same-mode", "mixed-mode"])
def test_angle_between_directions_near_perpendicular(mode_b):
    # sin is flat here, so arcsin(|cross|) would report exactly pi/2.
    gap = 1e-9
    bearing = 1.0 + math.pi / 2 - gap
    stored = bearing if mode_b is _AZ else math.pi / 2 - bearing
    result = geo.angle_between_directions(
        _ray("ry_a", "o", 1.0, _AZ), _ray("ry_b", "o", stored, mode_b)
    )
    assert math.pi / 2 - result == pytest.approx(gap, abs=1e-12)


def test_angle_between_directions_accepts_every_bearing_type_and_ignores_elevation():
    common = {"name": "n", **_elevated_kwargs(0.25)}
    line = Line(id="ln", point_a_id="a", point_b_id="b", **common)
    ray = Ray(id="ry", origin_id="a", **{**common, "direction": 0.75, "elevation": 1.2})
    vector = Vector(
        id="vc",
        origin_id="a",
        length=1.0,
        endpoint_id=None,
        **{**common, "direction": 0.75, "elevation": -1.0},
    )
    tangent = Tangent(
        id="tg",
        shape_id="ba_001",
        shape_type="ball",
        point_id="a",
        **{**common, "elevation": 0.6},
    )
    assert geo.angle_between_directions(line, ray) == pytest.approx(0.5)
    assert geo.angle_between_directions(vector, tangent) == pytest.approx(0.5)
    assert geo.angle_between_directions(ray, vector) == pytest.approx(0.0, abs=1e-12)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize("position", [0, 1], ids=["first", "second"])
def test_angle_between_directions_rejects_non_finite_direction(position, bad):
    rays = [_ray("ry_a", "o", 0.0), _ray("ry_b", "o", 1.0)]
    rays[position].direction = bad  # bypasses the constructor's own check
    with pytest.raises(ValueError):
        geo.angle_between_directions(*rays)


@pytest.mark.parametrize("order", [1, -1], ids=["ccw", "cw"])
@pytest.mark.parametrize(
    ("width", "depth", "tolerance"),
    [
        # Coordinates here are spaced up to 1.9e-9 m apart, so each side is off by
        # at most that and the area by about (width + depth) times it.
        (0.5, 0.25, 1e-8),
        (0.01, 0.01, 1e-9),
    ],
    ids=["half-by-quarter-metre", "one-centimetre"],
)
def test_area_of_small_polygon_at_large_utm_coordinates(width, depth, tolerance, order):
    # A shoelace on raw coordinates cancels products near 8e12 (spaced about
    # 1e-3 apart): it gave 0.127 for the first case and 0, falsely degenerate,
    # for the second.
    east, north = 833978.7, 9300000.3
    corners = (
        (east, north),
        (east + width, north),
        (east + width, north + depth),
        (east, north + depth),
    )
    pts, poly = _ring(corners[::order])
    expected = width * depth
    assert geo.signed_area(poly, pts) == pytest.approx(order * expected, abs=tolerance)
    assert geo.polygon_area(poly, pts) == pytest.approx(expected, abs=tolerance)
