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

from collections.abc import Sequence

from geometry.models.common import DirectionMode, DirectionUnits
from geometry.models.line import Line
from geometry.models.point import Point
from geometry.models.polygon import Polygon
from geometry.models.ray import Ray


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
