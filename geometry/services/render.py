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

"""Turn model objects into drawing instructions for the 2D canvas.

A :class:`RenderInstruction` names a primitive, its coordinates and its style.
The canvas creates the matplotlib artist, so nothing here imports matplotlib and
the result can be tested without a display.

:func:`build_2d_instructions` describes the whole scene and
:func:`build_2d_highlight` only the selected object, so that a selection change
can be blitted over the saved scene. Altitude is ignored throughout.

Constants
---------
DEFAULT_MARKER_SIZE : float
    Point marker diameter, in typographic points.
DEFAULT_STROKE_WIDTH : float
    Line and outline width, in typographic points.
HIGHLIGHT_COLOR : str
    Stroke colour of the selected object.
HIGHLIGHT_SCALE : float
    How much wider a stroke, or larger a marker, is when selected.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from geometry.models import GeoObject
from geometry.models.ball import Ball
from geometry.models.circle import Circle
from geometry.models.common import ElevatedObject
from geometry.models.cylinder import Cylinder
from geometry.models.line import Line
from geometry.models.point import Point
from geometry.models.polygon import Polygon
from geometry.models.ray import Ray
from geometry.models.solid import Solid
from geometry.models.tangent import Tangent
from geometry.models.vector import Vector
from geometry.services.geometry import cylinder_axis_vector, horizontal_unit_vector
from geometry.utils.constants import EPS_DISTANCE

__all__ = [
    "DEFAULT_MARKER_SIZE",
    "DEFAULT_STROKE_WIDTH",
    "HIGHLIGHT_COLOR",
    "HIGHLIGHT_SCALE",
    "RenderInstruction",
    "RenderKind",
    "build_2d_highlight",
    "build_2d_instructions",
]

DEFAULT_MARKER_SIZE: float = 6.0
DEFAULT_STROKE_WIDTH: float = 2.0
HIGHLIGHT_COLOR: str = "#ff6d00"
HIGHLIGHT_SCALE: float = 2.0

_ARROW_HEAD_SCALE = 12.0
# Larger than a Point marker, to show as a ring around the Point it starts from.
_VERTICAL_MARKER_SIZE = 1.75 * DEFAULT_MARKER_SIZE

# Set on every instruction, because the default order differs between the
# matplotlib artist classes.
_Z_SURFACE = 1.0
_Z_STROKE = 2.0
_Z_VERTICAL = 2.5
_Z_MARKER = 3.0
_Z_HIGHLIGHT = 4.0

RenderKind = Literal["point", "line", "ray", "segment", "arrow", "polygon", "arc"]


@dataclass(frozen=True, eq=False)
class RenderInstruction:
    """One primitive to draw for one object.

    Instructions compare by identity, because comparing arrays gives no single
    truth value.

    Fields
    ------
    kind : RenderKind
        What ``coords`` describe:

        - ``"point"``: the position of one marker.
        - ``"line"``: two points of a line to extend across the viewport.
        - ``"ray"``: the origin, and a second point to extend the ray through.
        - ``"segment"``: the two ends of a stroke that is not extended.
        - ``"arrow"``: the tail and the tip.
        - ``"polygon"``: the vertices, without repeating the first.
        - ``"arc"``: the centre of a full circle; the radius is in ``style``.
    coords : numpy.ndarray
        ``float64`` array of shape ``(N, 2)`` in ``(easting, northing)`` order.
    style : dict[str, Any]
        Keyword arguments for the matplotlib artist: ``FancyArrowPatch`` for
        ``"arrow"``, ``patches.Polygon`` for ``"polygon"``, ``patches.Circle``
        for ``"arc"`` and ``Line2D`` for the rest.
    obj_id : str
        ID of the object this draws. An object may have several instructions.
    highlight : bool
        Whether this marks the selection instead of drawing the object itself.
    """

    kind: RenderKind
    coords: np.ndarray
    style: dict[str, Any]
    obj_id: str
    highlight: bool = False


def build_2d_instructions(
    objects: Mapping[str, GeoObject],
    points: Mapping[str, Point],
    selected_id: str | None = None,
) -> list[RenderInstruction]:
    """Describe every visible object, followed by the selection highlight.

    Parameters
    ----------
    objects : Mapping[str, GeoObject]
        The object store. Objects are drawn in its order.
    points : Mapping[str, Point]
        Every Point of the store by ID, hidden ones included.
    selected_id : str | None, optional
        ID of the selected object. It adds the highlight and changes nothing
        else.

    Returns
    -------
    list[RenderInstruction]
        New instructions that share no data with the model.

    Raises
    ------
    KeyError
        If drawing a visible object needs a Point or Solid layer that is missing.
    TypeError
        If a Solid has no Polygon layer, or a layer before its first Polygon is
        not a Point.
    ValueError
        If an object is not one of the ten supported types.
    """
    scene = [
        instruction
        for obj in objects.values()
        if obj.visibility
        for instruction in _object_instructions(obj, objects, points)
    ]
    return scene + build_2d_highlight(objects, points, selected_id)


def build_2d_highlight(
    objects: Mapping[str, GeoObject],
    points: Mapping[str, Point],
    selected_id: str | None,
) -> list[RenderInstruction]:
    """Describe only the highlight of the selected object.

    The highlight repeats the object's own instructions in the accent colour,
    with a wider stroke or larger marker, unfilled and fully opaque. It therefore
    shows even on a nearly transparent object, and hides nothing inside it.

    Returns
    -------
    list[RenderInstruction]
        Empty if ``selected_id`` is ``None``, unknown, or names a hidden object.

    Raises
    ------
    KeyError, TypeError, ValueError
        As for :func:`build_2d_instructions`, for the selected object.
    """
    selected = None if selected_id is None else objects.get(selected_id)
    if selected is None or not selected.visibility:
        return []
    return [
        _highlighted(instruction) for instruction in _object_instructions(selected, objects, points)
    ]


def _object_instructions(
    obj: GeoObject, objects: Mapping[str, GeoObject], points: Mapping[str, Point]
) -> list[RenderInstruction]:
    """Describe one object, ignoring its visibility and the selection."""
    match obj:
        case Point():
            return [_marker(obj, _coords([obj]), obj.color)]
        case Line():
            ends = _coords([points[obj.point_a_id], points[obj.point_b_id]])
            return [_directed("line", obj, ends, obj.line_color)]
        case Ray():
            return [_directed("ray", obj, _unit_step(obj, points[obj.origin_id]), obj.line_color)]
        case Tangent():
            return [_directed("line", obj, _unit_step(obj, points[obj.point_id]), obj.line_color)]
        case Vector():
            return [_directed("arrow", obj, _vector_ends(obj, points), obj.line_color)]
        case Polygon():
            return [_polygon(obj, obj, points)]
        case Circle() | Ball():
            return [_circle(obj, points[obj.center_id])]
        case Cylinder():
            return _cylinder(obj, points[obj.base_center_id])
        case Solid():
            return [_polygon(obj, _first_polygon_layer(obj, objects), points)]
        case _:
            raise ValueError(f"cannot render {obj.id!r}: unsupported type {type(obj).__name__}")


def _coords(points: Iterable[Point]) -> np.ndarray:
    """``(easting, northing)`` rows of ``points``, in the given order."""
    return np.array([(p.easting, p.northing) for p in points], dtype=np.float64)


def _unit_step(obj: Ray | Tangent, start: Point) -> np.ndarray:
    """``start``, and the point one horizontal metre along the bearing of ``obj``.

    Both rows are ``start`` when ``obj`` is vertical: a metre along it moves no
    more than ``EPS_DISTANCE`` horizontally, so its bearing may be rounding noise.
    """
    ends = _coords([start, start])
    if math.cos(obj.elevation) > EPS_DISTANCE:
        ends[1] += horizontal_unit_vector(obj)
    return ends


def _vector_ends(vector: Vector, points: Mapping[str, Point]) -> np.ndarray:
    """Origin and endpoint of ``vector``, projected onto the horizontal plane."""
    origin = points[vector.origin_id]
    if vector.endpoint_id is not None:
        return _coords([origin, points[vector.endpoint_id]])
    ends = _coords([origin, origin])
    ends[1] += vector.length * math.cos(vector.elevation) * horizontal_unit_vector(vector)
    return ends


def _has_length(ends: np.ndarray) -> bool:
    """Whether the two rows of ``ends`` are distinguishable positions."""
    return math.dist(ends[0], ends[1]) > EPS_DISTANCE


def _directed(
    kind: Literal["line", "ray", "arrow"], obj: ElevatedObject, ends: np.ndarray, color: str
) -> RenderInstruction:
    """Draw ``obj`` along ``ends``, or as a marker if it is vertical.

    A vertical object has no direction in the plane. Its marker is larger than
    that of a Point and drawn below it, so that both stay visible.
    """
    if not _has_length(ends):
        marker = _marker(obj, ends[:1], color)
        marker.style.update(markersize=_VERTICAL_MARKER_SIZE, zorder=_Z_VERTICAL)
        return marker
    style = _stroke_style(obj, color)
    if kind == "arrow":
        # Without the zero shrink, matplotlib stops the arrow short of its ends.
        style |= {
            "arrowstyle": "-|>",
            "mutation_scale": _ARROW_HEAD_SCALE,
            "shrinkA": 0.0,
            "shrinkB": 0.0,
        }
    return RenderInstruction(kind, ends, style, obj.id)


def _marker(obj: GeoObject, position: np.ndarray, color: str) -> RenderInstruction:
    """A round marker at ``position``, an array of shape ``(1, 2)``."""
    style = {
        "color": color,
        "alpha": obj.alpha,
        "marker": "o",
        "markersize": DEFAULT_MARKER_SIZE,
        "zorder": _Z_MARKER,
    }
    return RenderInstruction("point", position, style, obj.id)


def _stroke_style(obj: GeoObject, color: str) -> dict[str, Any]:
    return {
        "color": color,
        "alpha": obj.alpha,
        "linewidth": DEFAULT_STROKE_WIDTH,
        "zorder": _Z_STROKE,
    }


def _surface_style(obj: Polygon | Circle | Ball | Cylinder | Solid) -> dict[str, Any]:
    # A mitered corner, the default, may reach any distance beyond its vertex. The
    # canvas must know how far a highlight reaches, and the highlight must cover
    # the outline, so both have round corners.
    return {
        "joinstyle": "round",
        "edgecolor": obj.line_color,
        "facecolor": obj.fill_color,
        "alpha": obj.alpha,
        "linewidth": DEFAULT_STROKE_WIDTH,
        "zorder": _Z_SURFACE,
    }


def _polygon(
    obj: Polygon | Solid, outline: Polygon, points: Mapping[str, Point]
) -> RenderInstruction:
    """Draw ``outline`` in the style of ``obj``, with the vertices as stored.

    The facets of a 3D hull may be clockwise on purpose, so nothing is re-wound.
    """
    vertices = _coords(points[point_id] for point_id in outline.point_ids)
    return RenderInstruction("polygon", vertices, _surface_style(obj), obj.id)


def _circle(obj: Circle | Ball | Cylinder, center: Point) -> RenderInstruction:
    style = _surface_style(obj) | {"radius": obj.radius}
    return RenderInstruction("arc", _coords([center]), style, obj.id)


def _cylinder(cylinder: Cylinder, base_center: Point) -> list[RenderInstruction]:
    """The base circle, and the dashed axis unless it projects to a point."""
    instructions = [_circle(cylinder, base_center)]
    axis = _coords([base_center, base_center])
    axis[1] += cylinder.height * cylinder_axis_vector(cylinder)[:2]
    if _has_length(axis):
        style = _stroke_style(cylinder, cylinder.line_color) | {"linestyle": "--"}
        instructions.append(RenderInstruction("segment", axis, style, cylinder.id))
    return instructions


def _first_polygon_layer(solid: Solid, objects: Mapping[str, GeoObject]) -> Polygon:
    """The first Polygon layer of ``solid``, the lowest one in an ordered stack.

    A nadir Point may come before it. The facets of a 3D hull are unordered, so
    for such a Solid this is not its outline.

    Raises
    ------
    KeyError
        If the layer is absent from ``objects``.
    TypeError
        If the layer is neither a Point nor a Polygon, or no layer is a Polygon.
    """
    for layer_id in solid.layers:
        layer = objects[layer_id]
        if isinstance(layer, Polygon):
            return layer
        if not isinstance(layer, Point):
            raise TypeError(f"layer {layer_id!r} of {solid.id!r} is a {type(layer).__name__}")
    raise TypeError(f"solid {solid.id!r} has no Polygon layer")


def _highlighted(instruction: RenderInstruction) -> RenderInstruction:
    """Restyle an instruction as the selection highlight."""
    style = instruction.style | {"alpha": 1.0, "zorder": _Z_HIGHLIGHT}
    if instruction.kind in ("polygon", "arc"):
        style |= {"edgecolor": HIGHLIGHT_COLOR, "facecolor": "none"}
    else:
        style["color"] = HIGHLIGHT_COLOR
    if instruction.kind == "point":
        style |= {"fillstyle": "none", "markeredgewidth": DEFAULT_STROKE_WIDTH}
        style["markersize"] *= HIGHLIGHT_SCALE
    else:
        style["linewidth"] *= HIGHLIGHT_SCALE
    return dataclasses.replace(instruction, style=style, highlight=True)
