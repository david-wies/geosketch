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

"""Tests for the 2D render instructions of ``geometry.services.render`` (issue #19)."""

from __future__ import annotations

import copy
import dataclasses
import itertools
import math
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import get_args

import numpy as np
import pytest
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Circle as CirclePatch
from matplotlib.patches import FancyArrowPatch
from matplotlib.patches import Polygon as PolygonPatch

from geometry.models import GeoObject
from geometry.models.common import DirectionMode
from geometry.models.cylinder import Cylinder
from geometry.models.point import Point
from geometry.models.solid import Solid
from geometry.models.vector import Vector
from geometry.services import render
from geometry.services.render import (
    RenderInstruction,
    build_2d_highlight,
    build_2d_instructions,
)
from geometry.utils.constants import EPS_DISTANCE
from geometry.utils.id_factory import IDFactory
from tests.builders import full_scene, line, poly, pt, ray

# A UTM-sized origin that float32 cannot hold: it resolves this northing only to 0.25 m.
_E, _N = 500_000.1, 4_000_000.3
_THIRTY = math.radians(30.0)
_SIN30, _COS30 = 0.5, math.sqrt(3.0) / 2.0


def _store(*objects: GeoObject) -> dict[str, GeoObject]:
    return {obj.id: obj for obj in objects}


def _points(objects: Mapping[str, GeoObject]) -> dict[str, Point]:
    return {obj_id: obj for obj_id, obj in objects.items() if isinstance(obj, Point)}


def _scene() -> dict[str, GeoObject]:
    """The full scene, with IDs numbered per prefix."""
    return _store(*full_scene(IDFactory().next_id))


def _build(objects: Mapping[str, GeoObject], selected: str | None = None):
    return build_2d_instructions(objects, _points(objects), selected)


def _only(obj: GeoObject, *others: GeoObject) -> list[RenderInstruction]:
    """The instructions of ``obj``, drawn in a store that also holds ``others``."""
    return [i for i in _build(_store(*others, obj)) if i.obj_id == obj.id]


def _single(obj: GeoObject, *others: GeoObject) -> RenderInstruction:
    (instruction,) = _only(obj, *others)
    return instruction


def _vector(length: float, elevation: float = 0.0, **changes) -> Vector:
    scene_vector = _scene()["vc_001"]
    assert isinstance(scene_vector, Vector)
    fields = {"origin_id": "pt_o", "endpoint_id": None, "direction": _THIRTY} | changes
    return dataclasses.replace(scene_vector, length=length, elevation=elevation, **fields)


def _inclined_cylinder(azimuth: float, elevation: float, height: float = 4.0) -> Cylinder:
    cylinder = _scene()["cy_001"]
    assert isinstance(cylinder, Cylinder)
    return dataclasses.replace(
        cylinder,
        base_center_id="pt_o",
        height=height,
        axis_mode="inclined",
        axis_azimuth=azimuth,
        axis_elevation=elevation,
    )


def _dump(instructions: Sequence[RenderInstruction]) -> list[tuple]:
    """Comparable form; the instructions themselves compare by identity."""
    return [(i.kind, i.coords.tolist(), i.style, i.obj_id, i.highlight) for i in instructions]


def _assert_coords(instruction: RenderInstruction, expected: Sequence[Sequence[float]]) -> None:
    assert instruction.coords.dtype == np.float64
    assert instruction.coords.shape == (len(expected), 2)
    np.testing.assert_allclose(instruction.coords, expected, rtol=0.0, atol=1e-8)


# --- one instruction per type --------------------------------------------------


def test_point_is_a_marker_in_its_own_color():
    point = dataclasses.replace(pt("pt_o", _E, _N, 7.0), color="#123456", alpha=0.4)
    instruction = _single(point)
    assert instruction.kind == "point"
    assert not instruction.highlight
    _assert_coords(instruction, [(_E, _N)])
    assert instruction.style["color"] == "#123456"
    assert instruction.style["alpha"] == 0.4
    assert instruction.style["markersize"] == render.DEFAULT_MARKER_SIZE
    # Line2D draws no marker unless it is given one.
    assert instruction.style["marker"] == "o"


def test_line_has_its_two_defining_points():
    segment = dataclasses.replace(line("ln_1", "pt_o", "pt_b"), line_color="#aa0000", alpha=0.3)
    instruction = _single(segment, pt("pt_o", _E, _N), pt("pt_b", _E + 3, _N - 4, 9))
    assert instruction.kind == "line"
    _assert_coords(instruction, [(_E, _N), (_E + 3, _N - 4)])
    assert instruction.style["color"] == "#aa0000"
    assert instruction.style["alpha"] == 0.3
    assert instruction.style["linewidth"] == render.DEFAULT_STROKE_WIDTH
    assert "linestyle" not in instruction.style


@pytest.mark.parametrize(
    ("mode", "unit"),
    [(DirectionMode.AZIMUTH, (_SIN30, _COS30)), (DirectionMode.ANGLE, (_COS30, _SIN30))],
)
@pytest.mark.parametrize("type_name", ["ray", "tangent", "vector"])
def test_directed_objects_respect_the_direction_mode(type_name, mode, unit):
    obj: GeoObject
    if type_name == "ray":
        obj, kind, reach = ray("ry_1", "pt_o", _THIRTY, mode), "ray", 1.0
    elif type_name == "tangent":
        obj = dataclasses.replace(
            _scene()["tg_001"], point_id="pt_o", direction=_THIRTY, direction_mode=mode
        )
        kind, reach = "line", 1.0
    else:
        obj, kind, reach = _vector(8.0, direction_mode=mode), "arrow", 8.0
    instruction = _single(obj, pt("pt_o", _E, _N))
    assert instruction.kind == kind
    _assert_coords(instruction, [(_E, _N), (_E + reach * unit[0], _N + reach * unit[1])])


def test_ray_keeps_a_unit_step_when_it_is_elevated():
    steep = dataclasses.replace(ray("ry_1", "pt_o", _THIRTY), elevation=1.5)
    instruction = _single(steep, pt("pt_o", 0, 0))
    _assert_coords(instruction, [(0, 0), (_SIN30, _COS30)])


@pytest.mark.parametrize("elevation", [math.pi / 3, -math.pi / 3])
def test_elevation_shortens_a_length_only_vector(elevation):
    instruction = _single(_vector(10.0, elevation), pt("pt_o", _E, _N))
    _assert_coords(instruction, [(_E, _N), (_E + 5 * _SIN30, _N + 5 * _COS30)])


def test_vector_with_an_endpoint_ends_on_that_point():
    # Direction and length disagree with the Point on purpose: the Point wins.
    vector = _vector(99.0, endpoint_id="pt_b", line_color="#00bb00", alpha=0.6)
    instruction = _single(vector, pt("pt_o", _E, _N), pt("pt_b", _E - 2, _N + 5, 3))
    assert instruction.kind == "arrow"
    _assert_coords(instruction, [(_E, _N), (_E - 2, _N + 5)])
    assert instruction.style["color"] == "#00bb00"
    assert instruction.style["alpha"] == 0.6
    assert instruction.style["linewidth"] == render.DEFAULT_STROKE_WIDTH
    assert instruction.style["shrinkA"] == instruction.style["shrinkB"] == 0.0
    assert instruction.style["arrowstyle"] == "-|>"
    # At matplotlib's default of 1 the head is too small to see.
    assert instruction.style["mutation_scale"] > 5


@pytest.mark.parametrize("obj_id", ["ci_001", "ba_001", "cy_001"])
def test_round_objects_are_an_arc_with_center_and_radius(obj_id):
    center = "base_center_id" if obj_id == "cy_001" else "center_id"
    obj = dataclasses.replace(
        _scene()[obj_id],
        radius=2.5,
        line_color="#0000aa",
        fill_color="#00ff00",
        alpha=0.7,
        **{center: "pt_o"},
    )
    instruction = _single(obj, pt("pt_o", _E, _N, 4.0))
    assert instruction.kind == "arc"
    _assert_coords(instruction, [(_E, _N)])
    assert instruction.style["radius"] == 2.5
    assert instruction.style["edgecolor"] == "#0000aa"
    assert instruction.style["facecolor"] == "#00ff00"
    assert instruction.style["alpha"] == 0.7
    assert instruction.style["linewidth"] == render.DEFAULT_STROKE_WIDTH


def test_inclined_cylinder_adds_its_dashed_projected_axis():
    cylinder = dataclasses.replace(_inclined_cylinder(_THIRTY, math.pi / 3, height=10.0), alpha=0.3)
    base, axis = _only(cylinder, pt("pt_o", _E, _N))
    assert base.kind == "arc"
    assert axis.kind == "segment"
    _assert_coords(axis, [(_E, _N), (_E + 5 * _SIN30, _N + 5 * _COS30)])
    assert axis.style["linestyle"] == "--"
    assert axis.style["color"] == cylinder.line_color
    assert axis.style["alpha"] == 0.3
    assert axis.style["linewidth"] == render.DEFAULT_STROKE_WIDTH


def test_cylinder_axis_just_above_the_tolerance_is_kept():
    height = 4.0
    cylinder = _inclined_cylinder(0.0, math.acos(3 * EPS_DISTANCE / height), height)
    assert [i.kind for i in _only(cylinder, pt("pt_o", 0, 0))] == ["arc", "segment"]


def test_cylinder_axis_that_projects_to_a_point_is_left_out():
    cylinder = _inclined_cylinder(_THIRTY, math.pi / 2 - 1e-8)
    assert [i.kind for i in _only(cylinder, pt("pt_o", _E, _N))] == ["arc"]


_CORNERS = (pt("pt_a", 0, 0), pt("pt_b", 4, 0), pt("pt_c", 1, 3))


@pytest.mark.parametrize("order", [("pt_a", "pt_b", "pt_c"), ("pt_c", "pt_b", "pt_a")])
def test_polygon_keeps_its_stored_vertex_order(order):
    # The second order is clockwise, as a hull facet may be.
    facet = dataclasses.replace(
        poly("pg_1", order), line_color="#0000aa", fill_color="#00ff00", alpha=0.2
    )
    instruction = _single(facet, *_CORNERS)
    corners = {"pt_a": (0, 0), "pt_b": (4, 0), "pt_c": (1, 3)}
    assert instruction.kind == "polygon"
    _assert_coords(instruction, [corners[pid] for pid in order])
    assert instruction.style["edgecolor"] == "#0000aa"
    assert instruction.style["facecolor"] == "#00ff00"
    assert instruction.style["alpha"] == 0.2
    assert instruction.style["linewidth"] == render.DEFAULT_STROKE_WIDTH


@pytest.mark.parametrize(
    ("layers", "outline"),
    [
        (("pg_1", "pg_2"), [(0, 0), (4, 0), (1, 3)]),
        (("pg_2", "pg_1"), [(4, 0), (1, 3), (0, 0)]),
        (("pt_a", "pg_1", "pg_2"), [(0, 0), (4, 0), (1, 3)]),
    ],
)
def test_solid_draws_its_first_polygon_layer(layers, outline):
    solid = dataclasses.replace(_scene()["so_001"], layers=layers, fill_color="#777777")
    assert isinstance(solid, Solid)
    first = poly("pg_1", ("pt_a", "pt_b", "pt_c"))
    second = poly("pg_2", ("pt_b", "pt_c", "pt_a"))
    instruction = _single(solid, *_CORNERS, first, second)
    assert instruction.kind == "polygon"
    _assert_coords(instruction, outline)
    assert instruction.style["facecolor"] == "#777777"


# --- vertical objects ----------------------------------------------------------


def _vertical_objects() -> list[GeoObject]:
    up = math.pi / 2
    return [
        line("ln_1", "pt_o", "pt_up"),
        _vector(5.0, endpoint_id="pt_up"),
        _vector(5.0, up),
        dataclasses.replace(ray("ry_1", "pt_o", _THIRTY), elevation=up),
        dataclasses.replace(ray("ry_1", "pt_o", _THIRTY), elevation=-(up - EPS_DISTANCE / 2)),
        dataclasses.replace(
            _scene()["tg_001"], point_id="pt_o", shape_type="ball", shape_id="ba_1", elevation=up
        ),
    ]


@pytest.mark.parametrize("obj", _vertical_objects(), ids=lambda obj: obj.type)
def test_vertical_object_is_a_marker_in_its_line_color(obj):
    obj = dataclasses.replace(obj, line_color="#aa0000", alpha=0.5)
    store = _store(pt("pt_o", _E, _N), pt("pt_up", _E, _N + EPS_DISTANCE / 2, 5), obj)
    foot, *_, base = _build(store)
    assert (base.obj_id, base.kind) == (obj.id, "point")
    _assert_coords(base, [(_E, _N)])
    assert base.style["color"] == "#aa0000"
    assert base.style["alpha"] == 0.5
    # A ring around the Point at its foot: larger, and between strokes and Points.
    assert base.style["markersize"] > foot.style["markersize"]
    stroke = _single(line("ln_9", "pt_o", "pt_b"), pt("pt_o", 0, 0), pt("pt_b", 1, 0))
    assert stroke.style["zorder"] < base.style["zorder"] < foot.style["zorder"]
    (highlight,) = build_2d_highlight(store, _points(store), obj.id)
    assert highlight.kind == "point"
    assert highlight.style["markersize"] > base.style["markersize"]


def test_nearly_vertical_objects_keep_their_direction():
    steep = dataclasses.replace(ray("ry_1", "pt_o", 0.0), elevation=math.pi / 2 - 3 * EPS_DISTANCE)
    assert _single(steep, pt("pt_o", 0, 0)).kind == "ray"
    short = line("ln_1", "pt_o", "pt_b")
    ends = pt("pt_o", 0, 0), pt("pt_b", 3 * EPS_DISTANCE, 0)
    assert _single(short, *ends).kind == "line"


# --- scene and visibility ------------------------------------------------------


def test_full_scene_is_drawn_in_store_order():
    scene = _scene()
    assert [i.obj_id for i in _build(scene)] == list(scene)


def test_hidden_objects_are_left_out_but_still_locate_others():
    scene = _scene()
    hidden = [*_points(scene), "pg_001"]
    assert "pg_001" in scene["so_001"].layers  # pyright: ignore[reportAttributeAccessIssue]
    for obj_id in hidden:
        scene[obj_id].visibility = False
    assert [i.obj_id for i in _build(scene)] == [i for i in scene if i not in hidden]


def test_empty_scene_has_no_instructions():
    assert _build({}) == []


# --- highlight -----------------------------------------------------------------


@pytest.mark.parametrize("obj_id", list(_scene()))
def test_selection_only_appends_the_highlight(obj_id):
    scene = _scene()
    base = _dump(_build(scene))
    selected = _build(scene, obj_id)
    assert _dump(selected[: len(base)]) == base
    highlight = selected[len(base) :]
    assert highlight and all(i.highlight for i in highlight)
    assert _dump(highlight) == _dump(build_2d_highlight(scene, _points(scene), obj_id))


@pytest.mark.parametrize("selected", [None, "pt_999", "ln_001"])
def test_nothing_to_highlight(selected):
    scene = _scene()
    scene["ln_001"].visibility = False
    assert build_2d_highlight(scene, _points(scene), selected) == []
    assert _dump(_build(scene, selected)) == _dump(_build(scene))


@pytest.mark.parametrize("obj_id", list(_scene()))
def test_highlight_style_of_every_type(obj_id):
    scene = _scene()
    scene[obj_id].alpha = 0.0
    base = [i for i in _build(scene) if i.obj_id == obj_id]
    highlight = build_2d_highlight(scene, _points(scene), obj_id)
    for before, after in zip(base, highlight, strict=True):
        assert after.style["alpha"] == 1.0
        if after.kind in ("polygon", "arc"):
            assert after.style["edgecolor"] == render.HIGHLIGHT_COLOR
            assert after.style["facecolor"] == "none"
            # Patches fill with a plain ``color``, overriding ``facecolor``.
            assert "color" not in after.style
        else:
            assert after.style["color"] == render.HIGHLIGHT_COLOR
        if after.kind == "point":
            # A ring, so that the marker inside it stays visible.
            assert after.style["fillstyle"] == "none"
            assert after.style["markeredgewidth"] == render.DEFAULT_STROKE_WIDTH
        size = "markersize" if after.kind == "point" else "linewidth"
        assert after.style[size] == render.HIGHLIGHT_SCALE * before.style[size]


def test_highlight_restyles_the_objects_own_instructions():
    cylinder = dataclasses.replace(_inclined_cylinder(_THIRTY, 1.0), alpha=0.01)
    store = _store(pt("pt_o", _E, _N), cylinder)
    base = [i for i in _build(store) if i.obj_id == cylinder.id]
    highlight = build_2d_highlight(store, _points(store), cylinder.id)
    assert [i.kind for i in highlight] == ["arc", "segment"]
    for before, after in zip(base, highlight, strict=True):
        np.testing.assert_array_equal(after.coords, before.coords)
        assert after.obj_id == cylinder.id
        assert after.style["alpha"] == 1.0
        assert after.style["linewidth"] == 2 * before.style["linewidth"]
    arc, axis = highlight
    assert arc.style["edgecolor"] == render.HIGHLIGHT_COLOR
    assert arc.style["facecolor"] == "none"
    assert arc.style["radius"] == cylinder.radius
    assert axis.style["color"] == render.HIGHLIGHT_COLOR
    assert axis.style["linestyle"] == "--"


def test_highlight_ring_encloses_the_point_marker():
    point = pt("pt_o", 1, 2)
    (highlight,) = build_2d_highlight(_store(point), {"pt_o": point}, "pt_o")
    # The edge is centred on the marker's outline, so half of it lies inside.
    hole = highlight.style["markersize"] - highlight.style["markeredgewidth"]
    assert hole > _single(point).style["markersize"]


def test_zorder_puts_surfaces_below_strokes_below_markers_below_the_highlight():
    scene = _scene()
    scene["cy_001"] = dataclasses.replace(_inclined_cylinder(_THIRTY, 1.0), base_center_id="pt_001")
    levels: dict[str, set[float]] = {"surface": set(), "stroke": set(), "marker": set()}
    names = {"polygon": "surface", "arc": "surface", "point": "marker"}
    for instruction in _build(scene):
        levels[names.get(instruction.kind, "stroke")].add(instruction.style["zorder"])
    levels["highlight"] = {
        i.style["zorder"]
        for obj_id in scene
        for i in build_2d_highlight(scene, _points(scene), obj_id)
    }
    ordered = [levels[name] for name in ("surface", "stroke", "marker", "highlight")]
    for below, above in itertools.pairwise(ordered):
        assert max(below) < min(above)


# --- errors and isolation ------------------------------------------------------


@pytest.mark.parametrize(
    "obj_id",
    ["pg_001", "ln_001", "ry_001", "vc_001", "ci_001", "ba_001", "cy_001", "so_001", "tg_001"],
)
def test_dangling_point_reference_raises(obj_id):
    scene = _scene()
    # Only the Solid needs its layer: anywhere else, the Polygon would raise instead.
    needed = {obj_id, "pg_001"} if obj_id == "so_001" else {obj_id}
    with pytest.raises(KeyError, match="pt_"):
        build_2d_instructions({key: scene[key] for key in needed}, {})


@pytest.mark.parametrize(
    "obj",
    [line("ln_1", "pt_o", "pt_gone"), _vector(1.0, endpoint_id="pt_gone")],
    ids=lambda obj: obj.type,
)
def test_dangling_second_point_raises(obj):
    with pytest.raises(KeyError, match="pt_gone"):
        _single(obj, pt("pt_o", 0, 0))


def test_dangling_solid_layer_raises():
    scene = _scene()
    del scene["pg_001"]
    with pytest.raises(KeyError, match="pg_001"):
        _build(scene)


@pytest.mark.parametrize(
    ("impostor", "message"), [("ci_001", "layer 'pg_001'"), ("pt_001", "no Polygon layer")]
)
def test_solid_layer_of_the_wrong_type_raises(impostor, message):
    scene = _scene()
    store = {**_points(scene), "so_001": scene["so_001"], "pg_001": scene[impostor]}
    with pytest.raises(TypeError, match=message):
        _build(store)


def test_unsupported_type_raises():
    @dataclasses.dataclass
    class Blob(GeoObject):
        """An eleventh type."""

    with pytest.raises(ValueError, match="Blob"):
        _build(_store(Blob(id="xx_1", name="x", type="point", alpha=1.0, visibility=True)))


def test_inputs_are_neither_changed_nor_aliased():
    scene = _scene()
    before = copy.deepcopy(scene)
    first = _build(scene, "pg_001")
    expected = _dump(copy.deepcopy(first))
    for instruction in first:
        instruction.coords[:] = -1.0
        instruction.style.clear()
    assert scene == before
    assert _dump(_build(scene, "pg_001")) == expected


def test_instruction_fields_are_read_only():
    instruction = _single(pt("pt_o", 0, 0))
    with pytest.raises(dataclasses.FrozenInstanceError):
        instruction.kind = "line"  # pyright: ignore[reportAttributeAccessIssue]


def test_instructions_compare_by_identity():
    instruction = _single(pt("pt_o", 0, 0))
    twin = dataclasses.replace(instruction)
    assert instruction != twin
    assert len({instruction, twin}) == 2


def test_import_loads_no_gui_or_plotting_library():
    code = (
        "import sys, geometry.services.render; "
        "print({name.partition('.')[0] for name in sys.modules} & {'matplotlib', 'tkinter'})"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=60,
    )
    assert result.stdout.strip() == "set()"


# --- matplotlib accepts the styles ---------------------------------------------


def _artist(instruction: RenderInstruction):
    coords, style = instruction.coords, instruction.style
    match instruction.kind:
        case "point" | "line" | "ray" | "segment":
            return Line2D(coords[:, 0], coords[:, 1], **style)
        case "polygon":
            return PolygonPatch(coords, **style)
        case "arc":
            return CirclePatch(coords[0], **style)
        case "arrow":
            return FancyArrowPatch(coords[0], coords[1], **style)


def test_every_style_is_valid_for_its_matplotlib_artist():
    scene = _scene()
    scene["cy_001"] = dataclasses.replace(_inclined_cylinder(_THIRTY, 1.0), base_center_id="pt_001")
    points = _points(scene)
    instructions = _build(scene)
    for obj_id in scene:
        instructions += build_2d_highlight(scene, points, obj_id)
    assert {i.kind for i in instructions} == set(get_args(render.RenderKind))
    figure = Figure()
    axes = figure.add_subplot()
    axes.set(xlim=(-10, 20), ylim=(-10, 20))
    for instruction in instructions:
        artist = axes.add_artist(_artist(instruction))
        assert artist.get_zorder() == instruction.style["zorder"]
        assert artist.get_alpha() == instruction.style["alpha"]
    figure.draw_without_rendering()
