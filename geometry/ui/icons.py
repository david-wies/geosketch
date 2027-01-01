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

"""Toolbar icons, drawn with matplotlib into PNG data for ``tk.PhotoImage``.

The icons are line drawings on a 24 by 24 grid with the origin at the top left. Drawing
them keeps image files out of the wheel and avoids font glyphs, which depend on the
installed fonts.
"""

import functools
import io
from collections.abc import Sequence

import numpy as np
from matplotlib.artist import Artist
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Circle

NORMAL_COLOR = "#222222"
DISABLED_COLOR = "#959595"
BADGE_COLOR = "#c0392b"

_GRID = 24
_DPI = 100
_STROKE = 2.0

Point2 = tuple[float, float]


def _arc(center: Point2, radius: float, start: float, stop: float) -> list[Point2]:
    """Points on a circle from `start` to `stop` degrees, clockwise on the screen."""
    angles = np.radians(np.linspace(start, stop, 48))
    x = center[0] + radius * np.cos(angles)
    y = center[1] + radius * np.sin(angles)
    return list(zip(x.tolist(), y.tolist(), strict=True))


def _gear() -> list[Point2]:
    points: list[Point2] = []
    for tooth in range(8):
        for offset, radius in ((-15, 7.2), (-9, 10), (9, 10), (15, 7.2)):
            angle = np.radians(45 * tooth + offset)
            points.append((12 + radius * float(np.cos(angle)), 12 + radius * float(np.sin(angle))))
    return [*points, points[0]]


def _undo_strokes() -> list[list[Point2]]:
    return [
        [(9, 4), (4, 9), (9, 14)],
        [(4, 9), *_arc((14.5, 14), 5, -90, 90), (9, 19)],
    ]


def _refresh_strokes(center: Point2, radius: float) -> list[list[Point2]]:
    x, y = center
    corner = (x + radius, y - radius / 2)
    return [
        [*_arc(center, radius, 0, 315), corner],
        [(corner[0], y - radius - 1), corner, (x + radius / 3, corner[1])],
    ]


def _strokes(name: str) -> list[list[Point2]]:
    """The polylines of the icon called `name`."""
    match name:
        case "open":
            return [[(3, 19), (3, 5), (9, 5), (11.5, 8), (21, 8), (21, 19), (3, 19)]]
        case "save":
            return [
                [(4, 4), (16, 4), (20, 8), (20, 20), (4, 20), (4, 4)],
                [(8, 4), (8, 9), (15, 9), (15, 4)],
                [(7, 20), (7, 13), (17, 13), (17, 20)],
            ]
        case "undo":
            return _undo_strokes()
        case "redo":
            return [[(_GRID - x, y) for x, y in line] for line in _undo_strokes()]
        case "refresh":
            return _refresh_strokes((12, 12), 8.5)
        case "refresh_stale":
            # Smaller and up to the left, to leave room for the badge.
            return _refresh_strokes((10, 11), 7.5)
        case "pan":
            return [
                [(12, 3), (12, 21)],
                [(3, 12), (21, 12)],
                [(9, 6), (12, 3), (15, 6)],
                [(9, 18), (12, 21), (15, 18)],
                [(6, 9), (3, 12), (6, 15)],
                [(18, 9), (21, 12), (18, 15)],
            ]
        case "zoom":
            return [
                _arc((10, 10), 7, 0, 360),
                [(15, 15), (21, 21)],
                [(7, 10), (13, 10)],
                [(10, 7), (10, 13)],
            ]
        case "options":
            return [_gear(), _arc((12, 12), 3, 0, 360)]
        case _:
            raise ValueError(f"unknown icon: {name!r}")


@functools.cache
def icon_png(name: str, size: int, color: str = NORMAL_COLOR) -> bytes:
    """Return an icon as PNG data of `size` by `size` pixels on a transparent background.

    Parameters
    ----------
    name : str
        One of ``open``, ``save``, ``undo``, ``redo``, ``refresh``, ``refresh_stale``
        (with a badge dot), ``pan``, ``zoom`` or ``options``.
    size : int
        Width and height in pixels.
    color : str, optional
        Stroke colour. The badge keeps its own colour.

    Raises
    ------
    ValueError
        If `name` is not an icon.
    """
    strokes = _strokes(name)
    figure = Figure(figsize=(size / _DPI, size / _DPI), dpi=_DPI)
    axes = figure.add_axes((0.0, 0.0, 1.0, 1.0))
    axes.set_xlim(0, _GRID)
    axes.set_ylim(_GRID, 0)
    axes.set_axis_off()
    width = _STROKE * size / _GRID * 72 / _DPI
    artists: Sequence[Artist] = [
        Line2D(
            [x for x, _ in line],
            [y for _, y in line],
            color=color,
            linewidth=width,
            solid_capstyle="round",
            solid_joinstyle="round",
        )
        for line in strokes
    ]
    if name == "refresh_stale":
        artists = [*artists, Circle((18.5, 18.5), 5, color=BADGE_COLOR, linewidth=0)]
    for artist in artists:
        axes.add_artist(artist)
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png", dpi=_DPI, transparent=True)
    return buffer.getvalue()


def icon_size(pixels_per_inch: float) -> int:
    """The icon size in pixels for a screen density: 20 pixels at 96 per inch."""
    return max(20, round(20 * pixels_per_inch / 96))
