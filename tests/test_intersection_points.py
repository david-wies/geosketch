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

import pytest

from geometry.models import Circle, GeoObject, Line, Point, Tangent, Vector
from geometry.services.commands import CascadeDeleteCommand
from geometry.services.dep_graph import DependencyGraph
from geometry.services.recompute import RecomputeResult, recompute_dependents
from geometry.utils.events import EventBus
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
    crossing = pt("pt_005", 5, 5, altitude=7)
    crossing.parent_ids = ("ln_001", "ln_002")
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


def test_vanished_crossing_does_not_jump():
    # Two teeth, each crossed twice by the line; only the crossing at (5, 5) has a point.
    ring = [(0, 0), (100, 0), (90, 20), (80, 2), (20, 2), (10, 10)]
    vertices = [pt(f"pt_{i:03d}", *corner) for i, corner in enumerate(ring, 1)]
    crossing = pt("pt_009", 5, 5)
    crossing.parent_ids = ("ln_001", "pg_001")
    objects, graph = build(
        *vertices,
        poly("pg_001", [vertex.id for vertex in vertices]),
        pt("pt_007", -5, 5),
        pt("pt_008", 105, 5),
        line("ln_001", "pt_007", "pt_008"),
        crossing,
    )
    result = recompute_move(objects, graph, "pt_006", (10, 3))
    assert result.lost == ("pt_009",)
    assert position(result.updated, "pt_009") == (5, 5)


def test_coincident_points_both_follow():
    twin = pt("pt_006", 5, 5)
    twin.parent_ids = ("ln_002", "ln_001")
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
    crossing = pt("pt_004", 5, 0)
    crossing.parent_ids = ("ln_001", "pg_001")
    objects, graph = build(
        pt("pt_001", 0, 0),
        pt("pt_002", 10, 0),
        pt("pt_003", 5, 5),
        line("ln_001", "pt_001", "pt_003"),
        poly("pg_001", ["pt_001", "pt_002", "pt_004"]),
        crossing,
    )
    with pytest.raises(RuntimeError, match=r"move point 'pt_003'.*cycle"):
        recompute_move(objects, graph, "pt_003", (6, 6))


def test_parent_of_the_wrong_type_is_a_structural_error():
    objects, graph = crossing_scene()
    objects["ln_002"] = pt("ln_002", 0, 0)
    with pytest.raises(RuntimeError, match=r"pt_005.*structurally inconsistent"):
        recompute_move(objects, graph, "pt_002", (10, 20))
