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

"""Reverse-reference dependency graph for cascade delete and dependent recompute.

References between objects are ID strings (an ordinary ``Point`` depends on
nothing; an intersection ``Point`` depends on its two parents; a ``Line``
depends on its two endpoint points; a ``Tangent`` depends on its shape and its
point; and so on — see :meth:`DependencyGraph.deps_for_type`). When a point
moves or a polygon gets new vertices, every object that transitively references
it must be recomputed; when an object is deleted, they must be removed.
Scanning the whole object store for each such operation is O(|all objects|); this
graph reduces it to O(|affected|) by maintaining the reverse edges explicitly and
walking them with a breadth-first traversal.

The preferred entry point for command code is :meth:`DependencyGraph.add`, which
derives the correct dependency set from the object's type automatically. Call
:meth:`DependencyGraph.register` directly only when you have already called
:meth:`DependencyGraph.deps_for_type` yourself and are passing its result in.

The graph stores only IDs — it never holds model instances — so it cannot leak
references and stays valid across save/load as long as the create/delete
commands keep it in sync via :meth:`DependencyGraph.add` and
:meth:`DependencyGraph.cascade_unregister` (or :meth:`DependencyGraph.unregister`
for a single already-isolated object). It imports only the model dataclasses
(:mod:`geometry.models`); no ``tkinter`` or ``matplotlib``.
"""

import logging
from collections import deque
from collections.abc import Iterable
from collections.abc import Set as AbstractSet

from geometry.models import (
    Ball,
    Circle,
    Cylinder,
    GeoObject,
    Line,
    Point,
    Polygon,
    Ray,
    Solid,
    Tangent,
    Vector,
)

__all__ = ["DependencyGraph", "deps_for_type"]

_logger = logging.getLogger(__name__)

_EMPTY: AbstractSet[str] = frozenset()

# Both maps are structurally ``dict[str, set[str]]`` but differ in their
# emptiness policy, so the two aliases document the asymmetry at the field
# declaration sites (see the field docstrings on ``DependencyGraph``):
#   * ``_ForwardDeps`` retains an empty value set as a presence marker — a key
#     exists iff the object is registered, even with zero dependencies.
#   * ``_ReverseDeps`` never retains an empty value set — a key is dropped the
#     moment its last reverse edge is pruned.
_ForwardDeps = dict[str, set[str]]
_ReverseDeps = dict[str, set[str]]


class DependencyGraph:
    """Reverse-reference graph for O(|affected|) cascade operations.

    Forward edges record what each object depends on; reverse edges record what
    depends on each object. ``dependents_of`` walks the reverse edges to collect
    the full transitive closure of objects affected by a delete or a geometry edit,
    without scanning the entire object store.

    Not thread-safe; callers must serialise mutations. This is intentional for
    a single-threaded desktop application.

    Fields
    ------
    _deps : dict[str, set[str]]
        Forward edges: ``obj_id`` -> set of IDs it depends on. A registered
        object always keeps an entry here, even when its set is empty (an
        ordinary Point, or an object whose every dependency has since been unregistered): the
        empty set is a deliberate presence marker, not noise.
    _rdeps : dict[str, set[str]]
        Reverse edges: ``dep_id`` -> set of IDs that depend on it. Empty sets
        are never retained here — a key is dropped the moment its last reverse
        edge is pruned — so the two maps are intentionally asymmetric. Only
        ``_rdeps`` is walked by :meth:`dependents_of`, so its emptiness is what
        matters for query results.
    """

    def __init__(self) -> None:
        # key present iff registered; empty set = no deps (presence marker)
        self._deps: _ForwardDeps = {}
        # key present iff >=1 dependent; empty sets are never retained here
        self._rdeps: _ReverseDeps = {}

    @staticmethod
    def _validate_obj_id(obj_id: str, method: str) -> None:
        """Reject a non-``str`` or empty ``obj_id`` before any other work.

        Shared by every public method that takes an ``obj_id`` so the type
        guard (``TypeError``, covering ``None``) always fires before the
        empty-string guard (``ValueError``), with a message naming the
        calling method.

        Parameters
        ----------
        obj_id : str
            The candidate identifier to validate.
        method : str
            Public method name to embed in the error message.

        Raises
        ------
        TypeError
            If ``obj_id`` is not a ``str`` (including ``None``).
        ValueError
            If ``obj_id`` is an empty string.
        """
        if not isinstance(obj_id, str):
            raise TypeError(
                f"DependencyGraph.{method}: obj_id must be a str, got {type(obj_id).__name__}"
            )
        if not obj_id:
            raise ValueError(f"DependencyGraph.{method}: obj_id must be a non-empty string")

    def add(self, obj: GeoObject) -> None:
        """Register ``obj`` using the dependency set derived from its own type.

        Convenience wrapper that couples :meth:`register` to
        :meth:`deps_for_type`, so a caller cannot accidentally register an
        incomplete edge set (which would cause a cascade delete triggered from
        a missing dependency to silently skip this object). Command code should
        prefer this over calling :meth:`register` directly; :meth:`register`
        stays available for tests and for callers that already hold a result
        from :meth:`deps_for_type`.

        The inverse operation is :meth:`unregister` called with ``obj.id``;
        there is intentionally no ``remove(obj)`` method, since unregister only
        needs the id.

        Parameters
        ----------
        obj : GeoObject
            The object to register. ``obj.type`` and all type-specific reference
            fields must be set correctly; see :meth:`deps_for_type` for the
            per-type edge table.

        Raises
        ------
        TypeError
            If ``obj.id`` is not a ``str`` (including ``None``), or if
            ``deps_for_type``/``register`` raises any other ``TypeError``
            while deriving or recording dependencies.
        ValueError
            If ``obj.type`` is not one of the ten known object types, or if
            ``obj.id`` is an empty string, any derived dependency id is an
            empty string, or ``deps_for_type`` raises for any other reason
            (propagated with context identifying the object id and type).
        AttributeError
            If ``obj.type`` is a known type but a required type-specific
            attribute is missing on the instance (model dataclass inconsistent
            with its type discriminant), or if ``obj`` is not a ``GeoObject`` at
            all and lacks ``type``/``id`` — the latter is logged and re-raised
            unchanged, naming ``add`` as the source.
        RuntimeError
            If :meth:`register` detects out-of-band corruption (a
            present-but-``None`` ``_deps`` entry for ``obj.id``). Logged with the
            object id and type for debugging context, then re-raised unchanged
            (it signals graph corruption, not a caller input error).
        """
        # Read type/id into locals before the deps-derivation try block: if obj
        # lacks these base attributes, evaluating them inside that block's except
        # format strings would raise a second AttributeError inside the handler
        # (double traceback). Guard the reads themselves so a caller passing a
        # non-GeoObject surfaces a logged AttributeError that names add() as the
        # source, rather than a bare one with no context.
        try:
            obj_type = obj.type
            obj_id = obj.id
        except AttributeError as exc:
            _logger.error(
                "DependencyGraph.add: obj missing 'type' or 'id'; expected GeoObject, got %s: %s",
                type(obj).__name__,
                exc,
            )
            raise
        # Validate the id here, before delegating: register() runs the same
        # guard, but its error message would blame register for what is an
        # add() caller's mistake.
        self._validate_obj_id(obj_id, "add")
        _logger.debug("add: registering %r (type=%r)", obj_id, obj_type)
        # Two separate try blocks: deps_for_type can raise AttributeError (a
        # known type whose type-specific attribute is missing), ValueError, or
        # TypeError, whereas register never raises AttributeError. Keeping the
        # AttributeError handler scoped to deps_for_type alone makes it
        # structurally impossible to mislabel a register failure as an
        # attribute-derivation failure.
        try:
            dep_ids = deps_for_type(obj)
        except AttributeError as exc:
            _logger.error(
                "DependencyGraph.add: AttributeError for type %r on object %r: %s",
                obj_type,
                obj_id,
                exc,
            )
            raise AttributeError(
                f"DependencyGraph.add: expected attributes for type {obj_type!r} "
                f"missing on object {obj_id!r}: {exc}"
            ) from exc
        except ValueError as exc:
            _logger.error(
                "DependencyGraph.add: ValueError for type %r on object %r: %s",
                obj_type,
                obj_id,
                exc,
            )
            raise ValueError(
                f"DependencyGraph.add: cannot register type {obj_type!r} "
                f"on object {obj_id!r}: {exc}"
            ) from exc
        except TypeError as exc:
            _logger.error(
                "DependencyGraph.add: TypeError for type %r on object %r: %s",
                obj_type,
                obj_id,
                exc,
            )
            raise TypeError(
                f"DependencyGraph.add: cannot register type {obj_type!r} "
                f"on object {obj_id!r}: {exc}"
            ) from exc

        try:
            self.register(obj_id, dep_ids)
        except ValueError as exc:
            _logger.error(
                "DependencyGraph.add: ValueError for type %r on object %r: %s",
                obj_type,
                obj_id,
                exc,
            )
            raise ValueError(
                f"DependencyGraph.add: cannot register type {obj_type!r} "
                f"on object {obj_id!r}: {exc}"
            ) from exc
        except TypeError as exc:
            _logger.error(
                "DependencyGraph.add: TypeError for type %r on object %r: %s",
                obj_type,
                obj_id,
                exc,
            )
            raise TypeError(
                f"DependencyGraph.add: cannot register type {obj_type!r} "
                f"on object {obj_id!r}: {exc}"
            ) from exc
        except RuntimeError as exc:
            # register() raises RuntimeError only on out-of-band corruption (a
            # present-but-None _deps[obj_id]); preserve it unchanged — it is not
            # a caller input error like the branches above — but log the object
            # id/type first so the failure carries the same debugging context.
            _logger.error(
                "DependencyGraph.add: RuntimeError for type %r on object %r: %s",
                obj_type,
                obj_id,
                exc,
            )
            raise

    def register(self, obj_id: str, dep_ids: Iterable[str]) -> None:
        """Record that ``obj_id`` depends on every id in ``dep_ids``.

        Safe to call repeatedly: any previously registered edges for ``obj_id``
        are removed first, so re-registration replaces rather than accumulates.
        An empty ``dep_ids`` (e.g. an ordinary Point) records the object with no edges.
        A self-edge (``obj_id`` present in ``dep_ids``) is rejected — the
        domain has no self-referential objects, so it is always a programming
        error.

        Prefer :meth:`add` over calling this directly unless you called
        :meth:`deps_for_type` yourself and are passing its result directly —
        ``add`` derives the correct edge set from the object's type so a
        partial manual set cannot be accidentally passed.

        Parameters
        ----------
        obj_id : str
            Non-empty string identifier of the object being registered.
        dep_ids : Iterable[str]
            IDs of objects that ``obj_id`` directly depends on. May be empty.
            A bare ``str`` is rejected (``TypeError``) — it would otherwise
            iterate into single-character ids.

        Raises
        ------
        TypeError
            If ``obj_id`` is not a ``str`` (including ``None``), if ``dep_ids``
            is a bare ``str`` rather than an iterable of ``str``, if ``dep_ids``
            is not iterable at all (e.g. ``42`` or ``None`` — surfaced with an
            accurate "must be an iterable" message, not the "unhashable element"
            wording), if ``dep_ids`` contains an unhashable element (e.g. a
            ``list``), or if any element of ``dep_ids`` is not a ``str``.
        ValueError
            If ``obj_id`` is an empty string, if any element of ``dep_ids``
            is an empty string, or if ``obj_id`` appears in ``dep_ids`` (a
            self-edge).
        RuntimeError
            If ``obj_id`` already has a present-but-``None`` ``_deps`` entry
            (out-of-band corruption: the key exists, so the ``_EMPTY`` default
            never applies, and the stale-edge cleanup loop would otherwise
            iterate ``None`` and escape as a bare ``TypeError``). Logged and
            raised with the same "bidirectional invariant violated" wording
            :meth:`unregister` uses, before any edge is touched.
        """
        # Materialise and FULLY validate the new dependency set BEFORE any
        # mutation, so a bad input (None/empty obj_id or None/empty dep id)
        # cannot leave the graph half-updated on a re-registration.
        self._validate_obj_id(obj_id, "register")
        # A bare str IS Iterable[str], so set(dep_ids) would silently shatter
        # it into single-character "deps" that pass every element guard — the
        # most likely command-layer mistake. Reject it before materialisation.
        if isinstance(dep_ids, str):
            raise TypeError(
                "DependencyGraph.register: dep_ids must be an iterable of str, not a bare str"
            )
        # A non-iterable dep_ids (e.g. 42 or None) would make set(dep_ids) raise
        # a TypeError about non-iterability. Catch it explicitly up front so the
        # native, accurate message survives — rather than being masked by the
        # "unhashable element" wording below, which would actively misdirect
        # debugging. ``Iterable`` here is ``collections.abc.Iterable`` (imported
        # for both the type hint and this runtime check).
        if not isinstance(dep_ids, Iterable):
            raise TypeError(
                f"DependencyGraph.register: dep_ids must be an iterable of str, "
                f"not {type(dep_ids).__name__}"
            )
        # With the iterability guard above, materialising into a set can now fail
        # only on an unhashable element (e.g. a list inside the iterable); the
        # non-iterable case can no longer reach here. Re-raise that TypeError with
        # the same "must contain only str" wording the per-element guard uses, so
        # the caller sees one consistent message regardless of which check trips.
        try:
            dep_set = set(dep_ids)
        except TypeError as exc:
            raise TypeError(
                "DependencyGraph.register: dep_ids must contain only str "
                "(got an unhashable element)"
            ) from exc
        for dep_id in dep_set:
            if not isinstance(dep_id, str):
                raise TypeError(
                    f"DependencyGraph.register: dep_ids must contain only str, "
                    f"got {type(dep_id).__name__}"
                )
        if "" in dep_set:
            raise ValueError("DependencyGraph.register: dep_ids must not contain empty strings")
        # Reject a self-edge: the domain has no self-referential objects, so
        # ``obj_id`` depending on itself is always a programming error. Checked
        # after the set is fully built and element-validated, but BEFORE any
        # mutation, so a rejected call leaves the graph untouched.
        if obj_id in dep_set:
            raise ValueError(
                f"DependencyGraph.register: {obj_id!r} cannot depend on itself (self-edge)"
            )

        # Fetch obj_id's own forward edges once and reject a present-but-None
        # value before iterating: a corrupted ``_deps[obj_id] = None`` would make
        # the stale-edge cleanup loop iterate ``None`` — the key exists, so the
        # ``_EMPTY`` default never applies — and escape as a bare TypeError,
        # mirroring the guarantee :meth:`unregister` already provides.
        own_deps = self._deps.get(obj_id, _EMPTY)
        if own_deps is None:  # pyright: ignore[reportUnnecessaryComparison]
            _logger.error(
                "DependencyGraph.register: %r has a None _deps value; "
                "bidirectional invariant violated.",
                obj_id,
            )
            raise RuntimeError(
                f"DependencyGraph.register: {obj_id!r} has a None _deps value; "
                f"bidirectional invariant violated."
            )

        # Drop stale forward edges before re-adding, so re-registration with a
        # changed dependency set does not leave orphaned reverse edges behind.
        for old_dep in own_deps:
            reverse = self._rdeps.get(old_dep)
            if reverse is not None:
                reverse.discard(obj_id)
                if not reverse:
                    del self._rdeps[old_dep]

        self._deps[obj_id] = dep_set
        for dep_id in dep_set:
            self._rdeps.setdefault(dep_id, set()).add(obj_id)
        _logger.debug("register: %r → %d dep(s)", obj_id, len(dep_set))

    def unregister(self, obj_id: str, *, strict: bool = False) -> None:
        """Remove ``obj_id`` from both maps and prune every edge involving it.

        Both the object's own forward edges and any reverse edges pointing at
        it are removed, so a later :meth:`dependents_of` never surfaces a
        deleted object. No-op if ``obj_id`` was never registered (unless
        ``strict`` is set).

        For cascade deletes, prefer :meth:`cascade_unregister` — it bundles
        the whole protocol (closure query, dependent removal, root removal)
        into one call and reports exactly what it removed. Note that
        :meth:`cascade_unregister` calls this method with ``strict=False``
        internally, so hand-rolling the protocol with ``strict=True`` is not
        equivalent: the strict variant raises ``KeyError`` on a double-delete
        that the convenience wrapper would silently absorb.

        See Also
        --------
        cascade_unregister : Preferred cascade-delete entry point.

        Notes
        -----
        Advanced path — callers hand-rolling a cascade delete must query
        :meth:`dependents_of`, unregister every returned dependent, and then
        unregister the root ``obj_id`` separately so all forward edges stay
        consistent with the remaining graph state.

        Parameters
        ----------
        obj_id : str
            The object to remove from the graph.
        strict : bool, optional
            If ``True`` and ``obj_id`` is not currently registered, raise
            ``KeyError`` instead of silently ignoring the call. Use
            ``strict=True`` to surface double-delete bugs rather than hiding
            them (but see above — :meth:`cascade_unregister` deliberately
            uses ``strict=False``). Default is ``False``.

        Raises
        ------
        TypeError
            If ``obj_id`` is not a ``str`` (including ``None``).
        ValueError
            If ``obj_id`` is an empty string.
        KeyError
            If ``strict`` is ``True`` and ``obj_id`` is not registered.
        RuntimeError
            If an internal bidirectional invariant violation is detected during
            unregistration (indicates out-of-band corruption of the graph). The
            pre-mutation check surfaces every corruption shape — a dependent with
            no ``_deps`` entry, a ``None``-valued ``_deps``/``_rdeps`` entry for
            ``obj_id``, or a forward edge missing its reverse back-edge — as a
            ``RuntimeError`` before any edge is touched, so corruption never
            escapes as a bare ``TypeError``/``AttributeError``. The
            ``forward is None`` backstop in the reverse-cleanup loop is
            defense-in-depth for the same guarantee.
        """
        self._validate_obj_id(obj_id, "unregister")
        if strict and obj_id not in self._deps:
            raise KeyError(
                f"DependencyGraph.unregister: {obj_id!r} is not registered (strict=True)"
            )
        _logger.debug("unregister: %r", obj_id)

        # Pre-check: verify the bidirectional invariant in BOTH directions
        # BEFORE touching _deps or _rdeps, so any corruption is surfaced as a
        # clean error with no partially-updated graph as a side-effect.
        #
        # First fetch obj_id's own forward/reverse entries once and reject a
        # present-but-None value: a corrupted ``_deps[obj_id] = None`` (or the
        # _rdeps mirror) would make the loops below iterate ``None`` — the key
        # exists, so the ``_EMPTY`` default never applies — and escape as a bare
        # TypeError, defeating the documented RuntimeError guarantee.
        own_deps = self._deps.get(obj_id, _EMPTY)
        own_rdeps = self._rdeps.get(obj_id, _EMPTY)
        if own_deps is None or own_rdeps is None:  # pyright: ignore[reportUnnecessaryComparison]
            which = "_deps" if own_deps is None else "_rdeps"  # pyright: ignore[reportUnnecessaryComparison]
            _logger.error(
                "DependencyGraph.unregister: %r has a None %s value; "
                "bidirectional invariant violated.",
                obj_id,
                which,
            )
            raise RuntimeError(
                f"DependencyGraph.unregister: {obj_id!r} has a None {which} value; "
                f"bidirectional invariant violated."
            )
        # Direction 1 (reverse → forward): every dependent listed in
        # _rdeps[obj_id] must have a matching _deps entry.
        for dependent in own_rdeps:
            if dependent not in self._deps:
                _logger.error(
                    "DependencyGraph.unregister: _rdeps[%r] lists dependent %r "
                    "with no _deps entry; bidirectional invariant violated.",
                    obj_id,
                    dependent,
                )
                raise RuntimeError(
                    f"DependencyGraph.unregister: _rdeps[{obj_id!r}] lists dependent "
                    f"{dependent!r} with no _deps entry; bidirectional invariant violated."
                )
        # Direction 2 (forward → reverse): every dep_id that obj_id lists as a
        # dependency must have obj_id in _rdeps[dep_id]. A forward-only orphan
        # edge (present in _deps[obj_id] but missing from _rdeps[dep_id]) goes
        # undetected by the reverse-direction check and would be silently
        # discarded, violating the mirror invariant.
        for dep_id in own_deps:
            if obj_id not in self._rdeps.get(dep_id, _EMPTY):
                _logger.error(
                    "DependencyGraph.unregister: _deps[%r] lists dep %r "
                    "but _rdeps[%r] has no back-edge (actual: %r); "
                    "bidirectional invariant violated.",
                    obj_id,
                    dep_id,
                    dep_id,
                    self._rdeps.get(dep_id),
                )
                raise RuntimeError(
                    f"DependencyGraph.unregister: _deps[{obj_id!r}] lists dep "
                    f"{dep_id!r} but _rdeps[{dep_id!r}] has no back-edge; "
                    f"bidirectional invariant violated."
                )

        # Remove forward edges out of obj_id and their mirrored reverse edges.
        # No-op if obj_id was never registered (pop returns the empty default).
        for dep_id in self._deps.pop(obj_id, _EMPTY):
            reverse = self._rdeps.get(dep_id)
            if reverse is not None:
                reverse.discard(obj_id)
                if not reverse:
                    del self._rdeps[dep_id]

        # Remove reverse edges into obj_id and their mirrored forward edges.
        for dependent in self._rdeps.pop(obj_id, _EMPTY):
            forward = self._deps.get(dependent)
            # The pre-check above guarantees every dependent has a _deps entry,
            # so this backstop cannot fire via the public API. It exists only to
            # route out-of-band corruption (a dependent with no _deps entry)
            # through the documented RuntimeError handler — e.g. so
            # cascade_unregister logs its cascade context — rather than letting a
            # bare AttributeError from ``None.discard`` escape.
            if forward is None:
                _logger.error(
                    "DependencyGraph.unregister: dependent %r of %r has no _deps "
                    "entry during reverse-edge cleanup; bidirectional invariant violated.",
                    dependent,
                    obj_id,
                )
                raise RuntimeError(
                    f"DependencyGraph.unregister: dependent {dependent!r} of {obj_id!r} "
                    f"has no _deps entry during reverse-edge cleanup; "
                    f"bidirectional invariant violated."
                )
            forward.discard(obj_id)

    def cascade_unregister(self, obj_id: str) -> frozenset[str]:
        """Unregister ``obj_id`` and every transitively dependent object.

        Convenience wrapper around the three-step cascade-delete protocol:
        collect the transitive closure, unregister each dependent (in an
        arbitrary order, since all dependents are removed together), and then
        unregister ``obj_id`` itself if — and only if — it was registered.
        The command layer should use this instead of hand-rolling the three
        steps so the order invariant cannot be violated accidentally.

        The return set contains **exactly** the IDs that were actually
        unregistered by this call, so the command layer can mirror the graph
        mutation onto the project store one-to-one:

        * ``obj_id`` registered, with dependents — all dependents plus
          ``obj_id``.
        * ``obj_id`` registered, no dependents — ``frozenset({obj_id})``.
        * ``obj_id`` not registered but referenced by registered dependents
          (present only in ``_rdeps``, never had a ``_deps`` entry — a stable,
          fully supported pattern, not a transitional state) — the dependents
          only; ``obj_id`` is excluded because it was never registered.
        * ``obj_id`` completely unknown — ``frozenset()``; no mutation occurs.

        Parameters
        ----------
        obj_id : str
            The root object to delete.  Must be a non-empty string.  Need not
            be currently registered; see the case table above for what is
            returned and unregistered in each situation.

        Returns
        -------
        frozenset[str]
            Exactly the IDs that were unregistered by this call.  Includes
            ``obj_id`` itself only when ``obj_id`` was registered at the time
            of the call.  Empty when ``obj_id`` is unknown to the graph.

        Raises
        ------
        TypeError
            If ``obj_id`` is not a ``str`` (propagated from
            :meth:`dependents_of`).
        ValueError
            If ``obj_id`` is an empty string (propagated from
            :meth:`dependents_of`).
        RuntimeError
            If an internal bidirectional invariant violation is detected
            (propagated from the pre-mutation check in :meth:`unregister`);
            the graph was already corrupted out-of-band before this call. Every
            corruption shape — a dependent with a missing ``_deps`` entry, a
            ``None``-valued ``_deps``/``_rdeps`` entry, or a missing mirror
            back-edge — is surfaced as ``RuntimeError`` by that pre-mutation
            check before any mutation, so the cascade's ``except RuntimeError``
            handler always fires and corruption never escapes as a bare
            ``TypeError``/``AttributeError``. The failure is logged with cascade
            context before being re-raised. Because each dependent is
            unregistered in turn with no surrounding transaction, if the graph
            is corrupted out-of-band the first ``k`` of ``n`` dependent
            unregistrations may have already mutated the graph before the
            failing pre-check fires on dependent ``k+1`` — there is no rollback,
            so the graph may be left partially mutated. In normal operation
            (all mutation via the public API) this cannot arise.
        """
        _logger.debug("cascade_unregister: root %r", obj_id)
        affected = self.dependents_of(obj_id)
        root_registered = self.is_registered(obj_id)
        removed: set[str] = set()
        try:
            for dep in affected:
                self.unregister(dep)
                removed.add(dep)
            if root_registered:
                self.unregister(obj_id)
                removed.add(obj_id)
        except Exception:  # pylint: disable=broad-exception-caught
            # Broad by design: unregister may raise RuntimeError (out-of-band
            # corruption) but also TypeError/ValueError (a non-str or empty id
            # surfaced mid-cascade). Catch every failure so the partial cascade
            # state is logged before re-raising — the canonical log-then-reraise
            # pattern — then re-raise unchanged so callers still see the original
            # exception type.
            _logger.error(
                "DependencyGraph.cascade_unregister: failed while unregistering cascade "
                "for root %r; affected_count=%d; removed_ids_so_far=%r",
                obj_id,
                len(affected),
                sorted(removed),
            )
            raise
        # Return exactly what was unregistered — the locally accumulated set —
        # rather than reconstructing it from the pre-mutation snapshot. Under the
        # invariant ``removed == affected | {obj_id if root_registered}`` the two
        # agree, but returning ``removed`` makes the "exactly the IDs unregistered
        # by this call" contract provably true rather than merely consistent.
        _logger.debug("cascade_unregister: removed %d object(s) for root %r", len(removed), obj_id)
        return frozenset(removed)

    def _reverse_dependents(self, key: str) -> AbstractSet[str]:
        """Return ``_rdeps[key]`` (or empty), raising on a present-but-``None`` value.

        Centralises the corruption guard that :meth:`dependents_of` needs at
        both its seed fetch and every BFS hop. A corrupted ``_rdeps[key] = None``
        (the key exists, so the ``_EMPTY`` default never applies) would otherwise
        be iterated as ``None`` and escape as a bare ``TypeError`` — defeating
        the module-wide guarantee that corruption surfaces as a logged
        ``RuntimeError``, the same one :meth:`register` and :meth:`unregister`
        provide.

        Parameters
        ----------
        key : str
            The id whose reverse edges to fetch.

        Returns
        -------
        AbstractSet[str]
            The dependents of ``key``; an empty frozenset when ``key`` has no
            reverse edges.

        Raises
        ------
        RuntimeError
            If ``_rdeps[key]`` is present but bound to ``None``.
        """
        edges = self._rdeps.get(key, _EMPTY)
        if edges is None:  # pyright: ignore[reportUnnecessaryComparison]
            _logger.error(
                "DependencyGraph.dependents_of: %r has a None _rdeps value; "
                "bidirectional invariant violated.",
                key,
            )
            raise RuntimeError(
                f"DependencyGraph.dependents_of: {key!r} has a None _rdeps value; "
                f"bidirectional invariant violated."
            )
        return edges

    def dependents_of(self, obj_id: str) -> frozenset[str]:
        """Return the transitive closure of objects that depend on ``obj_id``.

        Breadth-first walk over the reverse edges. The result is empty for an
        unknown id or a leaf that nothing references. To distinguish an unknown
        id from a registered leaf with no dependents, use :meth:`is_registered`.

        Callers performing a cascade delete must also call
        ``unregister(obj_id)`` after unregistering all returned dependents —
        the queried object is excluded from the result set but must be pruned
        separately to fully clean the graph (or use :meth:`cascade_unregister`,
        which does all of this in one call).

        Parameters
        ----------
        obj_id : str
            The object whose transitive dependents to collect. Must be a
            non-empty string.

        Returns
        -------
        frozenset[str]
            All object ids that transitively depend on ``obj_id``. The
            frozenset is a read-only snapshot; it cannot be mutated and does
            not share state with the graph. In the well-formed DAG that the
            real domain always produces, ``obj_id`` itself never appears in
            the result. In a pathological cycle, however, ``obj_id`` **will**
            appear: the BFS seeds the result from the first-wave dependents
            only and never pre-places ``obj_id`` into the visited set, so a
            reverse path leading back to it collects it. The BFS terminates
            regardless because the visited-guard prevents re-enqueueing any
            already-collected node.

        Raises
        ------
        TypeError
            If ``obj_id`` is not a ``str`` (including ``None``).
        ValueError
            If ``obj_id`` is an empty string.
        RuntimeError
            If a reverse-edge entry (the seed ``_rdeps[obj_id]`` or any node
            reached during the walk) is present but bound to ``None`` —
            out-of-band corruption surfaced as a logged ``RuntimeError`` rather
            than a bare ``TypeError``, consistent with :meth:`register` and
            :meth:`unregister`. Because :meth:`cascade_unregister` calls this
            before its ``try`` block, the same ``RuntimeError`` propagates from
            there too (logged here, at the point of detection).
        """
        self._validate_obj_id(obj_id, "dependents_of")
        result: set[str] = set()
        queue: deque[str] = deque()
        first_wave = self._reverse_dependents(obj_id)
        result.update(first_wave)
        queue.extend(first_wave)
        while queue:
            current = queue.popleft()
            for node in self._reverse_dependents(current):
                if node not in result:
                    result.add(node)
                    queue.append(node)
        return frozenset(result)

    def is_registered(self, obj_id: str) -> bool:
        """Return whether ``obj_id`` is currently tracked by the graph.

        Exposes the presence-marker invariant: every registered object has a
        ``_deps`` entry, even if its dependency set is empty (e.g. an ordinary
        Point).
        The command layer can use this to check graph state after load without
        exposing ``_deps`` directly.

        Parameters
        ----------
        obj_id : str
            The object id to query. Must be a non-empty string.

        Returns
        -------
        bool
            ``True`` if ``obj_id`` has an entry in ``_deps``; ``False``
            otherwise.

        Raises
        ------
        TypeError
            If ``obj_id`` is not a ``str`` (including ``None``).
        ValueError
            If ``obj_id`` is an empty string.
        """
        self._validate_obj_id(obj_id, "is_registered")
        return obj_id in self._deps

    def has_dependents(self, obj_id: str) -> bool:
        """Return whether ``obj_id`` has any dependents in the reverse edges.

        Parameters
        ----------
        obj_id : str
            The object id to query. Must be a non-empty string.

        Returns
        -------
        bool
            ``True`` if ``obj_id`` is tracked as a key in the reverse edges
            (meaning it has one or more dependents); ``False`` otherwise.

        Raises
        ------
        TypeError
            If ``obj_id`` is not a ``str`` (including ``None``).
        ValueError
            If ``obj_id`` is an empty string.
        """
        self._validate_obj_id(obj_id, "has_dependents")
        return obj_id in self._rdeps

    def _test_only_dep_ids_of(self, obj_id: str) -> frozenset[str]:
        """Return a read-only snapshot of ``obj_id``'s forward-edge set.

        Test-only accessor so the test suite can assert per-object forward-edge
        pruning without poking ``_deps`` directly. Returns an empty frozenset
        for an unregistered id (no distinction from a registered object whose
        dependency set is empty — use :meth:`is_registered` for that). Not part
        of the public API; production code must not call it.

        Parameters
        ----------
        obj_id : str
            The object whose direct dependencies to snapshot.

        Returns
        -------
        frozenset[str]
            The ids ``obj_id`` directly depends on; empty if unregistered or
            registered with no dependencies.
        """
        return frozenset(self._deps.get(obj_id, _EMPTY))

    def _test_only_assert_consistent(self) -> None:
        """Assert the bidirectional mirror invariant holds on both maps.

        Every forward edge ``(obj_id, dep_id)`` in ``_deps`` must have a
        matching reverse edge in ``_rdeps``, and vice versa. ``_rdeps`` must
        never contain an empty set. Call this at the end of mutation-heavy
        test scenarios to catch any regression that silently breaks the mirror.

        **Note on ``_rdeps`` keys vs. values (the asymmetry):** An ``_rdeps``
        *key* is a *dependency* that something references; it need not itself be
        registered in ``_deps`` (callers may register a dependent before its
        dependency, so the key is a forward reference and asserting its presence
        in ``_deps`` would flag valid references, not bugs). By contrast, every
        *member* of an ``_rdeps`` value set is a *dependent*, and a dependent
        always has a ``_deps`` entry created by its own :meth:`register` call —
        which is why the ``forward is None`` backstop in :meth:`unregister`
        cannot fire via the public API. These two statements describe different
        scenarios (an unregistered dependency-key versus a guaranteed-registered
        dependent-member) and so do not conflict. The pruning logic in
        :meth:`unregister` ensures no stale ``_rdeps`` entries survive a
        properly ordered cascade delete.

        **How corruption surfaces:** :meth:`unregister` defends the mirror
        invariant in two places, both raising ``RuntimeError`` (never a bare
        ``AttributeError``/``TypeError``) so corruption is reported cleanly: (a)
        a pre-mutation bidirectional check that walks both directions before any
        edge is touched, and (b) the defensive ``forward is None`` backstop in
        the reverse-edge cleanup loop. A dependent with *no* ``_deps`` entry (a
        missing key) is caught by the Direction-1 pre-check (``dependent not in
        self._deps``); the ``forward is None`` backstop instead fires only for a
        dependent whose ``_deps`` *value* is ``None`` (a present key bound to
        ``None`` rather than a set) — a distinct corruption shape. Because the
        pre-check guarantees every dependent has a non-``None`` ``_deps`` entry,
        the backstop cannot fire via the public API; it exists solely so
        out-of-band corruption routes through the documented ``RuntimeError``
        handler rather than escaping as ``AttributeError``.

        **Warning:** This protected helper is not part of the public API. It
        raises ``AssertionError`` explicitly (no ``assert`` statements), so it
        is **not** disabled by running Python with ``-O``/``-OO``. It is still
        intended for test-time invariant verification only — its O(|edges|)
        full-graph scan makes it unsuitable as a production guard.

        Raises
        ------
        AssertionError
            If any forward edge is missing its reverse mirror, any reverse edge
            is missing its forward mirror, or ``_rdeps`` contains an empty set.
        """
        for obj_id, fwd in self._deps.items():
            for dep_id in fwd:
                if obj_id not in self._rdeps.get(dep_id, _EMPTY):
                    raise AssertionError(
                        f"forward edge {obj_id!r}→{dep_id!r} has no matching reverse edge"
                    )
        for dep_id, rev in self._rdeps.items():
            if not rev:
                raise AssertionError(f"_rdeps must not contain empty sets; found key {dep_id!r}")
            for obj_id in rev:
                if dep_id not in self._deps.get(obj_id, _EMPTY):
                    raise AssertionError(
                        f"reverse edge {dep_id!r}→{obj_id!r} has no matching forward edge"
                    )

    @staticmethod
    def deps_for_type(obj: GeoObject) -> set[str]:
        """Derive the forward-edge set (direct dependencies) for ``obj``.

        Thin alias for the module-level :func:`deps_for_type` function so that
        callers using the ``DependencyGraph.deps_for_type(obj)`` or
        ``graph.deps_for_type(obj)`` call patterns continue to work without
        change. New code should prefer calling the module-level function
        directly, which separates type-dispatch from graph mechanics.

        See :func:`deps_for_type` for full documentation.
        """
        return deps_for_type(obj)


# pylint: disable-next=too-many-branches,too-many-statements
def deps_for_type(obj: GeoObject) -> set[str]:
    """Derive the forward-edge set (direct dependencies) for any ``GeoObject``.

    Centralises the per-type edge table so command code never has to
    pattern-match on type names. The table, keyed on ``obj.type``:

    ===========  ===================================================
    Type         Direct dependencies
    ===========  ===================================================
    point        ``set(parent_ids)`` for an intersection point, else none
    line         ``{point_a_id, point_b_id}``
    polygon      ``set(point_ids)``
    ray          ``{origin_id}``
    vector       ``{origin_id}`` plus ``{endpoint_id}`` when set
    circle       ``{center_id}``
    ball         ``{center_id}``
    cylinder     ``{base_center_id}``
    solid        ``set(layers)`` — ``layers`` is a ``tuple[str, ...]`` of
                 Polygon (``pg_``) or Point (``pt_``) ids, with at most one
                 Point id (apex/nadir -- must be first or last element;
                 enforced by ``Solid.__post_init__``). That structural
                 validation (minimum two layers, ``pg_``/``pt_`` prefix
                 rules) lives in ``Solid.__post_init__``; this function
                 adds its own no-layer, non-string, and empty-string
                 reference guards, which defend against instances built
                 outside the dataclass constructor.
    tangent      ``{shape_id, point_id}`` — ``shape_id`` is the id of a
                 Circle or Ball.
    ===========  ===================================================

    Parameters
    ----------
    obj : GeoObject
        The object whose forward-edge set to derive. ``obj.type`` must be
        one of the ten known type strings; all type-specific reference
        attributes must be present on the instance.

    Returns
    -------
    set[str]
        A fresh set of IDs that ``obj`` directly depends on. Empty for an
        ordinary Point.

    Raises
    ------
    TypeError
        If a type-specific scalar reference field contains a non-``str``
        truthy value that passes the truthiness guard but would corrupt the
        dependency set (e.g. ``point_a_id=42``), or if a reference *sequence*
        (``point.parent_ids`` / ``polygon.point_ids`` / ``solid.layers``)
        contains a non-``str`` element. The message names the bad attribute and its value so callers
        can identify the source. The sequence-element checks raise ``TypeError``
        (not ``ValueError``) to stay consistent with the scalar-field checks, so
        command code catching ``TypeError`` to detect model corruption catches
        the point/polygon/solid cases too.
    ValueError
        If ``obj.type`` is not one of the ten known object types, if a required
        reference field (scalar or sequence element) contains an empty string,
        if a reference collection (``polygon.point_ids`` / ``solid.layers``) is
        empty, or if ``point.parent_ids`` is set but does not hold two different
        IDs.
    AttributeError
        If a known type string is present but the instance is not of the
        matching model class, or lacks the type-specific attribute
        (programming error — the model dataclass is inconsistent with its
        type discriminant).
    """
    # Dispatch on the string discriminant ``obj.type`` — the same
    # discriminated-union key used by the JSON wire format — rather than
    # the class alone. The class is matched alongside it so that a static checker
    # can verify the subtype-only attribute reads in each arm; an instance whose
    # class contradicts its ``type`` falls through to the ``AttributeError`` arm.
    # The ten-arm match plus per-arm validation exceeds pylint's default
    # branch and statement limits; the disable is above the function signature.
    match obj.type, obj:
        # A guard, not a class pattern: one more class pattern takes pyright past
        # the limit up to which it narrows ``obj`` in the arms below.
        case "point", _ if isinstance(obj, Point):
            if obj.parent_ids is None:
                return set()
            # The constructor checks this too; like the guards below, this one is
            # for an instance that was changed afterwards.
            if (
                len(obj.parent_ids) != 2
                or not all(obj.parent_ids)
                or obj.parent_ids[0] == obj.parent_ids[1]
            ):
                raise ValueError(
                    f"deps_for_type: point {obj.id!r} must have two different non-empty "
                    f"parent_ids; got {obj.parent_ids!r}"
                )
            if any(not isinstance(p, str) for p in obj.parent_ids):
                raise TypeError(
                    f"deps_for_type: point {obj.id!r} has non-str element(s) in "
                    f"parent_ids={obj.parent_ids!r}"
                )
            return set(obj.parent_ids)
        case "line", Line():
            if not isinstance(obj.point_a_id, str):
                raise TypeError(
                    f"deps_for_type: line {obj.id!r} has non-str point_a_id={obj.point_a_id!r}"
                )
            if not isinstance(obj.point_b_id, str):
                raise TypeError(
                    f"deps_for_type: line {obj.id!r} has non-str point_b_id={obj.point_b_id!r}"
                )
            if not obj.point_a_id or not obj.point_b_id:
                raise ValueError(
                    f"deps_for_type: line {obj.id!r} has empty point reference "
                    f"(point_a_id={obj.point_a_id!r}, point_b_id={obj.point_b_id!r})"
                )
            return {obj.point_a_id, obj.point_b_id}
        case "polygon", Polygon():
            # Polygon.__post_init__ now rejects fewer than three vertices, so
            # an empty/short point_ids list is only reachable for instances
            # built outside the normal constructor (e.g. via
            # ``object.__setattr__``). This guard remains as defense-in-depth —
            # same rationale as the non-str element guards below — so such a
            # malformed polygon never registers with no edges, which would be
            # indistinguishable from an ordinary Point and invisible to every cascade.
            if not obj.point_ids:
                raise ValueError(f"deps_for_type: polygon {obj.id!r} has no point references")
            if any(not isinstance(p, str) for p in obj.point_ids):
                raise TypeError(
                    f"deps_for_type: polygon {obj.id!r} has non-str point reference "
                    f"in point_ids={obj.point_ids!r}"
                )
            if "" in obj.point_ids:
                raise ValueError(
                    f"deps_for_type: polygon {obj.id!r} has empty point reference "
                    f"in point_ids={obj.point_ids!r}"
                )
            return set(obj.point_ids)
        case "ray", Ray():
            if not isinstance(obj.origin_id, str):
                raise TypeError(
                    f"deps_for_type: ray {obj.id!r} has non-str origin_id={obj.origin_id!r}"
                )
            if not obj.origin_id:
                raise ValueError(f"deps_for_type: ray {obj.id!r} has empty origin reference")
            return {obj.origin_id}
        case "vector", Vector():
            if not isinstance(obj.origin_id, str):
                raise TypeError(
                    f"deps_for_type: vector {obj.id!r} has non-str origin_id={obj.origin_id!r}"
                )
            if not obj.origin_id:
                raise ValueError(f"deps_for_type: vector {obj.id!r} has empty origin reference")
            deps = {obj.origin_id}
            if obj.endpoint_id is not None:
                if not isinstance(obj.endpoint_id, str):
                    raise TypeError(
                        f"deps_for_type: vector {obj.id!r} has non-str "
                        f"endpoint_id={obj.endpoint_id!r}"
                    )
                if not obj.endpoint_id:
                    raise ValueError(
                        f"deps_for_type: vector {obj.id!r} has empty endpoint reference"
                    )
                deps.add(obj.endpoint_id)
            return deps
        case "circle" | "ball", Circle() | Ball():
            if not isinstance(obj.center_id, str):
                raise TypeError(
                    f"deps_for_type: {obj.type} {obj.id!r} has non-str center_id={obj.center_id!r}"
                )
            if not obj.center_id:
                raise ValueError(f"deps_for_type: {obj.type} {obj.id!r} has empty center reference")
            return {obj.center_id}
        case "cylinder", Cylinder():
            if not isinstance(obj.base_center_id, str):
                raise TypeError(
                    f"deps_for_type: cylinder {obj.id!r} has non-str "
                    f"base_center_id={obj.base_center_id!r}"
                )
            if not obj.base_center_id:
                raise ValueError(
                    f"deps_for_type: cylinder {obj.id!r} has empty base center reference"
                )
            return {obj.base_center_id}
        case "solid", Solid():
            if not obj.layers:
                raise ValueError(f"deps_for_type: solid {obj.id!r} has no layer references")
            if any(not isinstance(layer, str) for layer in obj.layers):
                raise TypeError(
                    f"deps_for_type: solid {obj.id!r} has non-str layer reference "
                    f"in layers={obj.layers!r}"
                )
            if "" in obj.layers:
                raise ValueError(
                    f"deps_for_type: solid {obj.id!r} has empty layer reference "
                    f"in layers={obj.layers!r}"
                )
            # Duplicate layer ids collapse intentionally: cascade semantics
            # only need whether a dependency is referenced at least once.
            return set(obj.layers)
        case "tangent", Tangent():
            if not isinstance(obj.shape_id, str):
                raise TypeError(
                    f"deps_for_type: tangent {obj.id!r} has non-str shape_id={obj.shape_id!r}"
                )
            if not isinstance(obj.point_id, str):
                raise TypeError(
                    f"deps_for_type: tangent {obj.id!r} has non-str point_id={obj.point_id!r}"
                )
            if not obj.shape_id or not obj.point_id:
                raise ValueError(
                    f"deps_for_type: tangent {obj.id!r} has empty reference "
                    f"(shape_id={obj.shape_id!r}, point_id={obj.point_id!r})"
                )
            return {obj.shape_id, obj.point_id}
        case (
            "point"
            | "line"
            | "polygon"
            | "ray"
            | "vector"
            | "circle"
            | "ball"
            | "cylinder"
            | "solid"
            | "tangent",
            _,
        ):
            raise AttributeError(
                f"deps_for_type: {obj.id!r} has type {obj.type!r} but is a "
                f"{type(obj).__name__}, which lacks that type's reference fields"
            )
        case _:
            raise ValueError(f"deps_for_type: unknown object type {obj.type!r}")
