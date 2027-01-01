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

"""Command pattern and undo/redo history for GeoSketch mutations.

Every user-visible change to the object store — create, delete, modify, move,
re-vertex, bulk-import — is expressed as a :class:`Command`: an object that
knows how to apply itself (:meth:`Command.do`) and how to reverse itself
(:meth:`Command.undo`). :class:`CommandHistory` records the applied commands in
a bounded undo buffer and a redo stack, so the UI can step backwards and
forwards through the edit history.

Why a command per mutation, rather than diffing snapshots
---------------------------------------------------------
The object store is a flat ``dict[str, GeoObject]`` keyed by ID string, and
every inter-object reference is an ID string rather than a memory pointer (see
``CLAUDE.md`` §4). That means a command can swap a whole object *instance* in
and out of the dict on do/undo without breaking any referrer — nobody holds a
pointer to the old instance.

Two restore strategies coexist, chosen per command:

* **Before and after copies** — the three *editing* commands
  (:class:`ModifyObjectCommand`, :class:`MovePointCommand`,
  :class:`ModifyPolygonVerticesCommand`) take :func:`copy.deepcopy` snapshots of
  the affected objects before the edit and build separate copies with the new
  state. Do and undo install one or the other verbatim, which is simpler and more
  robust than computing field-level diffs.
* **Live-instance swap** — :class:`CreateObjectCommand` reuses the single live
  instance it was handed, and :class:`CascadeDeleteCommand` stores live
  references to the instances it removes. No deepcopy is needed because a
  removed (or not-yet-inserted) instance is never mutated in place while it is
  out of the store, so swapping it back in restores the original field state
  faithfully.

Collaborators, not a Project
----------------------------
:class:`~geometry.project.Project` owns the object store and pushes commands
into a :class:`CommandHistory`. Each command is nevertheless constructed with
the three live collaborators it needs, so ``services/`` never imports
``project.py``:

* ``objects`` — the ``dict[str, GeoObject]`` object store (ID -> object);
* ``graph`` — the :class:`~geometry.services.dep_graph.DependencyGraph` that
  tracks reference edges for cascade delete and dependent recompute;
* ``bus`` — the :class:`~geometry.utils.events.EventBus` that notifies the UI.

This module imports only models, services, and utils — never ``tkinter`` or
``matplotlib``.

Recompute on geometry change
----------------------------
:class:`MovePointCommand` and :class:`ModifyPolygonVerticesCommand` derive new
field values rather than merely restoring a snapshot: either edit changes the
stored directions, lengths or positions of the objects that depend on the edited
one. The recompute itself lives in :mod:`geometry.services.recompute`.
"""

from __future__ import annotations

import copy
import dataclasses
import logging
import math
from collections import deque
from collections.abc import Collection, Mapping, Sequence
from numbers import Real
from typing import Any, Protocol, runtime_checkable

from geometry.models import GeoObject
from geometry.models.common import is_hex_color
from geometry.models.point import Point
from geometry.models.polygon import Polygon
from geometry.services import validation
from geometry.services.dep_graph import DependencyGraph
from geometry.services.geometry import is_convex as _is_convex
from geometry.services.geometry import signed_area as _signed_area
from geometry.services.recompute import recompute_dependents
from geometry.utils.events import (
    HISTORY_CHANGED,
    OBJECT_CREATED,
    OBJECT_DELETED,
    OBJECT_MODIFIED,
    PROJECT_LOADED,
    EventBus,
)

__all__ = [
    "MAX_HISTORY",
    "REFERENCE_FIELDS",
    "BulkImportCommand",
    "CascadeDeleteCommand",
    "Command",
    "CommandHistory",
    "CreateObjectCommand",
    "IntersectionLostError",
    "ModifyObjectCommand",
    "ModifyPolygonVerticesCommand",
    "MovePointCommand",
    "independent_copy",
]

_logger = logging.getLogger(__name__)


def _require(objects: dict[str, GeoObject], obj_id: str, cmd_name: str) -> GeoObject:
    """Return ``objects[obj_id]`` or raise a contextual :class:`KeyError`.

    The command constructors look up their target object by ID before
    snapshotting it. A plain ``objects[obj_id]`` lookup raises a bare
    :class:`KeyError` carrying only the missing key, which gives no hint about
    *which* command failed or *why* the id matters. This helper centralises the
    lookup so every missing-id precondition fails with the command name and the
    missing id named in the message, while preserving the :class:`KeyError`
    type that callers already expect from a dict miss.

    Parameters
    ----------
    objects : dict[str, GeoObject]
        The object store to look the id up in.
    obj_id : str
        The id the command requires to be present.
    cmd_name : str
        Human-readable command name, used only to contextualise the error.

    Returns
    -------
    GeoObject
        The live object stored under ``obj_id``.

    Raises
    ------
    KeyError
        If ``obj_id`` is absent from ``objects``. The exception message names
        ``cmd_name`` and ``obj_id``.
    """
    try:
        return objects[obj_id]
    except KeyError as exc:
        raise KeyError(f"{cmd_name}: no object with id {obj_id!r} in the store") from exc


def _is_real_number(value: Any) -> bool:
    """Tell whether ``value`` is a number that a project file can hold.

    ``bool`` is a subclass of ``int`` but is saved as a flag. ``Decimal`` and NumPy
    arrays are not real numbers in this sense, although ``math.isfinite`` takes them.
    """
    return isinstance(value, Real) and not isinstance(value, bool)


def _to_float(value: Any) -> float:
    """Convert a real number to ``float``, or to infinity if it is too large for one.

    ``float`` raises ``OverflowError`` for such a number. Infinity fails the checks for
    a finite value instead, so the caller gets their ``ValueError``.
    """
    try:
        return float(value)
    except OverflowError:
        return math.inf if value > 0 else -math.inf


def _require_finite_move(
    point_id: str, easting: float, northing: float, altitude: float | None
) -> None:
    """Reject a coordinate that is not a finite number for :class:`MovePointCommand`.

    :meth:`MovePointCommand.do` installs the moved point via a deep copy plus
    attribute writes, which bypasses ``Point.__post_init__`` and therefore its
    finiteness check — so a NaN/inf easting/northing/altitude would silently
    install a corrupt Point. This mirrors the model-level guard, which
    :class:`ModifyObjectCommand` gets by building its edited copy with the model's
    constructor, and raises before any snapshot or mutation. ``altitude`` of
    ``None`` means "leave the existing altitude untouched" and is skipped.

    Raises
    ------
    ValueError
        If any supplied coordinate is not a finite real number. The message names the
        offending axis and the point id.
    """
    requested = {"easting": easting, "northing": northing}
    if altitude is not None:
        requested["altitude"] = altitude
    for axis_name, axis_value in requested.items():
        # The message shows the converted value, because Python refuses to print an
        # integer of more than 4,300 digits.
        shown = _to_float(axis_value) if _is_real_number(axis_value) else axis_value
        if not _is_real_number(axis_value) or not math.isfinite(shown):
            raise ValueError(
                f"MovePointCommand: {axis_name} must be a finite number; got "
                f"{shown!r} (point {point_id!r})"
            )


class IntersectionLostError(ValueError):
    """An edit would take intersection Points away from their parents.

    Raised while a command is constructed, before anything changes, so that the
    UI can ask the user first. To go ahead, construct the command again with
    ``detach=True``: the Points then become ordinary ones.

    Fields
    ------
    action : str
        The rejected edit, for example ``"move point 'pt_001'"``.
    point_ids : tuple[str, ...]
        Sorted IDs of the Points that would lose their parents.
    dependent_ids : tuple[str, ...]
        Sorted IDs of everything built on those Points, directly or not, except
        the Points already in ``point_ids``.
    """

    def __init__(
        self, action: str, point_ids: tuple[str, ...], dependent_ids: tuple[str, ...]
    ) -> None:
        # All three go to the base class, so that copying and pickling work.
        super().__init__(action, point_ids, dependent_ids)
        self.action = action
        self.point_ids = point_ids
        self.dependent_ids = dependent_ids

    def __str__(self) -> str:
        return (
            f"Cannot {self.action} without detaching intersection point(s) "
            f"{', '.join(self.point_ids)} from their parents"
        )


def _require_detach(
    lost: Collection[str], graph: DependencyGraph, action: str, *, detach: bool
) -> None:
    """Raise :class:`IntersectionLostError` if Points are ``lost`` without ``detach``."""
    if not lost or detach:
        return
    built_on = {dep_id for point_id in lost for dep_id in graph.dependents_of(point_id)}
    raise IntersectionLostError(
        action, tuple(sorted(lost)), tuple(sorted(built_on.difference(lost)))
    )


def independent_copy(
    point: Point,
    new_id: str,
    *,
    easting: float,
    northing: float,
    altitude: float | None = None,
) -> Point:
    """Return an ordinary Point at a new position that looks like ``point``.

    This is the "Create new point" answer to an :class:`IntersectionLostError`:
    pass the result to :class:`CreateObjectCommand`, and the original stays as it
    is. The copy keeps the colour, alpha and visibility, has no parents, and is
    named after the original plus ``_new``.

    Parameters
    ----------
    point : Point
        The Point to copy (not changed).
    new_id : str
        ID of the copy.
    easting, northing : float
        Position of the copy.
    altitude : float or None
        Altitude of the copy; ``None`` keeps that of ``point``.
    """
    return dataclasses.replace(
        point,
        id=new_id,
        name=f"{point.name}_new",
        easting=easting,
        northing=northing,
        altitude=point.altitude if altitude is None else altitude,
        parent_ids=None,
    )


def _install(
    objects: dict[str, GeoObject],
    graph: DependencyGraph,
    snapshot: Mapping[str, GeoObject],
) -> None:
    """Write ``snapshot`` into the store and register its graph edges again.

    Registering changes nothing for an object whose references are the same.
    """
    for obj in snapshot.values():
        graph.add(obj)
    objects.update(snapshot)


def _fire_modified(bus: EventBus, snapshot: Mapping[str, GeoObject]) -> None:
    """Fire :data:`OBJECT_MODIFIED` per object, in the snapshot's own order.

    Call it only once the whole snapshot is in the store, so a handler never sees
    a half-applied change.
    """
    for oid in snapshot:
        bus.fire(OBJECT_MODIFIED, obj_id=oid)


#: Maximum number of commands retained in the undo buffer. Older commands are
#: silently dropped once this bound is exceeded (the ``deque`` ``maxlen``
#: semantics). Redo is unbounded between actions but is cleared whenever a fresh
#: command is pushed, so it never grows past the undo bound either.
MAX_HISTORY = 100

#: Names of fields that hold inter-object **references** (ID strings or ID
#: sequences). Mutating any of these changes which objects an object depends on,
#: which means the dependency graph's edge set must be rebuilt — work that
#: :class:`ModifyObjectCommand` deliberately does NOT do. Changing one through
#: that command would leave the graph stale (a cascade delete or recompute would
#: silently miss the new/old referent), so :class:`ModifyObjectCommand` rejects
#: any change whose key is in this set and steers callers to the create/delete or
#: vertex commands, which keep the graph in sync. The set is the union of every
#: reference field consumed by :func:`geometry.services.dep_graph.deps_for_type`
#: (all ten types), plus ``shape_type``, which states the type that ``shape_id``
#: refers to and must not change without it. Keep it in lockstep with that function
#: if a new reference field is ever added.
REFERENCE_FIELDS = frozenset(
    {
        "parent_ids",  # Point
        "point_a_id",  # Line
        "point_b_id",  # Line
        "point_ids",  # Polygon
        "origin_id",  # Ray, Vector
        "endpoint_id",  # Vector
        "center_id",  # Circle, Ball
        "base_center_id",  # Cylinder
        "shape_id",  # Tangent
        "shape_type",  # Tangent
        "point_id",  # Tangent
        "layers",  # Solid
    }
)


#: Editable fields whose values the models do not check.
_COLOR_FIELDS = frozenset({"color", "line_color", "fill_color"})
_NUMBER_FIELDS = frozenset(
    {
        "alpha",
        "direction",
        "elevation",
        "length",
        "radius",
        "height",
        "axis_azimuth",
        "axis_elevation",
    }
)


def _require_field_types(changes: Mapping[str, Any], obj_id: str) -> None:
    """Reject a new value that the models would accept but a file cannot hold.

    Raises
    ------
    ValueError
        If a name is not a string, a color is not ``#RRGGBB``, ``visibility`` is not
        a ``bool``, or a numeric field is not a real number.
    """
    for key, value in changes.items():
        if key == "name":
            valid, label = isinstance(value, str), "a string"
        elif key in _COLOR_FIELDS:
            valid, label = is_hex_color(value), "a color such as '#FF0000'"
        elif key in _NUMBER_FIELDS:
            valid, label = _is_real_number(value), "a real number"
        elif key == "visibility":
            valid, label = isinstance(value, bool), "a bool"
        else:
            continue
        if not valid:
            raise ValueError(
                f"ModifyObjectCommand: {key} must be {label}; got {value!r} (object {obj_id!r})"
            )


#: Point coordinates. :class:`ModifyObjectCommand` rejects them because it neither
#: recomputes the dependents nor checks for lost intersections;
#: :class:`MovePointCommand` does both.
_COORDINATE_FIELDS = frozenset({"easting", "northing", "altitude"})


@runtime_checkable
class Command(Protocol):
    """Structural protocol for an undoable mutation.

    Any object exposing a ``description`` string, an ``is_applied`` flag and
    :meth:`do` and :meth:`undo` methods satisfies this protocol;
    :class:`CommandHistory` relies only on these members and never on a concrete
    base class, so command classes need not inherit from anything. ``@runtime_checkable`` lets tests
    assert ``isinstance(cmd, Command)`` structurally.

    Caveat: ``@runtime_checkable`` only checks **member presence**. An
    ``isinstance(cmd, Command)`` test passes as long as the object has
    ``description``, ``is_applied``, ``do`` and ``undo`` attributes — it does
    *not* verify their signatures, that ``do``/``undo`` are callable with no required arguments, or
    that ``description`` is actually a ``str``. Treat a passing check as "looks
    structurally command-shaped", not as a full contract guarantee.

    The contract is that :meth:`undo` exactly reverses the state change made by
    the most recent :meth:`do`, so that an arbitrary ``do``/``undo``/``do`` …
    sequence is always consistent with the object store.

    Both methods first complete the whole store and graph change, then update
    :attr:`is_applied`, and only then fire events. An event handler can raise, and
    :class:`CommandHistory` reads the flag to tell that from a failed change. A
    change that fails must be rolled back and leave the flag as it was.

    Fields
    ------
    description : str
        Short human-readable label for the command (e.g. shown in an Edit menu
        "Undo <description>" item).
    is_applied : bool
        Whether the command's change is in the store. False until the first
        :meth:`do`.
    """

    description: str
    is_applied: bool

    def do(self) -> None:
        """Apply the mutation to the object store and graph, then fire events."""

    def undo(self) -> None:
        """Reverse the mutation applied by the most recent :meth:`do`."""


class CommandHistory:
    """Bounded undo buffer plus redo stack over :class:`Command` objects.

    The undo buffer is a :class:`collections.deque` capped at :data:`MAX_HISTORY`
    entries: pushing past the cap silently discards the oldest command, which is
    the standard "you can only undo the last N actions" behaviour. The redo
    stack is an ordinary list, cleared every time a *new* command is pushed —
    once you take a fresh action, the branch you had undone is no longer
    reachable.

    Every state-changing method fires :data:`~geometry.utils.events.HISTORY_CHANGED`
    carrying the current :attr:`can_undo` / :attr:`can_redo` flags, so a toolbar
    can enable/disable its Undo/Redo controls without polling. The history also
    subscribes to :data:`~geometry.utils.events.PROJECT_LOADED` and clears itself
    when a new project is loaded — undo history from the previous project is
    meaningless against the new object store.

    The bus is **required** (no ``None`` default): a missing bus would silently
    disable the :data:`PROJECT_LOADED` self-clear, a real behavioural divergence,
    and is inconsistent with the command classes which all require a non-optional
    bus. Event-agnostic tests can simply pass a fresh ``EventBus()`` with no
    subscribers, which makes every ``fire`` a no-op.

    Exceptions
    ----------
    A command raises either because its change failed, and was rolled back, or
    because an event handler raised after the change (:meth:`EventBus.fire`
    propagates). :attr:`Command.is_applied` tells the two apart, and the stacks
    follow it:

    * **Failed change** — the command stays where it was, no
      :data:`HISTORY_CHANGED` fires, and the caller can retry.
    * **Failed handler** — the store has changed, so the command moves as usual
      and :data:`HISTORY_CHANGED` fires. The change stays undoable and an undo
      stays redoable.

    The exception propagates in both cases. After a failed handler, the command's
    remaining events are not delivered. If a :data:`HISTORY_CHANGED` handler then
    raises too, its exception propagates with the first one as ``__context__``.

    Fields
    ------
    _bus : EventBus
        Event bus used to publish :data:`HISTORY_CHANGED` and to receive
        :data:`PROJECT_LOADED`.
    _undo : collections.deque[Command]
        Applied commands, oldest at the left, newest at the right. Capped at
        :data:`MAX_HISTORY`; overflow drops the oldest entry.
    _redo : list[Command]
        Commands that have been undone and may be re-applied, newest on top
        (end of the list). Cleared by :meth:`push`.
    """

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._undo: deque[Command] = deque(maxlen=MAX_HISTORY)
        self._redo: list[Command] = []
        # Clear history on project load: undo entries reference objects from
        # the previous project and would corrupt the freshly loaded store.
        bus.subscribe(PROJECT_LOADED, self._on_project_loaded)

    def _on_project_loaded(self) -> None:
        """Clear all history when a new project is loaded (bus handler).

        Does nothing if :class:`~geometry.project.Project` has already cleared it, so
        a :data:`HISTORY_CHANGED` handler that raises cannot do so a second time and
        keep :data:`PROJECT_LOADED` from the listeners after this one.
        """
        if self.can_undo or self.can_redo:
            self.clear()

    def _fire_history_changed(self) -> None:
        """Publish :data:`HISTORY_CHANGED` with the current undo/redo flags."""
        self._bus.fire(HISTORY_CHANGED, can_undo=self.can_undo, can_redo=self.can_redo)

    @property
    def can_undo(self) -> bool:
        """Whether at least one command is available to undo."""
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        """Whether at least one undone command is available to redo."""
        return bool(self._redo)

    def push(self, cmd: Command) -> None:
        """Apply ``cmd`` and record it as the newest undoable command.

        A command whose change fails never enters the history. Otherwise it is
        appended to the undo buffer and the redo stack is cleared, because a new
        action invalidates any previously undone branch. This also happens when an
        event handler raises; see the class docstring.

        Parameters
        ----------
        cmd : Command
            The command to apply and record.

        Raises
        ------
        ValueError
            If ``cmd`` is already applied. Applying it again would overwrite the
            state that its undo restores.
        """
        if cmd.is_applied:
            raise ValueError(f"CommandHistory.push: {cmd.description!r} is already applied")
        try:
            cmd.do()
        finally:
            if cmd.is_applied:
                self._undo.append(cmd)
                self._redo.clear()
                self._fire_history_changed()

    def undo(self) -> Command | None:
        """Reverse the newest command and move it to the redo stack.

        A command whose reversal fails stays on the undo stack and can be
        retried. One whose event handler raises moves to the redo stack; see the
        class docstring.

        Returns
        -------
        Command or None
            The command that was undone, or ``None`` if the undo buffer was
            empty (no-op).
        """
        if not self._undo:
            return None
        cmd = self._undo[-1]  # peek; it stays there if the reversal fails
        try:
            cmd.undo()
        finally:
            if not cmd.is_applied:
                self._undo.pop()
                self._redo.append(cmd)
                self._fire_history_changed()
        return cmd

    def redo(self) -> Command | None:
        """Re-apply the most recently undone command.

        A command whose change fails stays on the redo stack and can be retried.
        One whose event handler raises moves to the undo stack; see the class
        docstring.

        Returns
        -------
        Command or None
            The command that was re-applied, or ``None`` if the redo stack was
            empty (no-op).
        """
        if not self._redo:
            return None
        cmd = self._redo[-1]  # peek; it stays there if the change fails
        try:
            cmd.do()
        finally:
            if cmd.is_applied:
                self._redo.pop()
                self._undo.append(cmd)
                self._fire_history_changed()
        return cmd

    def clear(self) -> None:
        """Empty both the undo buffer and the redo stack.

        Fires :data:`HISTORY_CHANGED` so listeners disable their controls. Called by
        :class:`~geometry.project.Project` when it replaces its contents, and by the
        :data:`PROJECT_LOADED` handler if there is still something to clear.
        """
        self._undo.clear()
        self._redo.clear()
        self._fire_history_changed()

    def close(self) -> None:
        """Detach from the bus and drop all history, releasing the instance.

        The constructor subscribes :meth:`_on_project_loaded` to
        :data:`PROJECT_LOADED`, and :meth:`EventBus.subscribe` retains its
        handlers by strong reference — so a ``CommandHistory`` that is simply
        dropped would stay alive (and keep firing its handler) as long as the
        bus does. Call ``close`` on teardown to unsubscribe that handler and
        clear both stacks; afterwards the history no longer reacts to any event
        and is safe to discard. ``close`` is idempotent: a second call merely
        unsubscribes an already-absent handler (a no-op) and re-clears empty
        stacks.
        """
        self._bus.unsubscribe(PROJECT_LOADED, self._on_project_loaded)
        self._undo.clear()
        self._redo.clear()


class CreateObjectCommand:
    """Create a single object: insert it into the store and register its edges.

    :meth:`do` adds ``obj`` to the store and registers its dependency edges via
    :meth:`DependencyGraph.add` (which derives the edge set from ``obj.type``),
    then fires :data:`OBJECT_CREATED`. :meth:`undo` unregisters the object and
    removes it, firing :data:`OBJECT_DELETED`. Because references are ID
    strings, re-inserting the same instance on redo restores every referrer
    automatically.

    Single-call semantics: this command assumes :meth:`do` runs before
    :meth:`undo`. :class:`CommandHistory` always calls :meth:`do` first (via
    :meth:`CommandHistory.push`), so no guard is needed in normal use. Calling
    :meth:`undo` prematurely (before any :meth:`do`) would attempt to remove an
    object that the store never received; that missing-key case is handled
    defensively as a logged no-op rather than a bare ``KeyError``.

    Fields
    ------
    description : str
        ``"Create <type> '<name>'"``, captured from ``obj`` at construction.
    is_applied : bool
        See :class:`Command`.
    _objects : dict[str, GeoObject]
        The object store this command mutates.
    _graph : DependencyGraph
        The dependency graph kept in sync with the store.
    _bus : EventBus
        Event bus for create/delete notifications.
    _obj : GeoObject
        The object to create. The same instance is re-used across do/undo/redo.
    """

    def __init__(
        self,
        objects: dict[str, GeoObject],
        graph: DependencyGraph,
        bus: EventBus,
        obj: GeoObject,
    ) -> None:
        self._objects = objects
        self._graph = graph
        self._bus = bus
        self._obj = obj
        self.is_applied = False
        self.description = f"Create {obj.type} '{obj.name}'"

    def do(self) -> None:
        """Insert the object, register its edges, fire :data:`OBJECT_CREATED`.

        The store insert and graph registration are made atomic: if
        :meth:`DependencyGraph.add` raises (e.g. a malformed reference field), the
        just-inserted store entry is removed before the exception propagates, so a
        failed create never leaves the object orphaned in the store with no graph
        edges. This also keeps :class:`BulkImportCommand`'s rollback exact, since
        a failed wrapped create contributes no partial state of its own.
        """
        self._objects[self._obj.id] = self._obj
        try:
            self._graph.add(self._obj)
        except Exception:
            _logger.exception(
                "CreateObjectCommand.do: graph registration failed for %r; "
                "removing the just-inserted store entry",
                self._obj.id,
            )
            del self._objects[self._obj.id]
            raise
        self.is_applied = True
        self._bus.fire(OBJECT_CREATED, obj_id=self._obj.id)

    def undo(self) -> None:
        """Unregister the object, remove it, fire :data:`OBJECT_DELETED`.

        Guards the store removal: if the object was already removed out-of-band
        (so ``self._obj.id`` is absent from the store) the store removal is a
        logged no-op rather than a bare ``KeyError``. The graph is still
        unregistered in that branch: :meth:`DependencyGraph.unregister` is
        idempotent at its default ``strict=False``, so unregistering an id whose
        store entry is already gone simply prunes any stale graph edge and keeps
        the store and graph in sync (whereas skipping it would leave a dangling
        edge for an object the store no longer holds). No :data:`OBJECT_DELETED`
        fires in that branch — nothing was removed from the store — so it returns
        immediately after the idempotent unregister. On the normal path the
        object is unregistered, removed, and the delete event fired.
        """
        if self._obj.id not in self._objects:
            _logger.warning(
                "CreateObjectCommand.undo: object %r already absent from the store; "
                "treating store removal as a no-op and unregistering (idempotently) "
                "to keep the graph in sync",
                self._obj.id,
            )
            self._graph.unregister(self._obj.id)
            self.is_applied = False
            return
        # Unregister first: it checks its edges before changing anything, so if that
        # check raises, both the graph and the store are as they were.
        self._graph.unregister(self._obj.id)
        del self._objects[self._obj.id]
        self.is_applied = False
        self._bus.fire(OBJECT_DELETED, obj_ids=[self._obj.id])


class CascadeDeleteCommand:
    """Delete an object and its full transitive dependent closure.

    Deleting a Point must also delete every Line/Ray/Vector/Circle/Tangent/
    Polygon that references it, transitively (``CLAUDE.md`` §5). :meth:`do`
    computes the closure from the graph, snapshots every affected live instance,
    removes them all from the store and graph, then fires a single
    :data:`OBJECT_DELETED` carrying the whole removed ID set. :meth:`undo`
    re-inserts every snapshot and re-registers its edges, firing
    :data:`OBJECT_CREATED` per restored object.

    The closure is recomputed inside :meth:`do` (not captured once at
    construction), so a redo after an intervening undo re-derives the identical
    set from the restored graph. The deleted instances are never mutated while
    out of the store, so the snapshot preserves their original IDs and field
    state for a faithful restore.

    Single-call semantics: this command assumes :meth:`do` runs before
    :meth:`undo`. :class:`CommandHistory` always calls :meth:`do` first, so no
    guard is required; a premature :meth:`undo` (before any :meth:`do`) simply
    iterates an empty snapshot and is a harmless no-op.

    Atomicity: :meth:`do` removes each ``(store entry, graph edge set)`` pair in
    turn, but if any removal raises mid-cascade it restores every pair already
    removed before re-raising, so the store and graph never disagree about a
    half-deleted closure (and no :data:`OBJECT_DELETED` fires for a failed
    cascade).

    Fields
    ------
    description : str
        ``"Delete <type> '<name>'"`` for the root, captured at construction
        (the root is gone from the store after :meth:`do`, so the label cannot
        be derived lazily).
    is_applied : bool
        See :class:`Command`.
    _objects : dict[str, GeoObject]
        The object store this command mutates.
    _graph : DependencyGraph
        The dependency graph kept in sync with the store.
    _bus : EventBus
        Event bus for create/delete notifications.
    _root_id : str
        ID of the object whose deletion triggers the cascade.
    _snapshot : dict[str, GeoObject]
        Live instances removed by the most recent :meth:`do`, keyed by ID, used
        to restore them on :meth:`undo`. Empty until the first :meth:`do`.
    """

    def __init__(
        self,
        objects: dict[str, GeoObject],
        graph: DependencyGraph,
        bus: EventBus,
        root_id: str,
    ) -> None:
        self._objects = objects
        self._graph = graph
        self._bus = bus
        self._root_id = root_id
        self.is_applied = False
        root = _require(objects, root_id, "CascadeDeleteCommand")
        self.description = f"Delete {root.type} '{root.name}'"
        self._snapshot: dict[str, GeoObject] = {}

    def do(self) -> None:
        """Remove the root plus its dependent closure; fire one delete event.

        Removal is atomic: if any per-object removal raises mid-cascade, every
        already-removed object is re-inserted and re-registered before the
        exception propagates, so the store and graph are restored exactly to
        their pre-:meth:`do` state and no partial deletion persists.
        """
        closure = self._graph.dependents_of(self._root_id) | {self._root_id}
        # Store the live instances directly: they are not mutated while deleted,
        # so their original IDs/state are preserved for a faithful undo. Store
        # order keeps the result independent of set iteration order.
        self._snapshot = {oid: obj for oid, obj in self._objects.items() if oid in closure}
        store_removed: list[GeoObject] = []
        try:
            for oid, obj in self._snapshot.items():
                del self._objects[oid]
                store_removed.append(obj)  # record before the graph call can raise
                self._graph.unregister(oid)
        except Exception as original_exc:  # noqa: BLE001  # pylint: disable=broad-exception-caught
            self._rollback_failed_do(store_removed, original_exc)
        else:
            # Fire only on the success path. ``_rollback_failed_do`` always
            # re-raises today, but pinning the fire to ``else`` keeps it
            # structurally unreachable after a rollback even if that method is
            # ever changed to recover instead of propagate.
            self.is_applied = True
            self._bus.fire(OBJECT_DELETED, obj_ids=list(self._snapshot))

    def _rollback_failed_do(
        self, store_removed: list[GeoObject], original_exc: BaseException
    ) -> None:
        """Undo a partially-applied :meth:`do` cascade, then re-raise.

        Restore the store from the objects removed so far, then re-register
        EVERY snapshot object's edges: unregistering one object collaterally
        prunes the forward back-edges of *other* objects that referenced it, so
        re-adding only the fully-removed ones would leave those siblings missing
        edges. ``add`` replaces (it does not accumulate), so re-adding an object
        that is still registered is a safe no-op that reinstates its edges.

        The rollback is fault-tolerant: every restore step is still attempted
        even when one fails. But — mirroring :meth:`undo` — a rollback step that
        itself raises is NOT silently swallowed: its exception is collected and,
        after the remaining steps run, surfaced as a distinct
        :class:`RuntimeError` chained to ``original_exc``, so a partially-failed
        rollback cannot leave the store and graph silently disagreeing. When
        every rollback step succeeds ``original_exc`` is re-raised unchanged.
        ``_snapshot`` is always cleared first, so even a partially-failed
        rollback cannot leave a later :meth:`undo` re-applying this failed
        delete.
        """
        _logger.error(
            "CascadeDeleteCommand.do: failed mid-cascade for root %r after "
            "removing %d store entr(ies); rolling back",
            self._root_id,
            len(store_removed),
            exc_info=original_exc,
        )
        failures: list[tuple[str, BaseException]] = []
        for obj in store_removed:
            try:
                self._objects[obj.id] = obj
            except Exception as rollback_exc:  # pylint: disable=broad-exception-caught
                _logger.exception(
                    "CascadeDeleteCommand.do: rollback failed to restore store "
                    "entry %r; continuing",
                    obj.id,
                )
                failures.append((obj.id, rollback_exc))
        for obj in self._snapshot.values():
            try:
                self._graph.add(obj)
            except Exception as rollback_exc:  # pylint: disable=broad-exception-caught
                _logger.exception(
                    "CascadeDeleteCommand.do: rollback failed to re-register "
                    "edges for %r; continuing",
                    obj.id,
                )
                failures.append((obj.id, rollback_exc))
        self._snapshot = {}
        if failures:
            failed_ids = [oid for oid, _ in failures]
            raise RuntimeError(
                f"CascadeDeleteCommand.do: rollback of a failed cascade for "
                f"root {self._root_id!r} could not be completed; "
                f"the original mid-cascade op raised {original_exc!r} and "
                f"rollback of object(s) {failed_ids!r} also failed "
                f"({failures[0][1]!r}); store and graph may disagree"
            ) from original_exc
        raise original_exc

    def undo(self) -> None:
        """Re-insert every removed object and re-register its edges.

        Restoration is atomic and mirrors the hardened :meth:`do` rollback: each
        snapshot object is re-inserted into the store and re-registered in the
        graph in turn. :data:`OBJECT_CREATED` then fires per object, once all of
        them are back, so a handler can follow any reference; a handler that
        raises leaves the objects restored. If any restore step
        raises mid-restore, the partial restore is rolled back — the store
        entries re-inserted so far are removed and their graph edges unregistered
        (idempotently, at ``strict=False``).

        Rollback symmetry with :meth:`do`. The rollback loop still *attempts*
        every cleanup step even when one fails (fault-tolerant intent), but —
        unlike a silently swallowed failure — a rollback step that itself raises
        is **not** discarded: its exception is collected and, after the remaining
        steps have been attempted, surfaced as a distinct :class:`RuntimeError`
        chained (via ``raise ... from``) to the original mid-restore exception.
        This prevents the store and graph drifting into silent disagreement when
        cleanup partially fails. When every rollback step succeeds the ORIGINAL
        exception is re-raised unchanged. ``_snapshot`` is kept, because it holds the
        only copies of the deleted objects: the command stays on the undo stack and
        a retry restores them. The restored objects go to the end of the store, in
        their earlier relative order.
        """
        restored: list[GeoObject] = []
        try:
            for obj in self._snapshot.values():
                self._objects[obj.id] = obj
                restored.append(obj)  # record before the graph call can raise
                self._graph.add(obj)
        except Exception as original_exc:  # pylint: disable=broad-exception-caught
            _logger.exception(
                "CascadeDeleteCommand.undo: failed mid-restore for root %r after "
                "restoring %d object(s); rolling back the partial restore",
                self._root_id,
                len(restored),
            )
            # Attempt every cleanup step, but record (do not swallow) any step
            # that itself raises so a partially-failed rollback is surfaced
            # rather than silently leaving store/graph disagreeing.
            rollback_failures: list[tuple[str, BaseException]] = []
            for obj in restored:
                try:
                    self._objects.pop(obj.id, None)
                    self._graph.unregister(obj.id)
                except Exception as rollback_exc:  # pylint: disable=broad-exception-caught
                    _logger.exception(
                        "CascadeDeleteCommand.undo: rollback failed to remove "
                        "partial restore of %r; continuing",
                        obj.id,
                    )
                    rollback_failures.append((obj.id, rollback_exc))
            if rollback_failures:
                failed_ids = [oid for oid, _ in rollback_failures]
                raise RuntimeError(
                    f"CascadeDeleteCommand.undo: rollback of a failed restore for "
                    f"root {self._root_id!r} could not be completed; "
                    f"the original mid-restore op raised {original_exc!r} and "
                    f"rollback of object(s) {failed_ids!r} also failed "
                    f"({rollback_failures[0][1]!r}); store and graph may disagree"
                ) from original_exc
            raise
        self.is_applied = False
        for oid in self._snapshot:
            self._bus.fire(OBJECT_CREATED, obj_id=oid)


class ModifyObjectCommand:
    """Edit envelope/property fields of one object (no reference change).

    Covers display-envelope and direction-metadata edits such as ``name``,
    ``color``, ``line_color``, ``fill_color``, ``alpha``, ``visibility``,
    ``direction_mode``, and ``direction_units`` — fields whose change does **not**
    alter which other objects this one references. Because no reference changes,
    the dependency graph is left untouched.

    :meth:`do` swaps in an ``after`` copy with the requested changes applied;
    :meth:`undo` swaps the original ``before`` copy back. Both fire
    :data:`OBJECT_MODIFIED`. The changed copy is built by the model's own
    constructor, so every model check runs on the new values and the original
    instance is never mutated in place.

    Rejected changes
    ----------------
    The constructor rejects (with :class:`ValueError`, before any mutation) any
    change to: an unknown field; the immutable identity fields ``id``/``type``;
    a Point coordinate, which must go through :class:`MovePointCommand`; a Polygon's
    ``is_convex``, which is derived from its vertices; or any reference field in
    :data:`REFERENCE_FIELDS` — those alter the dependency graph, which this command
    does not touch, so they must go through the create/delete or
    :class:`ModifyPolygonVerticesCommand` paths.

    The constructor also makes the checks that the models leave out: names must be
    strings, colors ``#RRGGBB`` strings, ``visibility`` a ``bool``, and numeric fields
    real numbers, which are stored as ``float``. Any other value that the model
    rejects raises the model's own exception.

    Direction convention caveat
    ---------------------------
    ``direction`` is stored in radians but its meaning depends on
    ``direction_mode``: azimuth-radians (CW from North) under
    :attr:`DirectionMode.AZIMUTH` versus math-angle-radians (CCW from East) under
    :attr:`DirectionMode.ANGLE`. Toggling ``direction_mode`` **alone** leaves the
    stored ``direction`` numerically unchanged but silently *reinterpreted* under
    the new convention — a different physical bearing. Callers (future dialogs)
    MUST send ``direction_mode`` and a freshly converted ``direction`` together
    as a consistent pair; this command does not convert ``direction`` when only
    the mode changes.

    Fields
    ------
    description : str
        ``"Modify <type> '<name>'"`` derived from the pre-edit object.
    is_applied : bool
        See :class:`Command`.
    _objects : dict[str, GeoObject]
        The object store this command mutates.
    _obj_id : str
        ID of the object being edited.
    _bus : EventBus
        Event bus for modify notifications.
    _before : GeoObject
        Deep copy of the object as it was before the edit.
    _after : GeoObject
        Copy of the object with ``changes`` applied.
    """

    def __init__(
        self,
        objects: dict[str, GeoObject],
        graph: DependencyGraph,
        bus: EventBus,
        obj_id: str,
        changes: dict[str, Any],
    ) -> None:
        # ``graph`` is accepted but unused: an envelope/property edit changes no
        # references, so the dependency graph never needs updating. Keeping it in
        # the signature lets a caller construct every command the same way.
        del graph
        self._objects = objects
        self._obj_id = obj_id
        self._bus = bus
        before = copy.deepcopy(_require(objects, obj_id, "ModifyObjectCommand"))
        # Validate every key against the model's declared fields, so a typo
        # (e.g. ``"colour"``) raises an error that names the object. The models are
        # dataclasses, so ``dataclasses.fields`` is the authoritative field set.
        valid_fields = {f.name for f in dataclasses.fields(before)}
        for key in changes:
            if key not in valid_fields:
                raise ValueError(
                    f"ModifyObjectCommand: unknown field {key!r} for type "
                    f"{before.type!r} (object {obj_id!r})"
                )
        # ``id`` and ``type`` are identity, not editable state: ``type`` is
        # fixed by the model class and changing ``id`` would orphan every
        # ID-string referrer. Reject both up front with a clear message.
        for identity_field in ("id", "type"):
            if identity_field in changes:
                raise ValueError(
                    f"ModifyObjectCommand: cannot change identity field "
                    f"{identity_field!r} (object {obj_id!r}); id/type are immutable"
                )
        # Reject reference/identity field changes: mutating one alters which
        # objects this one depends on, but ModifyObjectCommand intentionally
        # leaves the dependency graph untouched (it handles only envelope and
        # property fields). Editing a reference here would leave the graph stale
        # — a later cascade delete or recompute would miss the new/old referent
        # — a silent corruption. Reference edits must go through the
        # create/delete commands or :class:`ModifyPolygonVerticesCommand`, which
        # re-register the graph edges.
        offending_refs = sorted(changes.keys() & REFERENCE_FIELDS)
        if offending_refs:
            raise ValueError(
                f"ModifyObjectCommand: cannot change reference field(s) "
                f"{offending_refs} (object {obj_id!r}); this command handles "
                f"envelope/property fields only and does not update the "
                f"dependency graph. Route reference changes through the "
                f"create/delete or vertex commands, which re-register graph edges. "
                f"parent_ids is only ever cleared, by an edit with detach=True."
            )
        offending_coords = sorted(changes.keys() & _COORDINATE_FIELDS)
        if offending_coords:
            raise ValueError(
                f"ModifyObjectCommand: cannot change coordinate field(s) "
                f"{offending_coords} (object {obj_id!r}); use MovePointCommand, "
                f"which also recomputes the dependents."
            )
        if "is_convex" in changes:
            raise ValueError(
                f"ModifyObjectCommand: cannot change is_convex (object {obj_id!r}); it is "
                f"derived from the vertices. Use ModifyPolygonVerticesCommand."
            )
        _require_field_types(changes, obj_id)
        # The file holds float64 values, so the model must check the same values.
        changes = {
            key: _to_float(value) if key in _NUMBER_FIELDS else value
            for key, value in changes.items()
        }
        self._before = before
        self._after = dataclasses.replace(before, **changes)
        self.description = f"Modify {before.type} '{before.name}'"
        self.is_applied = False

    def do(self) -> None:
        """Install the edited copy and fire :data:`OBJECT_MODIFIED`."""
        self._objects[self._obj_id] = self._after
        self.is_applied = True
        self._bus.fire(OBJECT_MODIFIED, obj_id=self._obj_id)

    def undo(self) -> None:
        """Restore the pre-edit copy and fire :data:`OBJECT_MODIFIED`."""
        self._objects[self._obj_id] = self._before
        self.is_applied = False
        self._bus.fire(OBJECT_MODIFIED, obj_id=self._obj_id)


class MovePointCommand:
    """Move a Point's coordinates and recompute every dependent's derived values.

    Moving a Point changes the geometry of everything that references it: a
    Line's stored ``direction``/``elevation``, a Vector's recomputed
    ``length``/``direction``/``elevation`` (endpoint mode only), a Tangent's
    ``direction``, a Polygon's cached ``is_convex``, and the position of an
    intersection Point (``CLAUDE.md`` §5). This command snapshots the point plus
    every dependent both *before* the move and, using a recompute pass, *after*
    it; :meth:`do` installs the after-state and :meth:`undo` restores the
    before-state, firing :data:`OBJECT_MODIFIED` for the point and each affected
    dependent in turn. Both snapshots are computed once at construction, so
    do/undo/redo do no recomputation.

    Detaching intersection points
    -----------------------------
    A move can take an intersection Point away from its parents in two ways: the
    parents no longer cross there, or the Point itself is moved in easting or
    northing. By default the constructor then raises
    :class:`IntersectionLostError` and nothing changes. With ``detach=True`` those
    Points become ordinary ones: ``parent_ids`` is cleared, and a Point whose
    crossing vanished stays where it was. The graph follows, and :meth:`undo`
    restores it. Changing just the altitude of an
    intersection Point detaches nothing.

    Eager-snapshot contract
    -----------------------
    The ``_before`` and ``_after`` snapshots are captured **eagerly at
    construction** — ``_before`` from the store as it stands when the command is
    built, ``_after`` from a recompute against that same store. The command must
    therefore be pushed (and applied) immediately after construction: any
    mutation of the store between construction and :meth:`CommandHistory.push`
    is invisible to these frozen snapshots, so a later redo would reinstate stale
    state that overwrites the intervening change. Do not build a
    ``MovePointCommand``, mutate the store, then push it.

    Fields
    ------
    description : str
        ``"Move <name>"`` for the moved point.
    is_applied : bool
        See :class:`Command`.
    _objects : dict[str, GeoObject]
        The object store this command mutates.
    _graph : DependencyGraph
        The dependency graph, updated for the detached Points on do/undo.
    _bus : EventBus
        Event bus for modify notifications.
    _before : dict[str, GeoObject]
        Pre-move deep copies of the point and every dependent, keyed by ID, in
        the order of ``_after``.
    _after : dict[str, GeoObject]
        Post-move copies (point with new coords; dependents recomputed), keyed by
        ID: the point first, then its dependents in dependency order. The order
        drives the per-object :data:`OBJECT_MODIFIED` fan-out.
    """

    def __init__(
        self,
        objects: dict[str, GeoObject],
        graph: DependencyGraph,
        bus: EventBus,
        point_id: str,
        *,
        easting: float,
        northing: float,
        altitude: float | None = None,
        detach: bool = False,
    ) -> None:
        self._objects = objects
        self._graph = graph
        self._bus = bus
        point = _require(objects, point_id, "MovePointCommand")
        # Assert the target is actually a Point before snapshotting. The models
        # are unslotted dataclasses, so a wrong-type target would let the
        # ``setattr``-style coordinate writes below silently graft ``easting``/
        # ``northing``/``altitude`` onto an object that has no such fields,
        # corrupting it instead of failing fast. Reject up front with the id and
        # expected type named.
        if not isinstance(point, Point):
            raise TypeError(
                f"MovePointCommand: object {point_id!r} is a {type(point).__name__}, "
                f"not a Point; only Points can be moved"
            )
        # Reject a non-finite requested coordinate before snapshotting (see
        # ``_require_finite_move``): the deep-copy + attribute-write install path
        # in ``do`` bypasses ``Point.__post_init__``'s finiteness check.
        _require_finite_move(point_id, easting, northing, altitude)
        # The dependents are recomputed from these values, and arithmetic on NumPy
        # scalars such as ``uint32`` or ``float32`` wraps around or loses precision.
        easting, northing = float(easting), float(northing)
        self.description = f"Move {point.name}"

        moved_point = copy.deepcopy(point)
        moved_point.easting = easting
        moved_point.northing = northing
        if altitude is not None:
            moved_point.altitude = float(altitude)
        action = f"move point {point_id!r}"
        result = recompute_dependents(moved_point, objects, graph, action)
        detached = set(result.lost)
        if point.parent_ids is not None and (easting, northing) != (point.easting, point.northing):
            detached.add(point_id)
            moved_point.parent_ids = None
        _require_detach(detached, graph, action, detach=detach)

        # Point first so the UI updates the marker before its dependents.
        self._after: dict[str, GeoObject] = {point_id: moved_point, **result.updated}
        self._before = {oid: copy.deepcopy(objects[oid]) for oid in self._after}
        self.is_applied = False

    def do(self) -> None:
        """Install the moved point and recomputed dependents; fire per object."""
        _install(self._objects, self._graph, self._after)
        self.is_applied = True
        _fire_modified(self._bus, self._after)

    def undo(self) -> None:
        """Restore the pre-move point and dependents; fire per object."""
        _install(self._objects, self._graph, self._before)
        self.is_applied = False
        _fire_modified(self._bus, self._before)


class ModifyPolygonVerticesCommand:
    """Replace a Polygon's vertex list and recompute everything that depends on it.

    Changing ``point_ids`` alters which Points the polygon references, so unlike
    :class:`ModifyObjectCommand` this command **does** update the dependency
    graph: :meth:`DependencyGraph.add` re-registers the new edge set (and
    restores the old set on undo).

    The construction sequence mirrors the polygon *creation* path (``CLAUDE.md``
    §3, spec/MVP.md: "Modifying a polygon's point list reorders CCW, validates
    that the polygon is non-degenerate and simple, and updates the convexity
    flag"). In :meth:`__init__`, before any store mutation, the candidate ring is:

    1. built with the new ``point_ids``;
    2. checked that every new vertex id resolves to a live ``Point`` (a missing
       id or a non-Point id is rejected up front rather than leaking a
       ``KeyError``/``AttributeError`` out of the geometry validators), and that
       none depends on the polygon itself, which would create a cycle;
    3. rejected if degenerate (area or thickness below tolerance);
    4. reordered to CCW — if the signed area is negative (CW) the vertex tuple
       is reversed, since a positive signed area is CCW;
    5. validated for simplicity (no self-intersection) on the final, reordered
       ring; and
    6. only then has its cached ``is_convex`` recomputed (meaningful only on a
       simple, CCW ring).

    The new boundary also moves the intersection Points of this polygon and
    everything built on them, so the dependents are recomputed as for
    :class:`MovePointCommand`. The same rules hold: an edit that breaks a
    dependent is rejected; one that loses an intersection raises
    :class:`IntersectionLostError` unless ``detach=True``; and the snapshots are
    taken at construction, so the command must be pushed immediately.

    Because every rejection happens in :meth:`__init__` before the store is
    touched, a rejected edit never enters the undo history — the same safety
    property the other commands rely on. The ``is_convex`` flag stays coherent
    with ``point_ids`` (the two are co-owned by this command per the ``Polygon``
    model contract).

    Fields
    ------
    description : str
        ``"Edit vertices of '<name>'"``.
    is_applied : bool
        See :class:`Command`.
    _objects : dict[str, GeoObject]
        The object store this command mutates.
    _graph : DependencyGraph
        The dependency graph re-registered on do/undo.
    _bus : EventBus
        Event bus for modify notifications.
    _before : dict[str, GeoObject]
        Pre-edit deep copies of the polygon and every dependent, keyed by ID, in
        the order of ``_after``.
    _after : dict[str, GeoObject]
        Post-edit copies, keyed by ID: the polygon first (new ``point_ids``
        reordered CCW, validated simple, ``is_convex`` recomputed), then its
        dependents in dependency order.
    """

    def __init__(
        self,
        objects: dict[str, GeoObject],
        graph: DependencyGraph,
        bus: EventBus,
        polygon_id: str,
        new_point_ids: Sequence[str],
        *,
        detach: bool = False,
    ) -> None:
        self._objects = objects
        self._graph = graph
        self._bus = bus
        polygon = _require(objects, polygon_id, "ModifyPolygonVerticesCommand")
        # Assert the target is actually a Polygon before re-vertexing. As with
        # MovePointCommand, the models are unslotted dataclasses, so a wrong-type
        # target would let the ``point_ids``/``is_convex`` writes below graft
        # stray attributes onto an object that is not a polygon. Reject up front
        # with the id and expected type named.
        if not isinstance(polygon, Polygon):
            raise TypeError(
                f"ModifyPolygonVerticesCommand: object {polygon_id!r} is a "
                f"{type(polygon).__name__}, not a Polygon; only Polygons can be "
                f"re-vertexed"
            )
        after = copy.deepcopy(polygon)
        after.point_ids = tuple(new_point_ids)
        # Guard the new vertex references before the downstream validators index
        # ``objects[pid]`` and read ``.easting`` directly: a nonexistent id would
        # otherwise leak a bare ``KeyError`` and a non-Point id an ``AttributeError``
        # out of ``_signed_area``/``_is_convex``. (The polygon target itself is
        # type-guarded above; this guards the vertices it points at.)
        dependents = graph.dependents_of(polygon_id)
        vertices: dict[str, Point] = {}
        for pid in after.point_ids:
            validation.validate_reference_exists(pid, objects)
            vertex = objects[pid]
            if not isinstance(vertex, Point):
                raise TypeError(
                    f"ModifyPolygonVerticesCommand: vertex {pid!r} is a "
                    f"{type(vertex).__name__}, not a Point (polygon {polygon_id!r})"
                )
            if pid in dependents:
                raise ValueError(
                    f"ModifyPolygonVerticesCommand: vertex {pid!r} depends on polygon "
                    f"{polygon_id!r}; using it would create a cycle"
                )
            vertices[pid] = vertex
        # Mirror the polygon creation path: reject degeneracy, reorder CCW,
        # validate simplicity, then cache convexity — all before any mutation,
        # so a rejected edit never enters history. (CLAUDE.md §3, spec/MVP.md.)
        validation.validate_polygon_non_degenerate(after, vertices)
        if float(_signed_area(after, vertices)) < 0.0:
            # Negative signed area == clockwise; reverse to store CCW.
            after.point_ids = tuple(reversed(after.point_ids))
        validation.validate_polygon_simple(after, vertices)
        after.is_convex = bool(_is_convex(after, vertices))
        action = f"edit vertices of polygon {polygon_id!r}"
        result = recompute_dependents(after, objects, graph, action)
        _require_detach(result.lost, graph, action, detach=detach)
        self._after: dict[str, GeoObject] = {polygon_id: after, **result.updated}
        self._before = {oid: copy.deepcopy(objects[oid]) for oid in self._after}
        self.is_applied = False
        self.description = f"Edit vertices of '{polygon.name}'"

    def do(self) -> None:
        """Install the polygon and its dependents, re-register edges, fire per object."""
        _install(self._objects, self._graph, self._after)
        self.is_applied = True
        _fire_modified(self._bus, self._after)

    def undo(self) -> None:
        """Restore the polygon and its dependents, re-register edges, fire per object."""
        _install(self._objects, self._graph, self._before)
        self.is_applied = False
        _fire_modified(self._bus, self._before)


class BulkImportCommand:
    """Apply many object creations as a single undoable unit.

    Wraps one :class:`CreateObjectCommand` per imported object so a whole file
    import is one entry in the undo history rather than dozens. :meth:`do`
    applies the wrapped creations in order; :meth:`undo` reverses them in the
    opposite order, so an object is never removed before something created after
    it (which, with ID-string references, would not matter for correctness but
    keeps the event order intuitive).

    The wrapped commands get a private bus that nobody listens to. This command
    fires the events itself, once every object has been changed, so a handler sees
    the whole batch and one that raises leaves the batch applied and undoable.

    Both :meth:`do` and :meth:`undo` are atomic: if a wrapped create (or its
    reversal) raises mid-batch, the creations already applied in that call are
    rolled back before the exception propagates, so a partially-applied batch
    never persists in the store or graph.

    Fields
    ------
    description : str
        Caller-supplied label, or ``"Import <n> object(s)"`` by default.
    is_applied : bool
        See :class:`Command`.
    _objects : dict[str, GeoObject]
        The object store this command mutates.
    _bus : EventBus
        Event bus for create/delete notifications.
    _ids : list[str]
        IDs of the imported objects, in import order.
    _commands : list[CreateObjectCommand]
        The per-object create commands, in import order.
    """

    def __init__(
        self,
        objects: dict[str, GeoObject],
        graph: DependencyGraph,
        bus: EventBus,
        objs: Sequence[GeoObject],
        description: str | None = None,
    ) -> None:
        self._objects = objects
        self._bus = bus
        self._ids = [obj.id for obj in objs]
        silent_bus = EventBus()
        self._commands = [CreateObjectCommand(objects, graph, silent_bus, obj) for obj in objs]
        self.is_applied = False
        self.description = description or f"Import {len(objs)} object(s)"

    def do(self) -> None:
        """Apply each wrapped creation in import order, atomically.

        If a wrapped :meth:`CreateObjectCommand.do` raises mid-batch, every
        creation already applied in this call is undone (newest first) before the
        exception propagates, so a partial import never persists.
        """
        applied: list[CreateObjectCommand] = []
        try:
            for cmd in self._commands:
                cmd.do()
                applied.append(cmd)
        except Exception as original_exc:  # pylint: disable=broad-exception-caught
            _logger.exception(
                "BulkImportCommand.do: failed after applying %d of %d creation(s); rolling back",
                len(applied),
                len(self._commands),
            )
            # Fault-tolerant rollback: every wrapped ``undo`` is still attempted
            # even when one fails. Mirroring :class:`CascadeDeleteCommand`, a
            # rollback ``undo`` that itself raises is NOT silently swallowed: its
            # exception is collected and, after the remaining reversals run,
            # surfaced as a distinct :class:`RuntimeError` chained to the
            # ORIGINAL mid-batch exception, so a partially-failed rollback cannot
            # leave a half-imported batch in the store unnoticed. When every
            # rollback step succeeds the original exception is re-raised
            # unchanged.
            rollback_failures: list[tuple[str, BaseException]] = []
            for cmd in reversed(applied):
                try:
                    cmd.undo()
                except Exception as rollback_exc:  # pylint: disable=broad-exception-caught
                    _logger.exception(
                        "BulkImportCommand.do: rollback undo of %r failed; continuing",
                        cmd.description,
                    )
                    rollback_failures.append((cmd.description, rollback_exc))
            if rollback_failures:
                failed = [desc for desc, _ in rollback_failures]
                raise RuntimeError(
                    f"BulkImportCommand.do: rollback of a failed import could not "
                    f"be completed; the original mid-batch op raised "
                    f"{original_exc!r} and rollback of {failed!r} also failed "
                    f"({rollback_failures[0][1]!r}); the store may hold a partial "
                    f"import"
                ) from original_exc
            raise
        self.is_applied = True
        for oid in self._ids:
            self._bus.fire(OBJECT_CREATED, obj_id=oid)

    def undo(self) -> None:
        """Reverse each wrapped creation in the opposite order, atomically.

        If a wrapped :meth:`CreateObjectCommand.undo` raises mid-batch, every
        reversal already applied in this call is re-applied before the exception
        propagates, so the store is not left in a partially-undone state.
        """
        # An object already removed out-of-band gets no event, as in
        # :meth:`CreateObjectCommand.undo`.
        present = [oid for oid in reversed(self._ids) if oid in self._objects]
        reversed_so_far: list[CreateObjectCommand] = []
        try:
            for cmd in reversed(self._commands):
                cmd.undo()
                reversed_so_far.append(cmd)
        except Exception as original_exc:  # pylint: disable=broad-exception-caught
            _logger.exception(
                "BulkImportCommand.undo: failed after reversing %d of %d creation(s); restoring",
                len(reversed_so_far),
                len(self._commands),
            )
            # Fault-tolerant restoration: every wrapped ``do`` is still attempted
            # even when one fails. Mirroring :class:`CascadeDeleteCommand`, a
            # restoration ``do`` that itself raises is NOT silently swallowed:
            # its exception is collected and, after the remaining restorations
            # run, surfaced as a distinct :class:`RuntimeError` chained to the
            # ORIGINAL mid-batch exception, so a partially-failed restoration
            # cannot leave a partially-undone batch unnoticed. When every
            # restoration step succeeds the original exception is re-raised
            # unchanged.
            rollback_failures: list[tuple[str, BaseException]] = []
            for cmd in reversed(reversed_so_far):
                try:
                    cmd.do()
                except Exception as rollback_exc:  # pylint: disable=broad-exception-caught
                    _logger.exception(
                        "BulkImportCommand.undo: restoration do of %r failed; continuing",
                        cmd.description,
                    )
                    rollback_failures.append((cmd.description, rollback_exc))
            if rollback_failures:
                failed = [desc for desc, _ in rollback_failures]
                raise RuntimeError(
                    f"BulkImportCommand.undo: restoration of a failed reversal "
                    f"could not be completed; the original mid-batch op raised "
                    f"{original_exc!r} and restoration of {failed!r} also failed "
                    f"({rollback_failures[0][1]!r}); the store may hold a "
                    f"partially-undone batch"
                ) from original_exc
            raise
        self.is_applied = False
        for oid in present:
            self._bus.fire(OBJECT_DELETED, obj_ids=[oid])
