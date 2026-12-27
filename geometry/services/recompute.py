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

"""Recompute the objects that depend on an edited one, in dependency order.

Moving a Point changes the stored directions and lengths of everything that
references it, and moving a Point or re-vertexing a Polygon moves the Points that
are intersections of a changed Line or Polygon. These chain (point -> line ->
intersection point -> line -> ...), so :func:`recompute_dependents` updates each
object only after everything it depends on.

The per-type rules are in :func:`_recompute_dependent`, whose docstring is the
reference for which derived scalars each type caches, and in
:func:`_follow_parents` for intersection Points. Nothing here changes the store
or the graph: the commands in :mod:`geometry.services.commands` install the
result. This module imports only models, services and utils.
"""

from __future__ import annotations

import copy
import dataclasses
import heapq
import logging
import math
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter

import numpy as np

from geometry.models import GeoObject
from geometry.models.ball import Ball
from geometry.models.circle import Circle
from geometry.models.common import DirectionMode
from geometry.models.line import Line
from geometry.models.point import Point
from geometry.models.polygon import Polygon
from geometry.models.tangent import Tangent
from geometry.models.vector import Vector
from geometry.services.dep_graph import DependencyGraph, deps_for_type
from geometry.services.geometry import (
    azimuth,
    distance,
    elevation,
    intersection_crossings,
    is_convex,
    match_crossings,
    tangent_direction,
)
from geometry.utils.angles import azimuth_to_angle, normalize_to_2pi
from geometry.utils.constants import EPS_DISTANCE

__all__ = ["RecomputeResult", "recompute_dependents"]

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RecomputeResult:
    """What an edit does to the objects that depend on the edited one.

    Fields
    ------
    updated : dict[str, GeoObject]
        New copies of every dependent, keyed by ID, in dependency order. The
        edited object itself is not included.
    lost : tuple[str, ...]
        Sorted IDs of the intersection Points whose intersection disappeared.
        Their copies in ``updated`` stay in place and have no parents.
    """

    updated: dict[str, GeoObject]
    lost: tuple[str, ...]


def recompute_dependents(
    root: GeoObject, before: Mapping[str, GeoObject], graph: DependencyGraph, action: str
) -> RecomputeResult:
    """Recompute everything that depends on an edited object.

    None of the arguments is changed.

    Parameters
    ----------
    root : GeoObject
        The edited copy of the object the change starts from.
    before : Mapping[str, GeoObject]
        The object store as it was before the edit. The old crossings of an
        intersection Point's parents come from here.
    graph : DependencyGraph
        Supplies the dependents of ``root``.
    action : str
        Completes the message "Cannot ...", for example ``"move point 'pt_001'"``.

    Returns
    -------
    RecomputeResult
        The new state of the dependents, and the Points that lost their
        intersection.

    Raises
    ------
    ValueError
        If the edit would invalidate the geometry of a dependent.
    RuntimeError
        If a dependent is structurally inconsistent, or the dependents form a
        cycle.
    """
    try:
        order = list(_dependency_order(root.id, before, graph))
    except CycleError as exc:
        # A CycleError is a ValueError, which callers read as a rejected edit.
        _logger.exception("Cannot %s: the dependents form a cycle", action)
        raise RuntimeError(
            f"Cannot {action}: the dependents form a cycle {exc.args[1]!r}; "
            f"the store is inconsistent"
        ) from exc
    except (ValueError, AttributeError, TypeError) as exc:
        # A dependent with a corrupt reference; ``deps_for_type`` names it.
        _logger.exception("Cannot %s: a dependent is structurally inconsistent", action)
        raise RuntimeError(
            f"Cannot {action}: a dependent is structurally inconsistent ({exc!r}); "
            f"the store is inconsistent"
        ) from exc

    store = {**before, root.id: root}
    # Points with the same parents share one entry, because finding and matching
    # the crossings is the slow part. An entry cannot go stale: the parents, and
    # all their points, get their new state before any point that follows them.
    matched: dict[tuple[str, ...], _MatchedCrossings] = {}
    lost: list[str] = []
    for dep_id in order:
        dependent = before[dep_id]
        try:
            if isinstance(dependent, Point) and dependent.parent_ids is not None:
                # Sorted, because the order of the IDs carries no meaning but
                # would change the rounding.
                pair = tuple(sorted(dependent.parent_ids))
                if pair not in matched:
                    matched[pair] = _match_parents(pair, before, store)
                followed = _follow_parents(dependent, matched[pair])
                if followed is None:
                    lost.append(dep_id)
                    followed = dataclasses.replace(dependent, parent_ids=None)
                store[dep_id] = followed
            else:
                store[dep_id] = _recompute_dependent(dependent, store)
        except (ValueError, OverflowError) as exc:
            # An edit can invalidate a dependent's geometry — e.g. it makes a
            # Tangent's surface point coincide horizontally with its circle's
            # center, so ``tangent_direction`` raises "zero-radius circle has
            # no tangent", or it moves a point so far that a distance overflows.
            # Nothing has been changed yet, so the store and graph stay
            # clean; re-raise with the edit and the offending dependent named.
            _logger.exception(
                "Cannot %s: it would invalidate dependent %r; rejecting it", action, dep_id
            )
            raise ValueError(
                f"Cannot {action}: it would invalidate dependent {dep_id!r} ({exc}); "
                f"the edit was rejected"
            ) from exc
        except (KeyError, AttributeError, TypeError) as exc:
            # A structural inconsistency rather than invalid geometry: the
            # dependent names a store id (an endpoint, a circle center, a parent)
            # that is absent, raising ``KeyError``; or it resolves a field on a
            # malformed object, raising ``AttributeError``; or it names an object
            # of the wrong type, or yields a value of the wrong type to a geometry
            # helper, raising ``TypeError``.
            # None of these is a user-rejectable geometry error, so surface
            # them all as a ``RuntimeError`` naming the edit and the
            # offending dependent, chained from the original exception.
            _logger.exception(
                "Cannot %s: recompute of dependent %r hit a structural inconsistency",
                action,
                dep_id,
            )
            raise RuntimeError(
                f"Cannot {action}: dependent {dep_id!r} is "
                f"structurally inconsistent ({exc!r}); the store is inconsistent"
            ) from exc
    return RecomputeResult(
        updated={dep_id: store[dep_id] for dep_id in order}, lost=tuple(sorted(lost))
    )


def _dependency_order(
    root_id: str, objects: Mapping[str, GeoObject], graph: DependencyGraph
) -> Iterator[str]:
    """Yield the dependents of ``root_id``, each after those it depends on.

    The smallest ID that is ready always comes next. The order, and with it the
    event order of the commands, is therefore stable, and plain ID order except
    where an object has to wait for one with a higher ID.
    """
    affected = {dep_id for dep_id in graph.dependents_of(root_id) if dep_id in objects}
    sorter = TopologicalSorter(
        {dep_id: deps_for_type(objects[dep_id]) & affected for dep_id in affected}
    )
    sorter.prepare()
    ready: list[str] = []
    while sorter.is_active():
        for unblocked in sorter.get_ready():
            heapq.heappush(ready, unblocked)
        dep_id = heapq.heappop(ready)
        yield dep_id
        sorter.done(dep_id)


def _point_at(store: Mapping[str, GeoObject], point_id: str) -> Point:
    """Return the :class:`Point` stored under ``point_id``.

    Raises
    ------
    KeyError
        If ``point_id`` is absent from ``store``.
    TypeError
        If the stored object is not a Point.
    """
    obj = store[point_id]
    if not isinstance(obj, Point):
        raise TypeError(f"object {point_id!r} is a {type(obj).__name__}, not a Point")
    return obj


def _crossings(parent_ids: tuple[str, ...], store: Mapping[str, GeoObject]) -> list[np.ndarray]:
    """Every crossing of the two parents, as they are in ``store``.

    Raises
    ------
    KeyError
        If a parent, or a point it uses, is absent from ``store``.
    TypeError
        If a parent is not a Line or Polygon, or its references are corrupt.
    """
    parents: list[Line | Polygon] = []
    points: dict[str, Point] = {}
    for parent_id in parent_ids:
        parent = store[parent_id]
        if not isinstance(parent, (Line, Polygon)):
            raise TypeError(
                f"object {parent_id!r} is a {type(parent).__name__}, not a Line or Polygon"
            )
        parents.append(parent)
        try:
            point_ids = deps_for_type(parent)
        except ValueError as exc:
            # A ValueError would read as an edit that the geometry forbids.
            raise TypeError(f"parent {parent_id!r} has a corrupt reference: {exc}") from exc
        points.update({pid: _point_at(store, pid) for pid in point_ids})
    return intersection_crossings(parents[0], parents[1], points)


@dataclass(frozen=True)
class _MatchedCrossings:
    """The crossings of two parents before and after an edit.

    Fields
    ------
    old, new : list[numpy.ndarray]
        All crossings before and after the edit.
    matches : list[int or None]
        For each old crossing, the index of its new one, or ``None`` if it is gone.
    """

    old: list[np.ndarray]
    new: list[np.ndarray]
    matches: list[int | None]


def _match_parents(
    parent_ids: tuple[str, ...], before: Mapping[str, GeoObject], after: Mapping[str, GeoObject]
) -> _MatchedCrossings:
    """Match the crossings of two parents in ``before`` to those in ``after``."""
    old, new = _crossings(parent_ids, before), _crossings(parent_ids, after)
    return _MatchedCrossings(old, new, match_crossings(old, new))


def _follow_parents(point: Point, crossings: _MatchedCrossings) -> Point | None:
    """Return ``point`` moved with its intersection, or ``None`` if that is gone.

    The point follows the old crossing nearest to it. Its altitude is kept,
    because intersections are 2D. An edit that changes no crossing, such as one to
    an altitude, leaves the point as it is, even if a loaded file placed it away
    from its parents' crossings.
    """
    old, new = crossings.old, crossings.new
    if np.array_equal(old, new):
        return copy.deepcopy(point)
    if not old:
        return None
    here = np.array([point.easting, point.northing])
    nearest = min(range(len(old)), key=lambda i: float(np.hypot(*(old[i] - here))))
    match = crossings.matches[nearest]
    if match is None:
        return None
    return dataclasses.replace(point, easting=float(new[match][0]), northing=float(new[match][1]))


def _recompute_dependent(obj: GeoObject, store: Mapping[str, GeoObject]) -> GeoObject:
    """Return a deep copy of ``obj`` with its point-derived scalars refreshed.

    ``store`` must already hold the new state of everything ``obj`` depends on.
    An intersection Point goes through :func:`_follow_parents` instead. The
    per-type rules:

    * **Line** — recompute ``direction`` (azimuth ``point_a -> point_b``,
      converted to the line's ``direction_mode``) and ``elevation``.
    * **Vector** — only in Origin+Endpoint mode (``endpoint_id is not None``):
      recompute ``direction``, ``elevation``, and ``length`` from
      ``origin -> endpoint``. In Length+Direction mode the vector merely
      translates with its origin, so it is returned unchanged.
    * **Ray** — a ray is an origin plus an *intrinsic* direction, so moving
      its origin only translates it; nothing point-derived is stored, hence
      a no-op copy (this is why Ray differs from Line/Vector despite the
      issue grouping them together).
    * **Tangent** — recompute ``direction`` from
      :func:`~geometry.services.geometry.tangent_direction` (center -> point),
      converted to the tangent's mode. ``elevation`` is intentionally left
      as-is: a Circle tangent keeps ``elevation == 0.0`` and a Ball tangent
      keeps its user-supplied elevation.
    * **Polygon** — recompute the cached ``is_convex`` flag.
    * **Circle / Ball / Cylinder / Solid** — no point-derived stored scalar,
      returned as an unchanged copy.

    Parameters
    ----------
    obj : GeoObject
        The dependent to recompute (not mutated; a copy is returned).
    store : Mapping[str, GeoObject]
        Object store already reflecting the edit.

    Returns
    -------
    GeoObject
        A deep copy of ``obj`` with refreshed derived scalars.
    """
    result = copy.deepcopy(obj)
    if isinstance(result, Line):
        pa = _point_at(store, result.point_a_id)
        pb = _point_at(store, result.point_b_id)
        az = float(azimuth(pa, pb))
        result.direction = _directed_value(az, result.direction_mode)
        result.elevation = float(elevation(pa, pb))
    elif isinstance(result, Vector):
        # Length+Direction vectors (endpoint_id is None) translate with the
        # origin and store no point-derived geometry, so leave them as-is.
        if result.endpoint_id is not None:
            origin = _point_at(store, result.origin_id)
            endpoint = _point_at(store, result.endpoint_id)
            az = float(azimuth(origin, endpoint))
            result.direction = _directed_value(az, result.direction_mode)
            result.elevation = float(elevation(origin, endpoint))
            result.length = float(distance(origin, endpoint))
            # The deepcopy + setattr install path bypasses
            # ``Vector.__post_init__``, so mirror its length guard here: an
            # edit that collapses the origin onto the endpoint yields
            # length ~ 0 and would otherwise install a degenerate Vector
            # silently. Raising ValueError routes through the ``except
            # ValueError`` arm in ``recompute_dependents`` and surfaces as a rejected
            # edit (the Tangent zero-radius analogue does the same).
            if not math.isfinite(result.length) or result.length <= EPS_DISTANCE:
                raise ValueError(
                    f"vector {result.id!r} would collapse onto its "
                    f"endpoint (length {result.length!r} <= {EPS_DISTANCE}); the "
                    f"vector would be degenerate"
                )
    elif isinstance(result, Tangent):
        shape = store[result.shape_id]
        if not isinstance(shape, (Circle, Ball)):
            raise TypeError(
                f"object {result.shape_id!r} is a {type(shape).__name__}, not a Circle or Ball"
            )
        center = _point_at(store, shape.center_id)
        point = _point_at(store, result.point_id)
        az = float(tangent_direction(center, point))
        result.direction = _directed_value(az, result.direction_mode)
        # elevation is deliberately not recomputed (see the docstring).
    elif isinstance(result, Polygon):
        # A vertex that moves refreshes only the cached convexity flag, whether
        # it was moved directly or is an intersection point that followed its
        # parents. This deliberately does NOT re-wind or re-validate the
        # polygon: MVP.md ("Polygon Degeneracy") exempts moved points, and
        # re-winding and validation happen only when this polygon's own vertex
        # list is edited. Do not "fix" this to call the polygon validators here.
        vertices = {pid: _point_at(store, pid) for pid in result.point_ids}
        result.is_convex = bool(is_convex(result, vertices))
    # Ray / Circle / Ball / Cylinder / Solid: unchanged copy.
    return result


def _directed_value(az: float, mode: DirectionMode) -> float:
    """Convert an azimuth (radians) into the stored value for ``mode``.

    In :attr:`DirectionMode.AZIMUTH` the azimuth is stored directly
    (normalised into ``[0, 2π)``); in :attr:`DirectionMode.ANGLE` it is
    converted to a math angle via :func:`azimuth_to_angle`, which already
    returns a ``normalize_to_2pi`` result, so no second normalisation is
    applied there. Mirrors the conversion the creation path uses so a moved
    object's stored ``direction`` matches a freshly created one.

    Parameters
    ----------
    az : float
        Azimuth in radians (CW from North).
    mode : DirectionMode
        The dependent object's stored direction convention.

    Returns
    -------
    float
        The value to store in the object's ``direction`` field.
    """
    if mode is DirectionMode.AZIMUTH:
        return float(normalize_to_2pi(az))
    # azimuth_to_angle already normalises into [0, 2π), so no outer
    # normalize_to_2pi is needed here (it would be a no-op).
    return float(azimuth_to_angle(az))
