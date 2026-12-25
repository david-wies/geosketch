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

import pytest

from geometry.models import GeoObject
from geometry.services.commands import CascadeDeleteCommand
from geometry.services.dep_graph import DependencyGraph
from geometry.utils.events import EventBus
from tests.builders import line, pt


def build(*items: GeoObject) -> tuple[dict[str, GeoObject], DependencyGraph]:
    """Store and dependency graph holding ``items``."""
    graph = DependencyGraph()
    for item in items:
        graph.add(item)
    return {item.id: item for item in items}, graph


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
