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

"""Model builders shared by the test suites."""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable, Sequence

from geometry.models import GeoObject
from geometry.models.ball import Ball
from geometry.models.circle import Circle
from geometry.models.common import DirectionMode, DirectionUnits
from geometry.models.cylinder import Cylinder
from geometry.models.line import Line
from geometry.models.point import Point
from geometry.models.polygon import Polygon
from geometry.models.ray import Ray
from geometry.models.solid import Solid
from geometry.models.tangent import Tangent
from geometry.models.vector import Vector


def pt(
    pid: str,
    easting: float,
    northing: float,
    altitude: float = 0.0,
    *,
    parent_ids: tuple[str, str] | None = None,
) -> Point:
    return Point(
        id=pid,
        name=pid,
        alpha=1.0,
        visibility=True,
        easting=float(easting),
        northing=float(northing),
        altitude=float(altitude),
        color="#000000",
        parent_ids=parent_ids,
    )


def poly(pid: str, point_ids: Sequence[str], name: str = "poly") -> Polygon:
    return Polygon(
        id=pid,
        name=name,
        alpha=1.0,
        visibility=True,
        point_ids=tuple(point_ids),
        is_convex=False,
        line_color="#000000",
        fill_color="#cccccc",
    )


def ring(
    coords: Sequence[tuple[float, float]], altitudes: Sequence[float] | None = None
) -> tuple[dict[str, Point], Polygon]:
    """Points and a Polygon visiting ``coords`` in the given order."""
    heights = altitudes or [0.0] * len(coords)
    pts = {f"m{i}": pt(f"m{i}", e, n, z) for i, ((e, n), z) in enumerate(zip(coords, heights))}
    return pts, poly("pg_m", list(pts))


def rectangle(
    east: float, north: float, width: float, depth: float
) -> tuple[tuple[float, float], ...]:
    """Corners of an axis-aligned rectangle, counter-clockwise from the south-west."""
    return (
        (east, north),
        (east + width, north),
        (east + width, north + depth),
        (east, north + depth),
    )


def elevated_kwargs(direction: float = 0.0, mode: DirectionMode = DirectionMode.AZIMUTH) -> dict:
    """Common envelope + direction kwargs shared by the elevated-object builders."""
    return {
        "alpha": 1.0,
        "visibility": True,
        "direction": float(direction),
        "elevation": 0.0,
        "direction_mode": mode,
        "direction_units": DirectionUnits.RADIANS,
        "line_color": "#000000",
        "fill_color": "#cccccc",
    }


def ray(
    pid: str,
    origin_id: str,
    direction: float,
    mode: DirectionMode = DirectionMode.AZIMUTH,
) -> Ray:
    return Ray(id=pid, name=pid, origin_id=origin_id, **elevated_kwargs(direction, mode))


def line(pid: str, point_a_id: str, point_b_id: str) -> Line:
    return Line(id=pid, name=pid, point_a_id=point_a_id, point_b_id=point_b_id, **elevated_kwargs())


_SHAPE = {"alpha": 1.0, "visibility": True, "line_color": "#000000", "fill_color": "#cccccc"}


def _scene_points_and_shapes(mint: Callable[[str], str]) -> list[GeoObject]:
    """The Points, Polygon, Lines and intersection Point of :func:`full_scene`."""
    points = [pt(mint("pt"), e, n) for e, n in rectangle(0.0, 0.0, 10.0, 10.0)]
    points += [pt(mint("pt"), 10.0, 5.0), pt(mint("pt"), 5.0, 5.0, 8.0)]
    ids = [point.id for point in points[:4]]
    square = dataclasses.replace(poly(mint("pg"), ids, "square"), is_convex=True)
    rising = dataclasses.replace(line(mint("ln"), ids[0], ids[2]), direction=math.pi / 4)
    falling = dataclasses.replace(line(mint("ln"), ids[1], ids[3]), direction=7 * math.pi / 4)
    crossing = pt(mint("pt"), 5.0, 5.0, parent_ids=(rising.id, falling.id))
    return [*points, square, rising, falling, crossing]


def _cylinder(obj_id: str, base_center_id: str) -> Cylinder:
    return Cylinder(
        id=obj_id,
        name="cylinder",
        base_center_id=base_center_id,
        radius=1.0,
        height=4.0,
        axis_mode="vertical",
        axis_azimuth=0.0,
        axis_elevation=math.pi / 2,
        direction_mode=DirectionMode.AZIMUTH,
        direction_units=DirectionUnits.DEGREES,
        **_SHAPE,
    )


def full_scene(mint: Callable[[str], str]) -> list[GeoObject]:
    """All ten object types and an intersection Point, each after what it refers to.

    A 10 m square (the first four objects, counter-clockwise from the origin), its
    two diagonals crossing at (5, 5), and one object of every other type.

    Parameters
    ----------
    mint : Callable[[str], str]
        Returns the next ID for a prefix, for example ``Project.next_id``.
    """
    base = _scene_points_and_shapes(mint)
    origin, east, far = (obj.id for obj in base[:3])
    surface, apex, square, crossing = (base[i].id for i in (4, 5, 6, 9))
    vector = Vector(
        id=mint("vc"),
        name="diagonal",
        origin_id=origin,
        endpoint_id=far,
        length=math.hypot(10.0, 10.0),
        **elevated_kwargs(math.pi / 4),
    )
    circle = Circle(id=mint("ci"), name="circle", center_id=crossing, radius=5.0, **_SHAPE)
    ball = Ball(id=mint("ba"), name="ball", center_id=origin, radius=2.0, **_SHAPE)
    cylinder = _cylinder(mint("cy"), east)
    solid = Solid(id=mint("so"), name="pyramid", layers=(square, apex), **_SHAPE)
    # Due East of the centre, so the tangent runs North-South.
    tangent = Tangent(
        id=mint("tg"),
        name="tangent",
        shape_id=circle.id,
        shape_type="circle",
        point_id=surface,
        **elevated_kwargs(math.pi),
    )
    return [
        *base,
        ray(mint("ry"), origin, math.pi / 2),
        vector,
        circle,
        ball,
        cylinder,
        solid,
        tangent,
    ]
