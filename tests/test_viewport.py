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

"""Tests for the view arithmetic in ``geometry.canvas.viewport``."""

from __future__ import annotations

import math
from typing import Any, Literal

import numpy as np
import pytest

from geometry.canvas.viewport import (
    EMPTY_SCENE_EXTENT,
    MAX_SPAN,
    MIN_SPAN,
    Extent,
    clip_to_extent,
    expand_to_aspect,
    fit_extent,
    limit_spans,
    scene_extent,
    zoom_extent,
)
from geometry.services.render import RenderInstruction, RenderKind

BOX = Extent(0.0, 0.0, 10.0, 20.0)


def _clip(kind: Literal["line", "ray"], start: tuple, through: tuple) -> list | None:
    clipped = clip_to_extent(np.array([start, through], dtype=np.float64), kind, BOX)
    return None if clipped is None else clipped.tolist()


def _instruction(kind: RenderKind, coords: list, **style: Any) -> RenderInstruction:
    return RenderInstruction(kind, np.array(coords, dtype=np.float64), style, "x_001")


@pytest.mark.parametrize(
    ("kind", "start", "through", "expected"),
    [
        ("line", (4, 5), (5, 5), [[0, 5], [10, 5]]),
        ("line", (5, 5), (4, 5), [[10, 5], [0, 5]]),
        ("line", (3, 5), (3, 6), [[3, 0], [3, 20]]),
        ("line", (-5, -5), (-4, -4), [[0, 0], [10, 10]]),
        ("ray", (4, 5), (5, 5), [[4, 5], [10, 5]]),
        ("ray", (4, 5), (3, 5), [[4, 5], [0, 5]]),
        ("ray", (-5, 5), (-4, 5), [[0, 5], [10, 5]]),
        # Exactly on the border counts as inside.
        ("line", (0, 5), (0, 6), [[0, 0], [0, 20]]),
        ("line", (-1, 1), (1, -1), [[0, 0], [0, 0]]),
    ],
)
def test_clip_returns_the_part_inside(kind, start, through, expected) -> None:
    assert _clip(kind, start, through) == pytest.approx(np.array(expected, dtype=float))


@pytest.mark.parametrize(
    ("kind", "start", "through"),
    [
        ("line", (11, 0), (11, 1)),
        ("line", (0, 21), (1, 21)),
        ("line", (-2, 0), (0, -2)),
        ("ray", (-5, 5), (-6, 5)),
        ("ray", (5, 21), (5, 22)),
        ("line", (5, 5), (5, 5)),
        ("ray", (5, 5), (5, 5)),
    ],
)
def test_clip_returns_none_when_nothing_is_inside(kind, start, through) -> None:
    assert _clip(kind, start, through) is None


def test_clip_gives_float64_and_keeps_its_input() -> None:
    coords = np.array([[4, 5], [5, 5]])
    clipped = clip_to_extent(coords, "ray", BOX)
    assert clipped is not None
    assert (clipped.dtype, clipped.shape) == (np.float64, (2, 2))
    assert coords.tolist() == [[4, 5], [5, 5]]


def test_clip_is_exact_at_utm_coordinates() -> None:
    view = Extent(448000.0, 4649000.0, 449000.0, 4650000.0)
    clipped = clip_to_extent(
        np.array([[448251.5, 4649776.25], [448252.5, 4649777.25]]), "line", view
    )
    assert clipped is not None
    assert clipped[:, 1] - clipped[:, 0] == pytest.approx(4649776.25 - 448251.5, abs=1e-6)
    assert clipped[1, 1] == pytest.approx(4650000.0, abs=1e-6)


def test_scene_extent_of_nothing_is_none() -> None:
    assert scene_extent([]) is None


def test_scene_extent_counts_the_radius_of_a_circle() -> None:
    assert scene_extent([_instruction("arc", [[5, 7]], radius=3.0)]) == (2, 4, 8, 10)


def test_scene_extent_ignores_the_direction_point_of_a_ray() -> None:
    assert scene_extent([_instruction("ray", [[5, 7], [6, 7]])]) == (5, 7, 5, 7)


def test_scene_extent_covers_every_instruction() -> None:
    scene = [
        _instruction("point", [[1, 2]]),
        _instruction("line", [[-4, 3], [0, 0]]),
        _instruction("polygon", [[0, 0], [9, 0], [0, 30]]),
    ]
    assert scene_extent(scene) == (-4, 0, 9, 30)


def test_fit_adds_a_margin() -> None:
    assert fit_extent(Extent(100, 200, 200, 400)) == pytest.approx((95, 190, 205, 410))


def test_fit_of_a_single_position_is_centred_on_it() -> None:
    assert fit_extent(Extent(7, 9, 7, 9)) == (-43, -41, 57, 59)


def test_fit_of_a_flat_scene_has_a_height() -> None:
    view = fit_extent(Extent(0, 5, 100, 5))
    assert view.north_min < 5 < view.north_max


def test_fit_of_an_empty_scene_is_the_default_view() -> None:
    assert fit_extent(None) == EMPTY_SCENE_EXTENT


def test_zoom_keeps_the_centre() -> None:
    assert zoom_extent(BOX, 0.5) == (2.5, 5, 7.5, 15)


@pytest.mark.parametrize("ratio", [0.25, 1.0, 2.0, 5.0])
def test_expand_to_aspect_contains_the_original(ratio) -> None:
    result = expand_to_aspect(BOX, ratio)
    width, height = result.east_max - result.east_min, result.north_max - result.north_min
    assert height / width == pytest.approx(ratio)
    assert result.east_min <= 0 and result.north_min <= 0
    assert result.east_max >= 10 and result.north_max >= 20
    assert (result.east_min + result.east_max, result.north_min + result.north_max) == (10, 20)


def test_limit_spans_keeps_an_ordinary_view_exactly() -> None:
    assert limit_spans(BOX) is BOX


def test_limit_spans_stops_zooming_in_and_out() -> None:
    small = limit_spans(Extent(5.0, 5.0, 5.0 + 1e-6, 5.0))
    assert small.east_max - small.east_min == pytest.approx(MIN_SPAN)
    assert small.north_max - small.north_min == pytest.approx(MIN_SPAN)
    large = limit_spans(Extent(-1e300, -1.0, 1e300, 1.0))
    assert large == (-MAX_SPAN / 2, -1.0, MAX_SPAN / 2, 1.0)


def test_limit_spans_is_finite_for_the_largest_coordinates() -> None:
    limited = limit_spans(Extent(-1.7e308, 1.7e308, 1.7e308, 1.7e308))
    assert all(math.isfinite(value) for value in limited)
    assert limited.north_min < limited.north_max
