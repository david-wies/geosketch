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

"""The central coordinator of an open GeoSketch project.

:class:`Project` owns the object store, the selection, the undo history, the
dependency graph, the ID counters and the unsaved-changes flag. It does not
read or write files and never imports ``tkinter`` or ``matplotlib``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from geometry.models import GeoObject, ObjectType
from geometry.persistence import serializer
from geometry.persistence.schema import ProjectFormatError
from geometry.persistence.serializer import ProjectData, ProjectMetadata, utc_timestamp
from geometry.services.commands import Command, CommandHistory
from geometry.services.dep_graph import DependencyGraph
from geometry.utils.events import CANVAS_STALE, PROJECT_LOADED, SELECTION_CHANGED, EventBus
from geometry.utils.id_factory import IDFactory

__all__ = ["Project", "ProjectFormatError"]


def _empty_data() -> ProjectData:
    """Return the contents of a new, untitled project."""
    now = utc_timestamp()
    metadata = ProjectMetadata(title="Untitled", created=now, last_modified=now)
    return ProjectData(objects={}, metadata=metadata)


class Project:
    """Coordinate the object store, selection, undo history and dependency graph.

    Every change to the objects goes through :meth:`execute`, :meth:`undo` or
    :meth:`redo`; calling :attr:`history` directly leaves :attr:`is_dirty` and
    the selection out of date.

    :meth:`new` and :meth:`load` replace :attr:`objects`, :attr:`metadata`,
    :attr:`dep_graph` and :attr:`id_factory`, so do not keep references to them
    across those calls, and do not execute a command built before one.

    The object and history events fire while a change is still in progress, when
    :attr:`selection` may name an object that was just deleted. ``CANVAS_STALE``
    fires last, when everything is up to date.

    An event handler must not change the project while a change is in progress, which
    includes the handlers of ``CANVAS_STALE`` and ``PROJECT_LOADED``:
    :meth:`execute`, :meth:`undo`, :meth:`redo`, :meth:`new` and :meth:`load` then
    raise ``RuntimeError``, except that :meth:`undo` and :meth:`redo` still return
    None when there is nothing to do. The history is not up to date until its events
    have been delivered. Schedule such a change to run after the event instead.

    Fields
    ------
    objects : dict[str, GeoObject]
        The object store, keyed by ID. Read-only property; commands mutate it.
    metadata : ProjectMetadata
        Title, description and timestamps. Read-only property, but its fields can
        be edited; a caller that does so must set :attr:`is_dirty`.
    selection : str | None
        ID of the selected object. Read-only property; set it with :meth:`select`.
    history : CommandHistory
        Undo and redo buffers.
    dep_graph : DependencyGraph
        Reference edges between the objects.
    id_factory : IDFactory
        Allocator of object IDs.
    bus : EventBus
        Bus on which changes are announced.
    is_dirty : bool
        True when there are unsaved changes. A caller that fails to write the
        result of :meth:`save` must restore the earlier value.
    """

    def __init__(self, bus: EventBus) -> None:
        self.bus = bus
        self.history = CommandHistory(bus)
        self.dep_graph = DependencyGraph()
        self.id_factory = IDFactory()
        self.is_dirty = False
        self._selection: str | None = None
        self._is_changing = False
        self._data = _empty_data()

    @property
    def objects(self) -> dict[str, GeoObject]:
        """The object store of the open project."""
        return self._data.objects

    @property
    def metadata(self) -> ProjectMetadata:
        """The metadata of the open project."""
        return self._data.metadata

    @property
    def selection(self) -> str | None:
        """ID of the selected object, or None."""
        return self._selection

    def execute(self, cmd: Command) -> None:
        """Apply ``cmd``, record it for undo and fire ``CANVAS_STALE``.

        If ``cmd`` raises, the exception propagates, but the project is still
        marked dirty and the canvas stale, because an event handler can raise
        after the store has changed. Such a change is recorded and can be undone, so
        do not execute the command again: that raises ``ValueError``.
        """
        self._change(lambda: self.history.push(cmd))

    def undo(self) -> Command | None:
        """Reverse the newest command and return it, or None if there is none."""
        if not self.history.can_undo:
            return None
        return self._change(self.history.undo)

    def redo(self) -> Command | None:
        """Re-apply the last undone command and return it, or None if there is none."""
        if not self.history.can_redo:
            return None
        return self._change(self.history.redo)

    def select(self, obj_id: str | None) -> None:
        """Set the selection and fire ``SELECTION_CHANGED``.

        Raises
        ------
        KeyError
            If ``obj_id`` is not None and names no object in the store.
        """
        if obj_id is not None and obj_id not in self.objects:
            raise KeyError(f"Project.select: no object with id {obj_id!r}")
        self._selection = obj_id
        self.bus.fire(SELECTION_CHANGED, obj_id=obj_id)

    def get_objects_of_type(self, type_name: ObjectType) -> list[GeoObject]:
        """Return the objects whose ``type`` is ``type_name``, in store order."""
        return [obj for obj in self.objects.values() if obj.type == type_name]

    def next_id(self, prefix: str) -> str:
        """Mint the next object ID for ``prefix``, such as ``"pt"`` for a Point.

        The prefix is not the type name. An object whose ID has the wrong prefix for
        its type cannot be saved.
        """
        return self.id_factory.next_id(prefix)

    def new(self) -> None:
        """Replace the open project with an empty one.

        Fires the same events as :meth:`load`.
        """
        self._replace(_empty_data(), DependencyGraph(), IDFactory())

    def load(self, raw: dict[str, Any]) -> list[str]:
        """Replace the open project with the one in ``raw``.

        Fires ``HISTORY_CHANGED``, then ``SELECTION_CHANGED`` if something was
        selected, and ``PROJECT_LOADED`` last. A rejected document leaves the open
        project unchanged.

        An exception from an event handler arrives when the new project is already
        open. ``PROJECT_LOADED`` has still been fired, but the warnings are lost. This
        includes the ``RuntimeError`` that a handler gets for trying to change the
        project.

        Parameters
        ----------
        raw : dict[str, Any]
            The parsed JSON document.

        Returns
        -------
        list[str]
            Warnings to show to the user.

        Raises
        ------
        geometry.persistence.schema.ProjectFormatError
            If the document cannot be loaded. The open project is unchanged.
        RuntimeError
            If called by an event handler while a change is in progress. The open
            project is unchanged.
        """
        data = serializer.load(raw)
        graph = DependencyGraph()
        for obj in data.objects.values():
            graph.add(obj)
        id_factory = IDFactory()
        id_factory.reseed([*data.objects, *(obj["id"] for obj in data.unknown_objects)])
        self._replace(data, graph, id_factory)
        return list(data.warnings)

    def save(self) -> dict[str, Any]:
        """Return the project as a JSON-ready document and clear :attr:`is_dirty`.

        Updates ``metadata.last_modified``. No file is written. Raises
        ``ValueError`` and leaves :attr:`is_dirty` as it is if the document could
        not be loaded again.
        """
        raw = serializer.save(self._data)
        self.is_dirty = False
        return raw

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        """Refuse a change that starts while another one is in progress."""
        if self._is_changing:
            raise RuntimeError("an event handler must not change the project during a change")
        self._is_changing = True
        try:
            yield
        finally:
            self._is_changing = False

    def _change[T](self, action: Callable[[], T]) -> T:
        """Run a history action, then update dirty flag, selection and canvas."""
        with self._exclusive():
            self.is_dirty = True
            try:
                return action()
            finally:
                try:
                    if self.selection is not None and self.selection not in self.objects:
                        self.select(None)
                finally:
                    self.bus.fire(CANVAS_STALE)

    def _replace(self, data: ProjectData, graph: DependencyGraph, id_factory: IDFactory) -> None:
        """Swap in a whole new project state, then announce it.

        ``PROJECT_LOADED`` fires even if a handler of an earlier event raises,
        because the listeners would otherwise keep showing the old project.
        """
        with self._exclusive():
            had_selection = self.selection is not None
            self._data = data
            self.dep_graph = graph
            self.id_factory = id_factory
            self._selection = None
            self.is_dirty = False
            try:
                # CommandHistory also clears on PROJECT_LOADED, but a listener
                # subscribed before it would see the old project's undo state.
                self.history.clear()
            finally:
                try:
                    if had_selection:
                        self.bus.fire(SELECTION_CHANGED, obj_id=self.selection)
                finally:
                    self.bus.fire(PROJECT_LOADED)
