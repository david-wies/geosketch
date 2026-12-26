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

"""A project document and matching models holding all ten object types."""

from __future__ import annotations

import math
from typing import Any, get_args

from geometry.models import (
    Ball,
    Circle,
    Cylinder,
    DirectionMode,
    DirectionUnits,
    GeoObject,
    Line,
    Point,
    Polygon,
    Ray,
    Solid,
    Tangent,
    Vector,
)
from geometry.models.common import ObjectType
from geometry.persistence.serializer import ProjectData, ProjectMetadata

OBJECT_TYPES: tuple[str, ...] = get_args(ObjectType)

# One object of each type in both the document and the models.
ID_OF_TYPE = {
    "point": "pt_001",
    "line": "ln_001",
    "polygon": "pg_001",
    "ray": "ry_001",
    "vector": "vc_001",
    "circle": "ci_001",
    "ball": "ba_001",
    "cylinder": "cy_001",
    "solid": "so_001",
    "tangent": "tg_001",
}


def _entry(
    obj_id: str, type_name: str, properties: dict[str, Any], alpha: float = 1.0
) -> dict[str, Any]:
    colors = (
        {"color": "#FF0000"}
        if type_name == "point"
        else {"line_color": "#0000FF", "fill_color": "#99B3FF"}
    )
    return {
        "id": obj_id,
        "type": type_name,
        "name": f"name of {obj_id}",
        **colors,
        "alpha": alpha,
        "visibility": True,
        "properties": properties,
    }


def _bearing(direction: float) -> dict[str, Any]:
    return {
        "direction": direction,
        "elevation": 0.0,
        "direction_mode": "azimuth",
        "direction_units": "radians",
    }


def _place(easting: float, northing: float, altitude: float) -> dict[str, Any]:
    return {"easting": easting, "northing": northing, "altitude": altitude}


def sample_document() -> dict[str, Any]:
    """A new document in the shape of the ``spec/MVP.md`` persistence sample."""
    cylinder = {
        "base_center_id": "pt_002",
        "radius": 25.0,
        "height": 80.0,
        "axis_mode": "vertical",
        "axis_azimuth": 0.0,
        "axis_elevation": 1.5707963267948966,
        "direction_mode": "azimuth",
        "direction_units": "radians",
    }
    vector = {"origin_id": "pt_001", **_bearing(0.7854), "length": 100.0, "endpoint_id": None}
    tangent = {"shape_id": "ci_001", "shape_type": "circle", "point_id": "pt_004"}
    return {
        "version": "1.1",
        "metadata": {
            "created": "2026-05-16T10:30:00Z",
            "lastModified": "2026-05-16T10:45:00Z",
            "title": "My Geometry Project",
            "description": "Project description (optional)",
        },
        "objects": [
            _entry("pt_001", "point", _place(123456.789, 4567890.123, 150.0)),
            _entry("pt_002", "point", _place(123500.0, 4567950.0, 0.0)),
            _entry("pt_003", "point", _place(123450.0, 4567920.0, 0.0)),
            _entry("pt_004", "point", _place(123460.0, 4567930.0, 40.0)),
            _entry(
                "ln_001",
                "line",
                {"point_a_id": "pt_001", "point_b_id": "pt_002", **_bearing(0.7854)},
            ),
            _entry(
                "pg_001",
                "polygon",
                {"point_ids": ["pt_001", "pt_002", "pt_003"], "is_convex": True},
                0.75,
            ),
            _entry("ry_001", "ray", {"origin_id": "pt_001", **_bearing(1.5708)}),
            _entry("vc_001", "vector", vector),
            _entry("ci_001", "circle", {"center_id": "pt_001", "radius": 50.0}),
            _entry("ba_001", "ball", {"center_id": "pt_001", "radius": 40.0}, 0.5),
            _entry("cy_001", "cylinder", cylinder, 0.5),
            _entry("so_001", "solid", {"layers": ["pg_001", "pt_004"]}, 0.6),
            _entry("tg_001", "tangent", {**tangent, **_bearing(2.3562)}),
        ],
    }


def entry_of(document: dict[str, Any], obj_id: str) -> dict[str, Any]:
    """The entry of ``obj_id`` in the document's object list."""
    return next(entry for entry in document["objects"] if entry["id"] == obj_id)


def model_scene() -> dict[str, GeoObject]:
    """Models with non-default values, every optional reference set."""
    looks: dict[str, Any] = {"alpha": 0.25, "visibility": False}
    paint: dict[str, Any] = {**looks, "line_color": "#010203", "fill_color": "#040506"}
    modes: dict[str, Any] = {
        "direction_mode": DirectionMode.ANGLE,
        "direction_units": DirectionUnits.DEGREES,
    }
    aim: dict[str, Any] = {**modes, "direction": 1.25, "elevation": -0.5}
    points: list[GeoObject] = [
        Point(
            id=f"pt_00{n}",
            name=f"P{n}",
            easting=10.5 * n,
            northing=-3.25 * n,
            altitude=7.0 * n,
            color="#ABCDEF",
            **looks,
        )
        for n in range(1, 5)
    ]
    crossing = Point(
        id="pt_005",
        name="crossing",
        easting=1.0,
        northing=2.0,
        color="#ABCDEF",
        parent_ids=("ln_001", "pg_001"),
        **looks,
    )
    others: list[GeoObject] = [
        Line(id="ln_001", name="L", point_a_id="pt_001", point_b_id="pt_002", **aim, **paint),
        Polygon(
            id="pg_001",
            name="G",
            point_ids=("pt_001", "pt_002", "pt_003"),
            is_convex=True,
            **paint,
        ),
        Ray(id="ry_001", name="R", origin_id="pt_002", **aim, **paint),
        Vector(
            id="vc_001",
            name="V",
            origin_id="pt_001",
            length=12.5,
            endpoint_id="pt_003",
            **aim,
            **paint,
        ),
        Circle(id="ci_001", name="C", center_id="pt_002", radius=3.5, **paint),
        Ball(id="ba_001", name="B", center_id="pt_003", radius=4.5, **paint),
        Cylinder(
            id="cy_001",
            name="Y",
            base_center_id="pt_004",
            radius=1.5,
            height=9.0,
            axis_mode="inclined",
            axis_azimuth=2.0,
            axis_elevation=math.pi / 4,
            **modes,
            **paint,
        ),
        Solid(id="so_001", name="S", layers=("pg_001", "pt_004"), **paint),
        Tangent(
            id="tg_001",
            name="T",
            shape_id="ba_001",
            shape_type="ball",
            point_id="pt_004",
            **aim,
            **paint,
        ),
    ]
    return {obj.id: obj for obj in [*points, crossing, *others]}


def project_data(objects: dict[str, GeoObject]) -> ProjectData:
    """A record holding ``objects`` under fixed metadata."""
    metadata = ProjectMetadata(
        title="T",
        created="2026-01-02T03:04:05Z",
        last_modified="2026-01-02T03:04:05Z",
        description="D",
    )
    return ProjectData(objects=objects, metadata=metadata)
