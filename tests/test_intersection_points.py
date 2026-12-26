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

"""Tests for points that remember the two objects they are the intersection of."""

from __future__ import annotations

import copy
import dataclasses
import math
import pickle

import pytest

from geometry.models import Circle, GeoObject, Line, Point, Solid, Tangent, Vector
from geometry.services.commands import (
    CascadeDeleteCommand,
    CommandHistory,
    CreateObjectCommand,
    IntersectionLostError,
    ModifyPolygonVerticesCommand,
    MovePointCommand,
    independent_copy,
)
from geometry.services.dep_graph import DependencyGraph
from geometry.services.recompute import RecomputeResult, recompute_dependents
from geometry.utils.events import OBJECT_MODIFIED, EventBus
from tests.builders import elevated_kwargs, line, poly, pt


def build(*items: GeoObject) -> tuple[dict[str, GeoObject], DependencyGraph]:
    """Store and dependency graph holding ``items``."""
    graph = DependencyGraph()
    for item in items:
        graph.add(item)
    return {item.id: item for item in items}, graph


def point_in(store: dict[str, GeoObject], point_id: str) -> Point:
    point = store[point_id]
    assert isinstance(point, Point)
    return point


def line_in(store: dict[str, GeoObject], line_id: str) -> Line:
    found = store[line_id]
    assert isinstance(found, Line)
    return found


def position(store: dict[str, GeoObject], point_id: str) -> tuple[float, float]:
    point = point_in(store, point_id)
    return point.easting, point.northing


def crossing_scene(*extra: GeoObject) -> tuple[dict[str, GeoObject], DependencyGraph]:
    """Two lines crossing at (5, 5), with pt_005 as their intersection point."""
    crossing = pt("pt_005", 5, 5, altitude=7, parent_ids=("ln_001", "ln_002"))
    return build(
        pt("pt_001", 0, 0),
        pt("pt_002", 10, 10),
        pt("pt_003", 0, 10),
        pt("pt_004", 10, 0),
        line("ln_001", "pt_001", "pt_002"),
        line("ln_002", "pt_003", "pt_004"),
        crossing,
        *extra,
    )


def recompute_move(
    objects: dict[str, GeoObject], graph: DependencyGraph, point_id: str, to: tuple[float, float]
) -> RecomputeResult:
    """Recompute the dependents of ``point_id`` for a move to ``to``."""
    root = dataclasses.replace(point_in(objects, point_id), easting=to[0], northing=to[1])
    return recompute_dependents(root, objects, graph, f"move point {point_id!r}")


@pytest.mark.parametrize("parent_id", ["ln_001", "ln_002"])
def test_deleting_either_parent_deletes_the_point(parent_id):
    objects, graph = crossing_scene()
    point = objects["pt_005"]
    command = CascadeDeleteCommand(objects, graph, EventBus(), parent_id)

    command.do()
    assert "pt_005" not in objects
    command.undo()
    assert objects["pt_005"] == point
    assert "pt_005" in graph.dependents_of(parent_id)
    command.do()
    assert "pt_005" not in objects


# ---------------------------------------------------------------------------
# recompute_dependents
# ---------------------------------------------------------------------------


def test_point_follows_its_parents():
    result = recompute_move(*crossing_scene(), "pt_002", (10, 20))
    assert position(result.updated, "pt_005") == pytest.approx((10 / 3, 20 / 3))
    assert point_in(result.updated, "pt_005").altitude == 7
    assert not result.lost


def test_points_that_share_one_parent_follow_their_own_crossing():
    # ln_001 crosses ln_002 at pt_005 and ln_003 at pt_008.
    scene = crossing_scene(
        pt("pt_006", 0, 8),
        pt("pt_007", 10, 8),
        line("ln_003", "pt_006", "pt_007"),
        pt("pt_008", 8, 8, parent_ids=("ln_001", "ln_003")),
    )
    result = recompute_move(*scene, "pt_002", (10, 20))
    assert position(result.updated, "pt_005") == pytest.approx((10 / 3, 20 / 3))
    assert position(result.updated, "pt_008") == pytest.approx((4, 8))


def test_chain_uses_new_positions():
    # ln_000 sorts before pt_005, the point it is built on.
    scene = crossing_scene(pt("pt_006", -10 / 3, 0), line("ln_000", "pt_006", "pt_005"))
    result = recompute_move(*scene, "pt_002", (10, 20))
    assert line_in(result.updated, "ln_000").direction == pytest.approx(math.pi / 4)


def test_lost_point_is_detached_in_place():
    result = recompute_move(*crossing_scene(), "pt_002", (10, -10))
    assert result.lost == ("pt_005",)
    assert position(result.updated, "pt_005") == (5, 5)
    assert point_in(result.updated, "pt_005").parent_ids is None


def test_second_level_intersection_follows():
    # pt_009 is the intersection of ln_004 with ln_003, which is built on pt_005.
    second = pt("pt_009", 5, 2.5, parent_ids=("ln_003", "ln_004"))
    scene = crossing_scene(
        pt("pt_006", 5, 0),
        line("ln_003", "pt_006", "pt_005"),
        pt("pt_007", 0, 2.5),
        pt("pt_008", 10, 2.5),
        line("ln_004", "pt_007", "pt_008"),
        second,
    )
    result = recompute_move(*scene, "pt_002", (10, 20))
    expected = (5 - (5 / 3) * (2.5 / (20 / 3)), 2.5)
    assert position(result.updated, "pt_009") == pytest.approx(expected)
    assert not result.lost


def teeth_scene(second_peak: float) -> tuple[dict[str, GeoObject], DependencyGraph]:
    """A ring with two teeth and a line along northing 5, with pt_009 at (5, 5).

    The line crosses the first tooth twice, and the second one too if its peak is
    high enough. No other crossing has a point.
    """
    ring = [(0, 0), (100, 0), (90, second_peak), (80, 2), (20, 2), (10, 10)]
    vertices = [pt(f"pt_{i:03d}", *corner) for i, corner in enumerate(ring, 1)]
    crossing = pt("pt_009", 5, 5, parent_ids=("ln_001", "pg_001"))
    return build(
        *vertices,
        poly("pg_001", [vertex.id for vertex in vertices]),
        pt("pt_007", -5, 5),
        pt("pt_008", 105, 5),
        line("ln_001", "pt_007", "pt_008"),
        crossing,
    )


def test_vanished_crossing_does_not_jump():
    result = recompute_move(*teeth_scene(second_peak=20), "pt_006", (10, 3))
    assert result.lost == ("pt_009",)
    assert position(result.updated, "pt_009") == (5, 5)


def test_new_crossings_do_not_attract_the_point():
    result = recompute_move(*teeth_scene(second_peak=3), "pt_003", (90, 20))
    assert position(result.updated, "pt_009") == pytest.approx((5, 5))
    assert not result.lost


def test_point_whose_parents_did_not_cross_before_is_lost():
    # A loaded file is trusted, so a point may not match its parents.
    objects, graph = crossing_scene()
    objects["pt_002"] = pt("pt_002", 10, -10)
    result = recompute_move(objects, graph, "pt_002", (10, 10))
    assert result.lost == ("pt_005",)
    assert position(result.updated, "pt_005") == (5, 5)


@pytest.mark.parametrize("stored", [(5, 5), (900, 900)])
def test_edit_that_changes_no_crossing_leaves_the_point_alone(stored):
    # A loaded file is trusted, so a point may not match its parents.
    objects, graph = crossing_scene()
    objects["pt_005"] = pt("pt_005", *stored, parent_ids=("ln_001", "ln_002"))
    move(objects, graph, "pt_002", (10, 10), altitude=3).do()
    assert position(objects, "pt_005") == stored
    assert point_in(objects, "pt_005").parent_ids == ("ln_001", "ln_002")


def test_altitude_edit_of_parents_that_do_not_cross_detaches_nothing():
    objects, graph = crossing_scene()
    objects["pt_002"] = pt("pt_002", 10, -10)  # ln_001 is now parallel to ln_002
    move(objects, graph, "pt_002", (10, -10), altitude=3).do()
    assert point_in(objects, "pt_005").parent_ids == ("ln_001", "ln_002")


def test_points_sliding_along_the_parent_line_keep_their_order():
    # The peak moves so far that both new crossings lie west of both old ones, so
    # either assignment has the same total distance.
    east, north = 500_000, 4_500_000
    ring = [(0, 0), (100, 0), (100, 50), (60, 50), (50, 90), (40, 50), (0, 50)]
    vertices = [pt(f"pt_{i:03d}", east + e, north + n) for i, (e, n) in enumerate(ring, 1)]
    parents = ("ln_001", "pg_001")
    objects, graph = build(
        *vertices,
        poly("pg_001", [vertex.id for vertex in vertices]),
        pt("pt_008", east - 10, north + 70),
        pt("pt_009", east + 110, north + 70),
        line("ln_001", "pt_008", "pt_009"),
        pt("pt_010", east + 45, north + 70, parent_ids=parents),
        pt("pt_011", east + 55, north + 70, parent_ids=parents),
    )
    MovePointCommand(
        objects, graph, EventBus(), "pt_005", easting=east + 10, northing=north + 90
    ).do()
    assert position(objects, "pt_010") == pytest.approx((east + 25, north + 70), abs=1e-6)
    assert position(objects, "pt_011") == pytest.approx((east + 35, north + 70), abs=1e-6)


def test_coincident_points_both_follow():
    twin = pt("pt_006", 5, 5, parent_ids=("ln_002", "ln_001"))
    result = recompute_move(*crossing_scene(twin), "pt_002", (10, 20))
    assert position(result.updated, "pt_005") == pytest.approx((10 / 3, 20 / 3))
    assert position(result.updated, "pt_006") == position(result.updated, "pt_005")
    assert not result.lost


def test_dependents_are_updated_in_id_order():
    circle = Circle(
        id="ci_001",
        name="ci_001",
        alpha=1.0,
        visibility=True,
        center_id="pt_001",
        radius=5.0,
        line_color="#000000",
        fill_color="#cccccc",
    )
    objects, graph = build(
        pt("pt_001", 0, 0),
        pt("pt_002", 5, 0),
        Vector(
            id="vc_001",
            name="vc_001",
            origin_id="pt_001",
            endpoint_id=None,
            length=1.0,
            **elevated_kwargs(),
        ),
        circle,
        Tangent(
            id="tg_001",
            name="tg_001",
            shape_id="ci_001",
            shape_type="circle",
            point_id="pt_002",
            **elevated_kwargs(),
        ),
    )
    result = recompute_move(objects, graph, "pt_001", (0, 1))
    assert list(result.updated) == ["ci_001", "tg_001", "vc_001"]


def test_inputs_are_not_changed():
    objects, graph = crossing_scene()
    before = copy.deepcopy(objects)
    recompute_move(objects, graph, "pt_002", (10, 20))
    recompute_move(objects, graph, "pt_002", (10, -10))
    assert objects == before
    assert "pt_005" in graph.dependents_of("ln_001")


def test_cycle_is_a_structural_error():
    # pg_001 has its own intersection point as a vertex.
    crossing = pt("pt_004", 5, 0, parent_ids=("ln_001", "pg_001"))
    objects, graph = build(
        pt("pt_001", 0, 0),
        pt("pt_002", 10, 0),
        pt("pt_003", 5, 5),
        line("ln_001", "pt_001", "pt_003"),
        poly("pg_001", ["pt_001", "pt_002", "pt_004"]),
        crossing,
    )
    with pytest.raises(RuntimeError, match=r"move point 'pt_003'.*dependents form a cycle"):
        recompute_move(objects, graph, "pt_003", (6, 6))


def test_parent_of_the_wrong_type_is_a_structural_error():
    objects, graph = crossing_scene()
    objects["ln_002"] = pt("ln_002", 0, 0)
    with pytest.raises(RuntimeError, match=r"pt_005.*structurally inconsistent"):
        recompute_move(objects, graph, "pt_002", (10, 20))


@pytest.mark.parametrize("line_id", ["ln_001", "ln_002"], ids=["affected", "unaffected"])
@pytest.mark.parametrize("bad_id", ["", 5])
def test_corrupt_line_is_a_structural_error(line_id, bad_id, caplog):
    # The move changes ln_001. ln_002 is only read, as the other parent of pt_005.
    objects, graph = crossing_scene()
    line_in(objects, line_id).point_b_id = bad_id
    with pytest.raises(RuntimeError, match=rf"move point 'pt_001'.*{line_id}.*inconsistent"):
        recompute_move(objects, graph, "pt_001", (1, 1))
    assert "Cannot move point 'pt_001'" in caplog.text


@pytest.mark.parametrize(
    "parent_ids", [("ln_001",), ("ln_001", ""), ("ln_001", 5), ("ln_001",) * 2, "ln_001"]
)
def test_corrupt_parent_ids_are_a_structural_error(parent_ids):
    objects, graph = crossing_scene()
    point_in(objects, "pt_005").parent_ids = parent_ids
    with pytest.raises(RuntimeError, match=r"pt_005.*parent_ids.*inconsistent"):
        recompute_move(objects, graph, "pt_001", (1, 1))


# ---------------------------------------------------------------------------
# MovePointCommand
# ---------------------------------------------------------------------------


def built_on_scene() -> tuple[dict[str, GeoObject], DependencyGraph]:
    """The crossing scene with ln_003 built on the intersection point."""
    return crossing_scene(pt("pt_006", 5, 0), line("ln_003", "pt_006", "pt_005"))


def move(
    objects: dict[str, GeoObject],
    graph: DependencyGraph,
    point_id: str,
    to: tuple[float, float],
    *,
    altitude: float | None = None,
    detach: bool = False,
) -> MovePointCommand:
    return MovePointCommand(
        objects,
        graph,
        EventBus(),
        point_id,
        easting=to[0],
        northing=to[1],
        altitude=altitude,
        detach=detach,
    )


def assert_move_asks_first(point_id: str, to: tuple[float, float]) -> None:
    """Without ``detach`` the move raises, names what it affects and changes nothing."""
    objects, graph = built_on_scene()
    before = copy.deepcopy(objects)
    with pytest.raises(IntersectionLostError, match="pt_005") as excinfo:
        move(objects, graph, point_id, to)
    assert excinfo.value.point_ids == ("pt_005",)
    assert excinfo.value.dependent_ids == ("ln_003",)
    assert objects == before
    assert "pt_005" in graph.dependents_of("ln_001")


def test_losing_move_raises_and_changes_nothing():
    assert_move_asks_first("pt_002", (10, -10))


def test_direct_move_raises_and_changes_nothing():
    assert_move_asks_first("pt_005", (6, 5))
    assert_move_asks_first("pt_005", (5, 6))


def test_the_smallest_direct_move_raises():
    # The rule is any difference at all, so no tolerance may hide this one.
    objects, graph = built_on_scene()
    with pytest.raises(IntersectionLostError):
        move(objects, graph, "pt_005", (5 + 1e-9, 5))


def test_lost_and_dependent_ids_are_sorted():
    # Five of each, so that neither set order nor dependency order passes by luck.
    parents = ("ln_001", "ln_002")
    twins = [pt(f"pt_{i:03d}", 5, 5, parent_ids=parents) for i in (24, 21, 23, 20, 22)]
    lines = [line(f"ln_{i:03d}", f"pt_{i:03d}", "pt_006") for i in (24, 21, 23, 20, 22)]
    objects, graph = crossing_scene(*twins, pt("pt_006", 5, 0), *lines)
    with pytest.raises(IntersectionLostError) as excinfo:
        move(objects, graph, "pt_002", (10, -10))
    assert excinfo.value.point_ids == ("pt_005", *(f"pt_{i:03d}" for i in range(20, 25)))
    assert excinfo.value.dependent_ids == tuple(f"ln_{i:03d}" for i in range(20, 25))
    result = recompute_move(objects, graph, "pt_002", (10, -10))
    assert result.lost == excinfo.value.point_ids


def test_intersection_lost_error_can_be_copied():
    error = IntersectionLostError("move point 'pt_001'", ("pt_005",), ("ln_003",))
    for twin in (copy.copy(error), pickle.loads(pickle.dumps(error))):
        assert str(twin) == str(error)
        assert (twin.point_ids, twin.dependent_ids) == (("pt_005",), ("ln_003",))


def test_lost_points_are_not_listed_as_built_on():
    # pt_000 is lost with pt_005, although it is also built on it through ln_003.
    chained = pt("pt_000", 5, 5, parent_ids=("ln_001", "ln_003"))
    objects, graph = crossing_scene(pt("pt_006", 0, 5), line("ln_003", "pt_006", "pt_005"), chained)
    with pytest.raises(IntersectionLostError) as excinfo:
        move(objects, graph, "pt_002", (0, 0))
    assert excinfo.value.point_ids == ("pt_000", "pt_005")
    assert excinfo.value.dependent_ids == ("ln_003",)
    # pt_000 is recomputed last, but the IDs are sorted.
    assert recompute_move(objects, graph, "pt_002", (0, 0)).lost == ("pt_000", "pt_005")


@pytest.mark.parametrize(
    ("point_id", "to", "expected"),
    [("pt_002", (10, -10), (5, 5)), ("pt_005", (6, 5), (6, 5))],
    ids=["losing-move", "direct-move"],
)
def test_detach_do_undo_redo(point_id, to, expected):
    objects, graph = built_on_scene()
    before = copy.deepcopy(objects)
    command = move(objects, graph, point_id, to, detach=True)
    for _ in range(2):
        command.do()
        assert point_in(objects, "pt_005").parent_ids is None
        assert position(objects, "pt_005") == expected
        assert "pt_005" not in graph.dependents_of("ln_001")
        command.undo()
        assert objects == before
        assert "pt_005" in graph.dependents_of("ln_001")

    command.do()
    CascadeDeleteCommand(objects, graph, EventBus(), "ln_001").do()
    assert "ln_001" not in objects
    assert {"pt_005", "ln_003"} <= objects.keys()


def test_detaching_coincident_points_updates_the_graph_for_both():
    twin = pt("pt_006", 5, 5, parent_ids=("ln_002", "ln_001"))
    objects, graph = crossing_scene(twin)
    before = copy.deepcopy(objects)
    points = {"pt_005", "pt_006"}
    command = move(objects, graph, "pt_002", (10, -10), detach=True)

    command.do()
    for parent_id in ("ln_001", "ln_002"):
        assert not points & graph.dependents_of(parent_id)
    command.undo()
    for parent_id in ("ln_001", "ln_002"):
        assert points <= graph.dependents_of(parent_id)
    assert objects == before


def test_handlers_see_the_whole_change_on_the_first_event():
    objects, graph = crossing_scene()
    bus = EventBus()
    seen: list[tuple[float, float]] = []

    def on_modified(obj_id: str) -> None:
        del obj_id
        seen.append(position(objects, "pt_005"))

    bus.subscribe(OBJECT_MODIFIED, on_modified)
    command = MovePointCommand(objects, graph, bus, "pt_002", easting=10, northing=20)
    command.do()
    assert seen[0] == pytest.approx((10 / 3, 20 / 3))
    seen.clear()
    command.undo()
    assert seen[0] == (5, 5)


def test_undone_detach_still_deletes_the_point_with_its_parent():
    objects, graph = built_on_scene()
    command = move(objects, graph, "pt_005", (6, 5), detach=True)
    command.do()
    command.undo()
    CascadeDeleteCommand(objects, graph, EventBus(), "ln_001").do()
    assert not {"pt_005", "ln_003"} & objects.keys()


def test_direct_move_updates_dependents():
    objects, graph = built_on_scene()
    move(objects, graph, "pt_005", (6, 5), detach=True).do()
    # ln_003 runs from (5, 0) to the point.
    assert line_in(objects, "ln_003").direction == pytest.approx(math.atan2(1, 5))


def test_altitude_only_move_keeps_parents():
    objects, graph = built_on_scene()
    move(objects, graph, "pt_005", (5, 5), altitude=9).do()
    assert point_in(objects, "pt_005").parent_ids == ("ln_001", "ln_002")
    move(objects, graph, "pt_002", (10, 20)).do()
    assert position(objects, "pt_005") == pytest.approx((10 / 3, 20 / 3))
    assert point_in(objects, "pt_005").altitude == 9


def test_collapsed_parent_line_is_a_lost_intersection():
    assert_move_asks_first("pt_002", (0, 0))
    objects, graph = built_on_scene()
    move(objects, graph, "pt_002", (0, 0), detach=True).do()
    assert position(objects, "pt_005") == (5, 5)
    assert math.isfinite(line_in(objects, "ln_001").direction)


def test_independent_copy():
    objects, _ = built_on_scene()
    point = point_in(objects, "pt_005")
    point.color, point.alpha, point.visibility = "#12ab34", 0.25, False
    new = independent_copy(point, "pt_010", easting=6, northing=5)
    assert (new.id, new.name, new.parent_ids) == ("pt_010", "pt_005_new", None)
    assert (new.easting, new.northing, new.altitude) == (6, 5, 7)
    assert (new.color, new.alpha, new.visibility) == ("#12ab34", 0.25, False)
    assert independent_copy(point, "pt_010", easting=6, northing=5, altitude=9).altitude == 9


@pytest.mark.parametrize(
    ("point_id", "to"),
    [("pt_005", (6, 5)), ("pt_002", (10, -10))],
    ids=["direct-move", "lost-intersection"],
)
def test_create_new_point_do_undo_redo(point_id, to):
    objects, graph = built_on_scene()
    before = copy.deepcopy(objects)
    bus = EventBus()
    history = CommandHistory(bus)
    new = independent_copy(point_in(objects, point_id), "pt_010", easting=to[0], northing=to[1])

    history.push(CreateObjectCommand(objects, graph, bus, new))
    assert objects == {**before, "pt_010": new}
    history.undo()
    assert objects == before
    history.redo()
    assert objects == {**before, "pt_010": new}


@pytest.mark.parametrize("northing", [-9, -6, -3, 0, 3, 6, 9])
def test_corner_built_on_an_edge_keeps_touching_it(northing):
    # pg_002 has a corner on the bottom edge of pg_001, and pt_010 is where they
    # touch. The edge turns, but the corner turns with it.
    east, north = 500_000, 4_500_000
    corners = [(0, 0), (100, -10), (100, 60), (0, 60), (30, -50), (30, -20), (30, -70), (70, -70)]
    corner = pt("pt_009", east + 30, north - 3, parent_ids=("ln_001", "pg_001"))
    touch = pt("pt_010", east + 30, north - 3, parent_ids=("pg_001", "pg_002"))
    objects, graph = build(
        *(pt(f"pt_{i:03d}", east + e, north + n) for i, (e, n) in enumerate(corners, 1)),
        poly("pg_001", ["pt_001", "pt_002", "pt_003", "pt_004"]),
        line("ln_001", "pt_005", "pt_006"),
        corner,
        poly("pg_002", ["pt_009", "pt_007", "pt_008"]),
        touch,
    )
    move(objects, graph, "pt_002", (east + 100, north + northing)).do()
    expected = pytest.approx((east + 30, north + 0.3 * northing), abs=1e-6)
    assert position(objects, "pt_009") == expected
    assert position(objects, "pt_010") == expected


# ---------------------------------------------------------------------------
# ModifyPolygonVerticesCommand
# ---------------------------------------------------------------------------

_WIDER = ("pt_001", "pt_005", "pt_006", "pt_004")
_LOWER = ("pt_001", "pt_002", "pt_007", "pt_008")  # the line now passes above the ring


def square_scene(*extra: GeoObject) -> tuple[dict[str, GeoObject], DependencyGraph]:
    """A square crossed by a line, with objects built on both and the spare corners."""
    west = pt("pt_011", 0, 5, parent_ids=("ln_001", "pg_001"))
    east = pt("pt_012", 10, 5, parent_ids=("pg_001", "ln_001"))
    corners = [(0, 0), (10, 0), (10, 10), (0, 10), (20, 0), (20, 10), (10, 4), (0, 4)]
    return build(
        *(pt(f"pt_{i:03d}", *corner) for i, corner in enumerate(corners, 1)),
        pt("pt_009", -5, 5),
        pt("pt_010", 25, 5),
        pt("pt_013", 10, -5),
        poly("pg_001", ["pt_001", "pt_002", "pt_003", "pt_004"]),
        line("ln_001", "pt_009", "pt_010"),
        west,
        east,
        line("ln_002", "pt_013", "pt_012"),
        Solid(
            id="so_001",
            name="so_001",
            alpha=1.0,
            visibility=True,
            layers=("pg_001", "pt_013"),
            line_color="#000000",
            fill_color="#cccccc",
        ),
        *extra,
    )


def test_vertex_edit_moves_intersection_points():
    objects, graph = square_scene()
    before = copy.deepcopy(objects)
    bus = EventBus()
    modified: list[str] = []

    def on_modified(obj_id: str) -> None:
        modified.append(obj_id)

    bus.subscribe(OBJECT_MODIFIED, on_modified)
    history = CommandHistory(bus)

    history.push(ModifyPolygonVerticesCommand(objects, graph, bus, "pg_001", _WIDER))
    assert position(objects, "pt_011") == pytest.approx((0, 5))
    assert position(objects, "pt_012") == pytest.approx((20, 5))
    assert line_in(objects, "ln_002").direction == pytest.approx(math.pi / 4)
    assert modified == ["pg_001", "pt_011", "pt_012", "ln_002", "so_001"]

    modified.clear()
    history.undo()
    assert objects == before
    assert modified == ["pg_001", "pt_011", "pt_012", "ln_002", "so_001"]


def test_vertex_edit_that_loses_points_asks_first():
    objects, graph = square_scene()
    before = copy.deepcopy(objects)
    with pytest.raises(IntersectionLostError, match="pg_001") as excinfo:
        ModifyPolygonVerticesCommand(objects, graph, EventBus(), "pg_001", _LOWER)
    assert excinfo.value.point_ids == ("pt_011", "pt_012")
    assert excinfo.value.dependent_ids == ("ln_002",)
    assert objects == before
    assert {"pt_011", "pt_012"} <= graph.dependents_of("ln_001")
    assert "pg_001" not in graph.dependents_of("pt_007")


def test_vertex_edit_detach_do_undo_redo():
    objects, graph = square_scene()
    before = copy.deepcopy(objects)
    points = {"pt_011", "pt_012"}
    command = ModifyPolygonVerticesCommand(
        objects, graph, EventBus(), "pg_001", _LOWER, detach=True
    )
    for _ in range(2):
        command.do()
        assert (position(objects, "pt_011"), position(objects, "pt_012")) == ((0, 5), (10, 5))
        assert all(point_in(objects, point_id).parent_ids is None for point_id in points)
        assert not points & graph.dependents_of("ln_001")
        assert "pg_001" in graph.dependents_of("pt_007")
        command.undo()
        assert objects == before
        assert points <= graph.dependents_of("ln_001")
        assert "pg_001" not in graph.dependents_of("pt_007")

    command.do()
    CascadeDeleteCommand(objects, graph, EventBus(), "ln_001").do()
    assert "ln_001" not in objects
    assert points <= objects.keys()


def test_vertex_edit_detaches_only_the_lost_point():
    # The new ring still touches the line at (0, 5), where pt_011 is.
    objects, graph = square_scene(pt("pt_014", 0, 5))
    ring = ("pt_001", "pt_002", "pt_014")
    with pytest.raises(IntersectionLostError) as excinfo:
        ModifyPolygonVerticesCommand(objects, graph, EventBus(), "pg_001", ring)
    assert excinfo.value.point_ids == ("pt_012",)

    ModifyPolygonVerticesCommand(objects, graph, EventBus(), "pg_001", ring, detach=True).do()
    assert point_in(objects, "pt_011").parent_ids == ("ln_001", "pg_001")
    assert point_in(objects, "pt_012").parent_ids is None
    assert "pt_011" in graph.dependents_of("ln_001")
    assert "pt_012" not in graph.dependents_of("ln_001")


@pytest.mark.parametrize("vertex", ["pt_012", "pt_022"], ids=["direct", "through-a-line"])
def test_vertex_edit_rejects_a_cycle(vertex):
    # pt_022 is where ln_002, which is built on pt_012, meets ln_003.
    objects, graph = square_scene(
        pt("pt_020", 5, 9),
        pt("pt_021", 15, 9),
        line("ln_003", "pt_020", "pt_021"),
        pt("pt_022", 10, 9, parent_ids=("ln_002", "ln_003")),
    )
    ring = ("pt_001", "pt_002", vertex, "pt_004")
    with pytest.raises(ValueError, match=rf"{vertex}.*depends on"):
        ModifyPolygonVerticesCommand(objects, graph, EventBus(), "pg_001", ring)


def test_vertex_edit_that_breaks_a_dependent_is_rejected():
    # The edit moves pt_012 onto the origin of a vector that ends there.
    vector = Vector(
        id="vc_001",
        name="vc_001",
        origin_id="pt_014",
        endpoint_id="pt_012",
        length=10.0,
        **elevated_kwargs(),
    )
    objects, graph = square_scene(pt("pt_014", 20, 5), vector)
    with pytest.raises(ValueError, match=r"pg_001.*\(vector 'vc_001'.*the edit was rejected"):
        ModifyPolygonVerticesCommand(objects, graph, EventBus(), "pg_001", _WIDER)
