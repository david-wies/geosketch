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

"""Tests for the project coordinator, ``geometry.project``."""

# pylint: disable=redefined-outer-name

import copy
import json
import math
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, get_args

import pytest

from geometry.models import ObjectType
from geometry.models.line import Line
from geometry.models.point import Point
from geometry.models.tangent import Tangent
from geometry.models.vector import Vector
from geometry.persistence.schema import VersionError
from geometry.project import Project, ProjectFormatError
from geometry.services.commands import (
    CascadeDeleteCommand,
    Command,
    CreateObjectCommand,
    ModifyObjectCommand,
    MovePointCommand,
)
from geometry.utils.events import (
    CANVAS_STALE,
    DEFINED_EVENTS,
    HISTORY_CHANGED,
    OBJECT_CREATED,
    OBJECT_DELETED,
    PROJECT_LOADED,
    SELECTION_CHANGED,
    EventBus,
)
from tests.builders import full_scene, pt

# ---------------------------------------------------------------------------
# Helpers and fixtures
# ---------------------------------------------------------------------------


class Recorder:  # pylint: disable=too-few-public-methods
    """Record every defined event with the state visible while it is delivered.

    Fields
    ------
    events : list[tuple[str, dict[str, Any], Any]]
        ``(name, payload, probe())`` per event, in delivery order.
    probe : Callable[[], Any]
        Reads the state to record; replace it to choose what is captured.
    """

    def __init__(self, bus: EventBus) -> None:
        self.events: list[tuple[str, dict[str, Any], Any]] = []
        self.probe: Callable[[], Any] = lambda: None
        for name in DEFINED_EVENTS:
            bus.subscribe(name, self._handler(name))

    def _handler(self, name: str) -> Callable[..., None]:
        def record(**payload: Any) -> None:
            self.events.append((name, payload, self.probe()))

        return record

    @property
    def names(self) -> list[str]:
        """Names of the recorded events."""
        return [name for name, _, _ in self.events]


@pytest.fixture
def bus() -> EventBus:
    return EventBus()


@pytest.fixture
def recorder(bus: EventBus) -> Recorder:
    """A recorder subscribed ahead of anything the project subscribes."""
    return Recorder(bus)


@pytest.fixture
def project(bus: EventBus, recorder: Recorder) -> Project:
    del recorder  # requested only to fix the subscription order
    return Project(bus)


def create(project: Project, obj: Any) -> CreateObjectCommand:
    return CreateObjectCommand(project.objects, project.dep_graph, project.bus, obj)


def delete(project: Project, obj_id: str) -> CascadeDeleteCommand:
    return CascadeDeleteCommand(project.objects, project.dep_graph, project.bus, obj_id)


def build_scene(project: Project) -> None:
    for obj in full_scene(project.next_id):
        project.execute(create(project, obj))


def through_json(document: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(document, allow_nan=False))


@pytest.fixture
def scene(project: Project) -> Project:
    """A project holding every object type, built through commands."""
    build_scene(project)
    return project


@pytest.fixture(scope="module")
def scene_document() -> dict[str, Any]:
    """The saved form of the full scene. Treat as read-only: copy before editing."""
    source = Project(EventBus())
    build_scene(source)
    return through_json(source.save())


@pytest.fixture
def document(scene_document: dict[str, Any]) -> dict[str, Any]:
    """The full scene with unknown keys at every level and two unknown objects."""
    doc = copy.deepcopy(scene_document)
    doc["metadata"]["title"] = "Survey"
    doc["future_document"] = {"a": [1, 2]}
    doc["metadata"]["future_metadata"] = "m"
    first = doc["objects"][0]
    first["future_object"] = 1
    first["properties"]["future_property"] = [True]
    doc["objects"] += [
        {"id": "pt_050", "type": "spline", "properties": {"knots": [1]}},
        {"id": "zz_007", "type": "mesh"},
    ]
    return doc


def entry(document: dict[str, Any], obj_id: str) -> dict[str, Any] | None:
    return next((raw for raw in document["objects"] if raw["id"] == obj_id), None)


class FailingCommand:
    """A command that raises before it changes anything."""

    description = "fail"
    is_applied = False

    def do(self) -> None:
        raise RuntimeError("boom")

    def undo(self) -> None:
        raise RuntimeError("boom")


def raise_boom(**_payload: Any) -> None:
    raise RuntimeError("boom")


# ---------------------------------------------------------------------------
# Initial state and import boundary
# ---------------------------------------------------------------------------


def test_new_project_instance_is_empty_clean_and_untitled(project: Project) -> None:
    assert not project.objects
    assert project.selection is None
    assert not project.is_dirty
    assert not project.history.can_undo and not project.history.can_redo
    assert project.metadata.title == "Untitled"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", project.metadata.created)
    assert project.metadata.last_modified == project.metadata.created
    assert project.next_id("pt") == "pt_001"


@pytest.mark.parametrize("name", ["objects", "metadata", "selection"])
def test_owned_state_cannot_be_replaced_from_outside(project: Project, name: str) -> None:
    with pytest.raises(AttributeError):
        setattr(project, name, None)


def test_import_project_loads_neither_tkinter_nor_matplotlib() -> None:
    code = (
        "import sys, geometry.project;"
        "print(sorted({'tkinter', '_tkinter', 'matplotlib'} & set(sys.modules)))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    assert result.stdout.strip() == "[]"


# ---------------------------------------------------------------------------
# execute / undo / redo
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "object_event", "stored_after", "stacks_after"),
    [
        ("execute", OBJECT_CREATED, True, (True, False)),
        ("undo", OBJECT_DELETED, False, (False, True)),
        ("redo", OBJECT_CREATED, True, (True, False)),
    ],
)
def test_history_action_orders_change_history_dirty_and_canvas(
    project: Project,
    recorder: Recorder,
    action: str,
    object_event: str,
    stored_after: bool,
    stacks_after: tuple[bool, bool],
) -> None:
    command = create(project, pt("pt_001", 1.0, 2.0))
    if action != "execute":
        project.execute(command)
    if action == "redo":
        project.undo()
    project.save()
    stacks_before = (project.history.can_undo, project.history.can_redo)
    recorder.events.clear()
    recorder.probe = lambda: (
        "pt_001" in project.objects,
        (project.history.can_undo, project.history.can_redo),
        project.is_dirty,
    )

    if action == "execute":
        project.execute(command)
    else:
        assert getattr(project, action)() is command

    # Dirty is set first, so even the handlers that run inside the command see it.
    assert [(name, state) for name, _, state in recorder.events] == [
        (object_event, (stored_after, stacks_before, True)),
        (HISTORY_CHANGED, (stored_after, stacks_after, True)),
        (CANVAS_STALE, (stored_after, stacks_after, True)),
    ]


@pytest.mark.parametrize("action", ["undo", "redo"])
def test_history_action_with_nothing_to_do_returns_none_and_changes_nothing(
    project: Project, recorder: Recorder, action: str
) -> None:
    assert getattr(project, action)() is None
    assert not recorder.events
    assert not project.is_dirty


def failing_command(project: Project) -> None:
    project.execute(FailingCommand())


def failing_handler_on_execute(project: Project) -> None:
    project.bus.subscribe(OBJECT_CREATED, raise_boom)
    project.execute(create(project, pt("pt_002", 0.0, 0.0)))


def failing_handler_on_undo(project: Project) -> None:
    project.bus.subscribe(OBJECT_DELETED, raise_boom)
    project.undo()


def failing_handler_on_redo(project: Project) -> None:
    project.undo()
    project.save()
    project.bus.subscribe(OBJECT_CREATED, raise_boom)
    project.redo()


@pytest.mark.parametrize(
    ("act", "stacks", "stored", "stored_after_step_back"),
    [
        (failing_command, (True, False), {"pt_001"}, set()),
        (failing_handler_on_execute, (True, False), {"pt_001", "pt_002"}, {"pt_001"}),
        (failing_handler_on_undo, (False, True), set(), {"pt_001"}),
        (failing_handler_on_redo, (True, False), {"pt_001"}, set()),
    ],
    ids=["command", "execute-handler", "undo-handler", "redo-handler"],
)
def test_history_action_that_raises_marks_dirty_and_stale_and_history_follows_store(
    project: Project,
    recorder: Recorder,
    act: Callable[[Project], None],
    stacks: tuple[bool, bool],
    stored: set[str],
    stored_after_step_back: set[str],
) -> None:
    project.execute(create(project, pt("pt_001", 1.0, 2.0)))
    project.save()
    recorder.events.clear()

    with pytest.raises(RuntimeError, match="boom"):
        act(project)

    assert project.is_dirty
    assert recorder.names[-1] == CANVAS_STALE
    assert (project.history.can_undo, project.history.can_redo) == stacks
    assert set(project.objects) == stored
    # The newest entry reverses (or re-applies) exactly what the store shows.
    project.bus.unsubscribe(OBJECT_CREATED, raise_boom)
    project.bus.unsubscribe(OBJECT_DELETED, raise_boom)
    if project.history.can_undo:
        project.undo()
    else:
        project.redo()
    assert set(project.objects) == stored_after_step_back


def test_execute_of_an_applied_delete_is_refused_and_keeps_it_undoable(scene: Project) -> None:
    complete = dict(scene.objects)
    command = delete(scene, "pt_001")
    scene.bus.subscribe(OBJECT_DELETED, raise_boom)
    with pytest.raises(RuntimeError, match="boom"):
        scene.execute(command)

    with pytest.raises(ValueError, match="already applied"):
        scene.execute(command)

    assert scene.undo() is command
    assert scene.objects == complete


@pytest.mark.parametrize("event", [OBJECT_CREATED, HISTORY_CHANGED, CANVAS_STALE])
@pytest.mark.parametrize(
    "act",
    [
        lambda project: project.execute(create(project, pt("pt_009", 0.0, 0.0))),
        lambda project: project.undo(),
        lambda project: project.redo(),
        lambda project: project.new(),
        lambda project: project.load(Project(EventBus()).save()),
    ],
    ids=["execute", "undo", "redo", "new", "load"],
)
def test_handler_that_changes_the_project_during_a_change_is_refused(
    project: Project, event: str, act: Callable[[Project], Any]
) -> None:
    # Leave one command to undo and two to redo, so that both have work to do.
    for number in range(1, 4):
        project.execute(create(project, pt(f"pt_00{number}", 1.0, 2.0)))
    project.undo()
    project.undo()
    refused: list[str] = []

    def interfere(**_payload: Any) -> None:
        with pytest.raises(RuntimeError, match="during a change") as caught:
            act(project)
        refused.append(str(caught.value))

    project.bus.subscribe(event, interfere)
    project.redo()
    project.bus.unsubscribe(event, interfere)

    assert len(refused) == 1
    assert list(project.objects) == ["pt_001", "pt_002"]
    project.undo()
    assert list(project.objects) == ["pt_001"]


def test_project_loaded_handler_that_changes_the_project_is_refused(project: Project) -> None:
    project.bus.subscribe(PROJECT_LOADED, project.new)

    with pytest.raises(RuntimeError, match="during a change"):
        project.new()


def test_load_announces_a_selection_that_a_handler_made(
    scene: Project, scene_document: dict[str, Any]
) -> None:
    scene.select("pt_001")
    announced: list[str | None] = []

    def select_in_new_project(**_payload: Any) -> None:
        scene.select("pt_002")

    def announce(obj_id: str | None) -> None:
        announced.append(obj_id)

    scene.bus.subscribe(HISTORY_CHANGED, select_in_new_project)
    scene.bus.subscribe(SELECTION_CHANGED, announce)
    scene.load(scene_document)

    assert scene.selection == "pt_002"
    assert announced[-1] == "pt_002"


def test_project_can_be_changed_after_a_handler_raised(project: Project) -> None:
    project.bus.subscribe(CANVAS_STALE, raise_boom)
    with pytest.raises(RuntimeError, match="boom"):
        project.execute(create(project, pt("pt_001", 1.0, 2.0)))
    project.bus.unsubscribe(CANVAS_STALE, raise_boom)

    project.undo()

    assert not project.objects


def test_execute_whose_mutation_fails_keeps_the_redo_stack(project: Project) -> None:
    command = create(project, pt("pt_001", 1.0, 2.0))
    project.execute(command)
    project.undo()

    with pytest.raises(RuntimeError, match="boom"):
        project.execute(FailingCommand())

    assert project.redo() is command


def test_undo_of_cascade_delete_restores_everything_before_the_first_event(
    scene: Project,
) -> None:
    complete = set(scene.objects)
    order = list(scene.objects)
    scene.execute(delete(scene, "pt_001"))
    removed = complete - set(scene.objects)
    assert {"pt_001", "ln_001", "ci_001", "ba_001"} <= removed
    seen: list[tuple[str, set[str]]] = []
    scene.bus.subscribe(OBJECT_CREATED, lambda obj_id: seen.append((obj_id, set(scene.objects))))

    scene.undo()

    assert [obj_id for obj_id, _ in seen] == [obj_id for obj_id in order if obj_id in removed]
    assert all(store == complete for _, store in seen)


@pytest.mark.parametrize(
    ("obj_id", "changes"),
    [("ci_001", {"radius": -1.0}), ("ln_001", {"elevation": 3.0})],
    ids=["radius", "elevation"],
)
def test_modify_with_a_value_the_model_rejects_raises_before_anything_changes(
    scene: Project, recorder: Recorder, obj_id: str, changes: dict[str, float]
) -> None:
    scene.save()
    original = copy.deepcopy(scene.objects[obj_id])
    recorder.events.clear()

    with pytest.raises(ValueError, match=next(iter(changes))):
        ModifyObjectCommand(scene.objects, scene.dep_graph, scene.bus, obj_id, changes)

    assert scene.objects[obj_id] == original
    assert not scene.is_dirty
    assert not recorder.events


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("obj_id", ["pt_001", None])
def test_select_sets_selection_and_fires_event(
    scene: Project, recorder: Recorder, obj_id: str | None
) -> None:
    scene.save()
    recorder.events.clear()
    recorder.probe = lambda: scene.selection

    scene.select(obj_id)

    assert recorder.events == [(SELECTION_CHANGED, {"obj_id": obj_id}, obj_id)]
    assert scene.selection == obj_id
    assert not scene.is_dirty


def test_select_unknown_id_raises_and_keeps_selection(scene: Project, recorder: Recorder) -> None:
    scene.select("pt_001")
    recorder.events.clear()

    with pytest.raises(KeyError, match="pt_999"):
        scene.select("pt_999")

    assert scene.selection == "pt_001"
    assert not recorder.events


def by_cascade(project: Project) -> str:
    project.select("tg_001")
    project.execute(delete(project, "pt_001"))
    return "tg_001"


def by_undo_of_create(project: Project) -> str:
    project.select("tg_001")
    project.undo()
    return "tg_001"


def by_redo_of_delete(project: Project) -> str:
    project.execute(delete(project, "ry_001"))
    project.undo()
    project.select("ry_001")
    project.redo()
    return "ry_001"


def by_delete_with_failing_handler(project: Project) -> str:
    project.select("ry_001")
    project.bus.subscribe(OBJECT_DELETED, raise_boom)
    with pytest.raises(RuntimeError, match="boom"):
        project.execute(delete(project, "ry_001"))
    return "ry_001"


@pytest.mark.parametrize(
    "remove",
    [by_cascade, by_undo_of_create, by_redo_of_delete, by_delete_with_failing_handler],
)
def test_removing_the_selected_object_clears_selection_before_canvas_stale(
    scene: Project, recorder: Recorder, remove: Callable[[Project], str]
) -> None:
    removed = remove(scene)

    assert removed not in scene.objects
    assert scene.selection is None
    assert recorder.names[-2:] == [SELECTION_CHANGED, CANVAS_STALE]
    assert recorder.events[-2][1] == {"obj_id": None}


def test_canvas_goes_stale_even_if_a_selection_handler_raises(
    scene: Project, recorder: Recorder
) -> None:
    scene.select("ry_001")
    scene.bus.subscribe(SELECTION_CHANGED, raise_boom)

    with pytest.raises(RuntimeError, match="boom"):
        scene.execute(delete(scene, "ry_001"))

    assert scene.selection is None
    assert recorder.names[-1] == CANVAS_STALE


def test_removing_another_object_keeps_selection(scene: Project, recorder: Recorder) -> None:
    scene.select("pt_002")
    recorder.events.clear()

    scene.execute(delete(scene, "ry_001"))
    scene.undo()
    scene.redo()

    assert scene.selection == "pt_002"
    assert SELECTION_CHANGED not in recorder.names


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------


# In the order of ``ObjectType``.
PREFIXES = ("pt", "ln", "pg", "ry", "vc", "ci", "ba", "cy", "so", "tg")


@pytest.mark.parametrize("type_name", get_args(ObjectType))
def test_get_objects_of_type_returns_all_of_that_type_in_store_order(
    scene: Project, type_name: ObjectType
) -> None:
    prefixes = dict(zip(get_args(ObjectType), PREFIXES, strict=True))
    count = {"point": 7, "line": 2}.get(type_name, 1)

    found = scene.get_objects_of_type(type_name)

    assert [obj.id for obj in found] == [
        f"{prefixes[type_name]}_{number:03d}" for number in range(1, count + 1)
    ]


def test_get_objects_of_type_on_empty_project_returns_empty_list(project: Project) -> None:
    assert not project.get_objects_of_type("point")


# ---------------------------------------------------------------------------
# new() and load()
# ---------------------------------------------------------------------------


@pytest.fixture
def busy(project: Project) -> Project:
    """A dirty project with a selection and both history stacks filled."""
    for number in (70, 71):
        project.execute(create(project, pt(f"pt_{number:03d}", float(number), 0.0)))
    project.undo()
    project.select("pt_070")
    return project


def state_of(project: Project) -> tuple[Any, ...]:
    """Everything that ``new`` and ``load`` replace, without changing any of it."""
    return (
        list(project.objects),
        project.metadata.title,
        project.selection,
        project.is_dirty,
        project.history.can_undo,
        project.history.can_redo,
        copy.deepcopy(project.id_factory).next_id("pt"),
        project.dep_graph.dependents_of("pt_001"),
    )


def replace_by(how: str, project: Project, document: dict[str, Any]) -> None:
    if how == "new":
        project.new()
    else:
        project.load(document)


@pytest.mark.parametrize("how", ["new", "load"])
@pytest.mark.parametrize("selected", [True, False], ids=["selected", "unselected"])
def test_replacing_the_project_replaces_all_state_before_any_event(
    busy: Project,
    recorder: Recorder,
    document: dict[str, Any],
    how: str,
    selected: bool,
) -> None:
    if not selected:
        busy.select(None)
    recorder.events.clear()
    recorder.probe = lambda: state_of(busy)

    replace_by(how, busy, document)

    final = state_of(busy)
    assert final[2:6] == (None, False, False, False)
    assert all(state == final for _, _, state in recorder.events)
    own = [name for name in recorder.names if name != HISTORY_CHANGED]
    assert own == ([SELECTION_CHANGED] if selected else []) + [PROJECT_LOADED]
    assert recorder.names[0] == HISTORY_CHANGED


def test_new_empties_store_graph_and_metadata_and_restarts_counters(
    scene: Project,
) -> None:
    scene.metadata.title = "Old"
    old_objects = scene.objects

    scene.new()

    assert not scene.objects
    assert scene.objects is not old_objects
    assert old_objects, "the replaced store must not be emptied in place"
    assert scene.metadata.title == "Untitled"
    assert not scene.dep_graph.dependents_of("pt_001")
    assert scene.next_id("pt") == "pt_001"


def test_load_restores_objects_and_metadata_and_returns_warnings(
    project: Project, scene: Project, document: dict[str, Any]
) -> None:
    built = copy.deepcopy(scene.objects)
    project.new()

    warnings = project.load(document)

    assert project.objects == built
    assert project.metadata.title == "Survey"
    assert project.metadata.created == document["metadata"]["created"]
    assert len(warnings) == 1
    assert "'spline' (1), 'mesh' (1)" in warnings[0]


@pytest.mark.parametrize("event", [HISTORY_CHANGED, SELECTION_CHANGED])
def test_load_announces_the_new_project_even_if_an_earlier_handler_raises(
    scene: Project, recorder: Recorder, document: dict[str, Any], event: str
) -> None:
    scene.select("pt_001")
    scene.bus.subscribe(event, raise_boom)
    late: list[str] = []
    scene.bus.subscribe(PROJECT_LOADED, lambda: late.append(scene.metadata.title))
    recorder.events.clear()

    with pytest.raises(RuntimeError, match="boom"):
        scene.load(document)

    assert recorder.names == [HISTORY_CHANGED, SELECTION_CHANGED, PROJECT_LOADED]
    assert late == ["Survey"], "a listener after the history must be told as well"
    assert not scene.is_dirty and not scene.history.can_undo


def test_load_of_a_document_without_unknown_content_returns_no_warnings(
    project: Project, scene_document: dict[str, Any]
) -> None:
    assert not project.load(copy.deepcopy(scene_document))


@pytest.mark.parametrize(
    ("prefix", "expected"),
    [("pt", "pt_051"), ("zz", "zz_008"), ("ln", "ln_003"), ("tg", "tg_002")],
    ids=["unknown-object-above-known", "unknown-prefix", "line", "tangent"],
)
def test_load_seeds_id_counters_above_every_loaded_id(
    project: Project, document: dict[str, Any], prefix: str, expected: str
) -> None:
    project.next_id("zz")
    project.load(document)

    assert project.next_id(prefix) == expected


def test_load_discards_counters_of_the_previous_project(
    busy: Project, document: dict[str, Any]
) -> None:
    busy.load(document)

    assert busy.next_id("pt") == "pt_051"
    assert busy.next_id("ry") == "ry_002"


def test_load_rebuilds_the_graph_so_cascade_delete_works(
    project: Project, document: dict[str, Any]
) -> None:
    project.load(document)

    project.execute(delete(project, "pt_001"))

    assert set(project.objects) == {"pt_002", "pt_003", "pt_004", "pt_005", "pt_006"} | {
        "ln_002",
        "cy_001",
    }


def with_newer_major(doc: dict[str, Any]) -> None:
    doc["version"] = "2.0"


def without_metadata(doc: dict[str, Any]) -> None:
    del doc["metadata"]


def with_duplicate_id(doc: dict[str, Any]) -> None:
    doc["objects"].append(copy.deepcopy(doc["objects"][0]))


def with_dangling_reference(doc: dict[str, Any]) -> None:
    del doc["objects"][0]


@pytest.mark.parametrize(
    ("spoil", "error"),
    [
        (with_newer_major, VersionError),
        (without_metadata, ProjectFormatError),
        (with_duplicate_id, ProjectFormatError),
        (with_dangling_reference, ProjectFormatError),
    ],
)
def test_load_of_a_rejected_document_changes_nothing_and_fires_nothing(
    busy: Project,
    recorder: Recorder,
    document: dict[str, Any],
    spoil: Callable[[dict[str, Any]], None],
    error: type[ProjectFormatError],
) -> None:
    spoil(document)
    parts = (busy.objects, busy.metadata, busy.dep_graph, busy.id_factory)
    before = state_of(busy)
    recorder.events.clear()

    with pytest.raises(error):
        busy.load(document)

    assert state_of(busy) == before
    after = (busy.objects, busy.metadata, busy.dep_graph, busy.id_factory)
    assert all(old is new for old, new in zip(parts, after, strict=True))
    assert not recorder.events


# ---------------------------------------------------------------------------
# save()
# ---------------------------------------------------------------------------


def test_save_clears_dirty_without_touching_history_and_a_later_edit_sets_it(
    scene: Project, recorder: Recorder
) -> None:
    recorder.events.clear()

    saved = scene.save()

    assert not scene.is_dirty
    assert scene.history.can_undo
    assert not recorder.events
    assert saved["metadata"]["lastModified"] == scene.metadata.last_modified
    scene.undo()
    assert scene.is_dirty


def test_save_of_a_corrupted_object_raises_and_stays_dirty(scene: Project) -> None:
    stamp = scene.metadata.last_modified = "2000-01-01T00:00:00Z"
    vars(scene.objects["ci_001"])["radius"] = -1.0

    with pytest.raises(ValueError, match="ci_001"):
        scene.save()

    assert scene.is_dirty
    assert scene.metadata.last_modified == stamp


def test_save_after_an_edit_keeps_unknown_keys_and_objects(
    project: Project, document: dict[str, Any]
) -> None:
    project.load(document)
    project.execute(
        ModifyObjectCommand(
            project.objects, project.dep_graph, project.bus, "pt_001", {"name": "renamed"}
        )
    )

    saved = through_json(project.save())

    first = entry(saved, "pt_001")
    assert first is not None
    assert first["name"] == "renamed"
    assert first["future_object"] == 1
    assert first["properties"]["future_property"] == [True]
    assert saved["future_document"] == {"a": [1, 2]}
    assert saved["metadata"]["future_metadata"] == "m"
    assert saved["objects"][-2:] == document["objects"][-2:]


def test_save_drops_unknown_keys_of_a_deleted_object_until_the_delete_is_undone(
    project: Project, document: dict[str, Any]
) -> None:
    project.load(document)
    original = entry(document, "pt_001")

    project.execute(delete(project, "pt_001"))
    without = project.save()
    project.undo()
    restored = project.save()

    assert entry(without, "pt_001") is None
    assert "future_property" not in json.dumps(without)
    assert entry(restored, "pt_001") == original


# ---------------------------------------------------------------------------
# End to end
# ---------------------------------------------------------------------------


def typed[T](project: Project, obj_id: str, cls: type[T]) -> T:
    obj = project.objects[obj_id]
    assert isinstance(obj, cls)
    return obj


def test_full_scene_survives_save_load_edit_delete_undo_and_redo(scene: Project) -> None:
    assert {obj.type for obj in scene.objects.values()} == set(get_args(ObjectType))
    project = Project(EventBus())

    assert not project.load(through_json(scene.save()))
    assert project.objects == scene.objects
    loaded = copy.deepcopy(project.objects)

    project.execute(
        MovePointCommand(
            project.objects,
            project.dep_graph,
            project.bus,
            "pt_003",
            easting=10.0,
            northing=20.0,
        )
    )
    crossing = typed(project, "pt_007", Point)
    assert (crossing.easting, crossing.northing) == pytest.approx((10 / 3, 20 / 3))
    assert typed(project, "ln_001", Line).direction == pytest.approx(math.atan2(10.0, 20.0))
    assert typed(project, "vc_001", Vector).length == pytest.approx(math.hypot(10.0, 20.0))
    radius_azimuth = math.atan2(10.0 - 10 / 3, 5.0 - 20 / 3)
    tangent = typed(project, "tg_001", Tangent)
    assert math.cos(tangent.direction - radius_azimuth) == pytest.approx(0.0, abs=1e-9)

    project.execute(
        ModifyObjectCommand(
            project.objects, project.dep_graph, project.bus, "cy_001", {"name": "tower"}
        )
    )
    project.execute(delete(project, "pt_001"))
    assert "so_001" not in project.objects and "pt_007" not in project.objects
    edited = copy.deepcopy(project.objects)

    undone: list[Command] = []
    while (command := project.undo()) is not None:
        undone.append(command)
    assert len(undone) == 3
    assert project.objects == loaded

    while project.redo() is not None:
        pass
    assert project.objects == edited
    assert project.objects["cy_001"].name == "tower"
    reloaded = Project(EventBus())
    reloaded.load(through_json(project.save()))
    assert reloaded.objects == edited
