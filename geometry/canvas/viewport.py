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

"""Extents of the 2D view: clipping, fitting, zooming and aspect ratio.

Pure functions on ``(easting, northing)`` coordinates in metres. Nothing here
imports matplotlib or tkinter, so the view arithmetic can be tested without a
display.

Constants
---------
EMPTY_SCENE_EXTENT : Extent
    What to show when the scene has nothing to fit.
MIN_SPAN, MAX_SPAN : float
    Smallest and largest width or height of a view, in metres.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Literal, NamedTuple

import numpy as np

from geometry.services.render import RenderInstruction

__all__ = [
    "EMPTY_SCENE_EXTENT",
    "MAX_SPAN",
    "MIN_SPAN",
    "Extent",
    "clip_to_extent",
    "expand_to_aspect",
    "fit_extent",
    "limit_spans",
    "scene_extent",
    "zoom_extent",
]

MIN_SPAN: float = 1e-2
MAX_SPAN: float = 1e9

# At UTM coordinates this is well below MIN_SPAN. It matters only for far larger
# coordinates, where float64 cannot resolve MIN_SPAN.
_MIN_RELATIVE_SPAN = 1e-10

_FIT_MARGIN = 0.05
_POINT_SPAN = 100.0


class Extent(NamedTuple):
    """An axis-aligned rectangle in metres.

    Fields
    ------
    east_min, north_min, east_max, north_max : float
        The south-west and the north-east corner.
    """

    east_min: float
    north_min: float
    east_max: float
    north_max: float


EMPTY_SCENE_EXTENT = Extent(0.0, 0.0, 1000.0, 1000.0)


def clip_to_extent(
    coords: np.ndarray, kind: Literal["line", "ray"], extent: Extent
) -> np.ndarray | None:
    """Return the part of an infinite line or a ray inside ``extent``.

    Uses the Liang-Barsky algorithm: each side of the rectangle narrows the
    range of the parameter ``t`` in ``start + t * direction``. The range starts
    as all real numbers for a line and as ``t >= 0`` for a ray.

    Parameters
    ----------
    coords : numpy.ndarray
        Two points, shape ``(2, 2)``. A ray starts at the first and passes
        through the second.
    kind : {"line", "ray"}
        Whether the object extends beyond the first point.
    extent : Extent
        The rectangle to clip to.

    Returns
    -------
    numpy.ndarray | None
        The two ends, a ``float64`` array of shape ``(2, 2)`` in the direction of
        ``coords``. None if nothing is inside, or if the two points are equal.
    """
    start = coords[0].astype(np.float64)
    direction = coords[1] - start
    length = math.hypot(*direction)
    if length == 0.0:
        return None
    direction = direction / length
    t_min, t_max = (-math.inf if kind == "line" else 0.0), math.inf
    for axis, low, high in (
        (0, extent.east_min, extent.east_max),
        (1, extent.north_min, extent.north_max),
    ):
        if direction[axis] == 0.0:
            if not low <= start[axis] <= high:
                return None
            continue
        bounds = sorted(((side - start[axis]) / direction[axis]) for side in (low, high))
        t_min, t_max = max(t_min, bounds[0]), min(t_max, bounds[1])
    if t_min > t_max:
        return None
    return np.array([start + t_min * direction, start + t_max * direction], dtype=np.float64)


def scene_extent(instructions: Iterable[RenderInstruction]) -> Extent | None:
    """Return the smallest extent that holds every instruction, or None if there is none.

    A circle counts with its radius. A line counts with the two points that define
    it, and a ray with its origin only, because its second point just gives the
    direction.
    """
    corners: list[np.ndarray] = []
    for instruction in instructions:
        coords = instruction.coords
        if instruction.kind == "arc":
            radius = instruction.style["radius"]
            corners += [coords - radius, coords + radius]
        elif instruction.kind == "ray":
            corners.append(coords[:1])
        else:
            corners.append(coords)
    if not corners:
        return None
    rows = np.concatenate(corners)
    return Extent(*map(float, (*rows.min(axis=0), *rows.max(axis=0))))


def fit_extent(scene: Extent | None) -> Extent:
    """Return the view that shows ``scene`` with a margin of 5 % on every side.

    An empty scene gives :data:`EMPTY_SCENE_EXTENT`. A scene without any size,
    such as a single Point, is shown in the middle of a view 100 m wide.
    """
    if scene is None:
        return EMPTY_SCENE_EXTENT
    if max(_spans(scene)) < MIN_SPAN:
        return _around_center(scene, _POINT_SPAN, _POINT_SPAN)
    return limit_spans(zoom_extent(scene, 1.0 + 2.0 * _FIT_MARGIN))


def zoom_extent(extent: Extent, scale: float) -> Extent:
    """Scale ``extent`` about its centre; ``scale`` below 1 zooms in."""
    width, height = _spans(extent)
    return _around_center(extent, width * scale, height * scale)


def limit_spans(extent: Extent) -> Extent:
    """Keep the width and height within the range that can be drawn.

    The centre stays where it is. Beyond this range ticks and pixel positions
    lose their float64 precision.
    """
    center = max(abs(value) for value in _center(extent))
    smallest = max(MIN_SPAN, _MIN_RELATIVE_SPAN * center)
    largest = max(MAX_SPAN, smallest)
    width, height = (min(max(span, smallest), largest) for span in _spans(extent))
    if (width, height) == _spans(extent):
        return extent
    return _around_center(extent, width, height)


def expand_to_aspect(extent: Extent, ratio: float) -> Extent:
    """Widen or heighten ``extent`` until ``height / width`` equals ``ratio``.

    The result has the same centre and always contains ``extent``.
    """
    width, height = _spans(extent)
    return _around_center(extent, max(width, height / ratio), max(height, width * ratio))


def _spans(extent: Extent) -> tuple[float, float]:
    return extent.east_max - extent.east_min, extent.north_max - extent.north_min


def _center(extent: Extent) -> tuple[float, float]:
    # Halved before adding, so that huge coordinates do not overflow.
    return (
        extent.east_min / 2 + extent.east_max / 2,
        extent.north_min / 2 + extent.north_max / 2,
    )


def _around_center(extent: Extent, width: float, height: float) -> Extent:
    east, north = _center(extent)
    return Extent(east - width / 2, north - height / 2, east + width / 2, north + height / 2)
