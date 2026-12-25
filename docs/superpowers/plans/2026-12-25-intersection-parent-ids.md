# Intersection Parent IDs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A point created by an intersection remembers its two parents, is deleted with them, follows them when they change, and lets the user decide when it can no longer follow.

**Architecture:** `Point` gains an optional `parent_ids` field that feeds the dependency graph. The recompute logic moves out of `MovePointCommand` into a new `services/recompute.py`, which works in dependency order and reports lost intersections. Both geometry-changing commands use it. They raise an error on a lost intersection unless called with `detach=True`, so the UI can ask first.

**Tech Stack:** Python 3.14, NumPy, SciPy (`linear_sum_assignment`), Shapely 2, pytest.

**Spec:** `docs/superpowers/specs/2026-12-25-intersection-parent-ids-design.md`

## Global Constraints

- Start from `main` after PR #122 merges; it changes `point.py`, `commands.py` tests and `tests/builders.py`. Branch: `feat/intersection-parent-ids`.
- Every new `.py` file starts with the Apache 2.0 header from `CLAUDE.md`.
- Public classes and functions get NumPy-style docstrings.
- `services/` imports only `models/` and `utils/`. No `tkinter` or `matplotlib`.
- Tolerances come from `geometry/utils/constants.py`, never literals.
- Intersections use only easting and northing. A recomputed point keeps its altitude.
- `git add` new files before running `./scripts/check.sh`; it only checks tracked files.
- Existing tests keep passing unchanged, except `test_reference_fields_set_matches_expected`, which pins the reference-field set.
- The prompt window and the JSON serializer are not part of this plan (#41, #17).

## Review Focus

1. A move puts one end of a parent line on top of the other: the intersection counts as lost, with no crash and no NaN coordinates (Task 4).
2. The same intersection was computed twice, giving two points at one position: a normal move keeps both (Task 3).
3. The user detaches a point, undoes it, then deletes a parent: the point is deleted again (Task 4).
4. An object built on an intersection point has an ID that sorts before that point: it still uses the new position (Task 3).
5. The user sets an altitude on an intersection point, then moves a parent: the altitude survives (Task 4).
6. A crossing vanishes while the parents still cross elsewhere: the point counts as lost and does not jump (Task 3).
7. The user detaches points with a vertex edit, then deletes a former parent: the points stay (Task 5).

## Files

| File | Change |
| -- | -- |
| `geometry/models/point.py` | `parent_ids` field and its checks |
| `geometry/services/dep_graph.py` | Point dependencies |
| `geometry/services/geometry.py` | `intersection_crossings`, `match_crossings`, and a tolerance in `line_polygon_intersections` |
| `geometry/services/recompute.py` | New: dependency-order recompute, moved out of `commands.py` |
| `geometry/services/commands.py` | `detach` option, `IntersectionLostError`, `independent_copy` |
| `tests/builders.py` | New `line` builder |
| `tests/test_intersection_points.py` | New: recompute and command tests for this feature |
| `spec/MVP.md`, `docs/*.md`, `CLAUDE.md`, `ROADMAP.md` | Field, JSON form, rules, status |

______________________________________________________________________

### Task 1: The field and its dependencies

**Files:** Modify `geometry/models/point.py`, `geometry/services/dep_graph.py` (`deps_for_type`), `geometry/services/commands.py` (`REFERENCE_FIELDS`). Test: `tests/test_models.py`, `tests/test_dep_graph.py`, `tests/test_commands.py`.

**Interfaces:**

- Produces: `Point.parent_ids: tuple[str, str] | None = None`, declared after `altitude`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_models.py`, using the existing `_point_kwargs`:

```python
def test_point_parent_ids_default_to_none():
    assert Point(**_point_kwargs()).parent_ids is None


def test_point_parent_ids_list_is_stored_as_tuple():
    assert Point(**_point_kwargs(parent_ids=["ln_001", "pg_001"])).parent_ids == ("ln_001", "pg_001")


@pytest.mark.parametrize(
    "bad",
    [(), ("ln_001",), ("ln_001", "ln_002", "ln_003"), ("ln_001", "ln_001"), ("ln_001", "ry_001"), ("ln_001", "")],
)
def test_point_rejects_bad_parent_ids(bad):
    with pytest.raises(ValueError, match="parent_ids"):
        Point(**_point_kwargs(parent_ids=bad))
```

In `tests/test_dep_graph.py`, next to `test_deps_for_type_point_is_empty`, add `test_deps_for_type_intersection_point_returns_parents`: a Point with parents `("ln_001", "pg_001")` gives `{"ln_001", "pg_001"}`. In `tests/test_commands.py`, add `parent_ids` to the expected string in `test_reference_fields_set_matches_expected`.

- [ ] **Step 2: Run them and see them fail**

Run: `.venv/bin/pytest tests/test_models.py tests/test_dep_graph.py tests/test_commands.py -q`
Expected: the new tests and `test_reference_fields_set_matches_expected` fail.

- [ ] **Step 3: Implement**

`Point.__post_init__` converts a non-`None` value to a tuple, then raises `ValueError` naming `parent_ids` unless it holds exactly two different IDs, each starting with `ln_` or `pg_`. The point arm of `deps_for_type` returns `set(obj.parent_ids)` or an empty set, and updates its docstring table. Add `"parent_ids"` to `REFERENCE_FIELDS`.

- [ ] **Step 4: Add the cascade test**

Create `tests/test_intersection_points.py`. Add `line(pid, point_a_id, point_b_id) -> Line` to `tests/builders.py`, built with `elevated_kwargs()`. All later tests share this scene:

```python
def crossing_scene() -> tuple[dict[str, GeoObject], DependencyGraph]:
    """Two lines crossing at (5, 5), with pt_005 as their intersection point."""
    crossing = pt("pt_005", 5, 5, altitude=7)
    crossing.parent_ids = ("ln_001", "ln_002")
    items = [
        pt("pt_001", 0, 0), pt("pt_002", 10, 10), pt("pt_003", 0, 10), pt("pt_004", 10, 0),
        line("ln_001", "pt_001", "pt_002"), line("ln_002", "pt_003", "pt_004"), crossing,
    ]
    graph = DependencyGraph()
    for item in items:
        graph.add(item)
    return {item.id: item for item in items}, graph
```

`test_deleting_either_parent_deletes_the_point`, parametrized over `ln_001` and `ln_002`: after `CascadeDeleteCommand` runs, `pt_005` is gone; after undo it is back with the same `parent_ids`; after redo it is gone again.

- [ ] **Step 5: Run the whole suite**

Run: `.venv/bin/pytest -q`. Expected: all pass.

- [ ] **Step 6: Commit** with `feat: record parent IDs on intersection points (#108)`.

______________________________________________________________________

### Task 2: Find and match crossings

**Files:** Modify `geometry/services/geometry.py`. Test: `tests/test_geometry.py`.

**Interfaces:**

- Produces: `intersection_crossings(parent_a: Line | Polygon, parent_b: Line | Polygon, points: Mapping[str, Point]) -> list[np.ndarray]`

- Produces: `match_crossings(old: Sequence[np.ndarray], new: Sequence[np.ndarray]) -> list[int | None]`: for each old crossing, the index of its new crossing, or `None` if it is gone. `old` holds every crossing before the edit, not only those that have a point.

- Changes: `line_polygon_intersections` keeps its signature and order, but no longer depends on rounding.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ([(0, 0), (10, 0)], [(1, 0), (11, 0)], [0, 1]),
        ([(0, 0), (4, 0)], [(3, 0), (100, 0)], [0, 1]),  # smallest total, not nearest first
        ([(0, 0), (10, 0)], [(9, 0)], [None, 0]),  # one crossing left
        ([(0, 0)], [(50, 0), (1, 0)], [1]),  # an extra crossing is ignored
        ([(0, 0), (1, 1)], [], [None, None]),
        ([], [(1, 0)], []),
    ],
)
def test_match_crossings(old, new, expected):
    assert geo.match_crossings([np.array(p, float) for p in old], [np.array(p, float) for p in new]) == expected
```

`test_intersection_crossings_dispatches_by_type`: line and line gives one crossing, or an empty list when parallel; line and polygon gives the same list in either argument order; polygon and polygon equals `polygon_polygon_intersections`.

`test_line_polygon_crossings_ignore_unrelated_vertices` covers a line that touches a corner and a line that follows an edge, before and after the third vertex moves. Both cases fail today:

```python
@pytest.mark.parametrize(
    ("ring", "moved", "through", "expected"),
    [
        ([(0, 0), (5, 2), (18, 16), (6, 20)], (28, 26), [(0, 0), (-6, 12)], [(0, 0)]),
        ([(0, 0), (30, 10), (25, 40), (-5, 30)], (45, 45), [(0, 0), (30, 10)], [(0, 0), (30, 10)]),
    ],
)
def test_line_polygon_crossings_ignore_unrelated_vertices(ring, moved, through, expected):
    origin = np.array([500_000.0, 4_500_000.0])
    for third in (ring[2], moved):
        coords = [*ring[:2], third, ring[3], *through]
        pts = {f"pt_{i:03d}": pt(f"pt_{i:03d}", *(origin + c)) for i, c in enumerate(coords, 1)}
        polygon = poly("pg_001", ["pt_001", "pt_002", "pt_003", "pt_004"])
        result = geo.line_polygon_intersections(line("ln_001", "pt_005", "pt_006"), polygon, pts)
        assert np.array(result) - origin == pytest.approx(np.array(expected, float), abs=1e-6)
```

- [ ] **Step 2: Run them and see them fail**

Run: `.venv/bin/pytest tests/test_geometry.py -q -k crossings`. Expected: the corner and edge cases fail on their values, the others with missing attributes.

- [ ] **Step 3: Implement**

`intersection_crossings` wraps the three existing functions and turns a `None` from `line_intersection` into `[]`. Any other type raises `TypeError`. `match_crossings` runs `scipy.optimize.linear_sum_assignment` on the distances from old to new crossings. It returns early when either list is empty, because SciPy rejects an empty list.

`line_polygon_intersections` stops stretching the line into a long segment for Shapely, because the rounded ends of that segment can miss a vertex. Instead, compute each vertex's signed distance from the infinite line, and treat anything below `EPS_DISTANCE` as zero. The crossings are the vertices at zero, plus one interpolated point on each edge whose ends have opposite signs. An edge that lies on the line then gives its two ends. Remove `_line_span`, `_extended_line` and `_edge_crossings`, which nothing else uses, and update the `_collect_points` docstring.

- [ ] **Step 4: Run the whole suite.** `.venv/bin/pytest -q`. Expected: all pass, including the existing `test_line_polygon_*` tests unchanged.

- [ ] **Step 5: Commit** with `feat: match intersection points to new crossings (#108)`.

______________________________________________________________________

### Task 3: Recompute in dependency order

**Files:** Create `geometry/services/recompute.py`. Modify `geometry/services/commands.py`. Test: `tests/test_intersection_points.py`.

**Interfaces:**

- Consumes: both functions from Task 2.
- Produces:

```python
@dataclass(frozen=True)
class RecomputeResult:
    updated: dict[str, GeoObject]  # new copies, in dependency order, without the root
    lost: tuple[str, ...]  # points whose intersection disappeared, sorted


def recompute_dependents(
    root: GeoObject, before: Mapping[str, GeoObject], graph: DependencyGraph, action: str
) -> RecomputeResult: ...
```

`root` is the edited copy, and `before` is the store as it was before the edit. Both are needed: the old crossings come from `before`. `action` completes the message "Cannot ...", for example `move point 'pt_001'`. Nothing passed in is changed.

- [ ] **Step 1: Write the failing tests** on `crossing_scene()`

- `test_point_follows_its_parents`: with `pt_002` at (10, 20), `updated["pt_005"]` is at (10/3, 20/3), has altitude 7, and `lost == ()`.

- `test_chain_uses_new_positions`: add `pt_006` at (-10/3, 0) and `ln_000` from `pt_006` to `pt_005`. With `pt_002` at (10, 20), the direction of `updated["ln_000"]` is π/4. In ID order this fails, because `ln_000` sorts before `pt_005`.

- `test_lost_point_is_detached_in_place`: with `pt_002` at (10, -10) the lines are parallel. `lost == ("pt_005",)`, and its copy stays at (5, 5) with `parent_ids is None`.

- `test_vanished_crossing_does_not_jump`: polygon `pg_001` with the ring (0, 0), (100, 0), (90, 20), (80, 2), (20, 2), (10, 10) has two teeth. A line along northing 5 crosses each tooth twice, and only the crossing at (5, 5) has a point, `pt_009`. With the first tooth's peak lowered from (10, 10) to (10, 3), `lost == ("pt_009",)` and the point stays at (5, 5), although the second tooth still has two crossings.

- `test_coincident_points_both_follow`: add `pt_006` at (5, 5) with the parents in the other order, `("ln_002", "ln_001")`. With `pt_002` at (10, 20), both points are at (10/3, 20/3) and `lost == ()`.

- `test_dependents_are_updated_in_id_order`: `pt_001` is the centre of `ci_001` and the origin of `vc_001`, and `tg_001` is a tangent on `ci_001`. The keys of `updated` are `ci_001`, `tg_001`, `vc_001`.

- `test_inputs_are_not_changed`: the store and its objects are equal to a deep copy taken before the call.

- [ ] **Step 2: Run them and see them fail**

Run: `.venv/bin/pytest tests/test_intersection_points.py -q`. Expected: import error for `recompute`.

- [ ] **Step 3: Implement**

Move `_point_at`, `_recompute_dependent` and `_directed_value` from `commands.py` as module functions, with their comments. Order the affected objects with `graphlib.TopologicalSorter`, always taking the smallest ready ID (`heapq`). The event order then stays as it is today, except where an object has to wait for one with a higher ID. Add each result to a working copy of the store before the next one.

For a point with parents, get the old crossings from `before` and the new ones from the working copy, both with the parents in sorted ID order, and match them with `match_crossings`. The point follows the old crossing nearest to it. It is lost if that crossing has no match, or if there were no old crossings. Move the `ValueError` and `RuntimeError` wrapping here too, with the current wording. A `graphlib.CycleError` becomes a `RuntimeError`; catch it before `ValueError`, which is its base class.

`MovePointCommand` now calls `recompute_dependents`. Its behaviour for lost points comes in Task 4.

- [ ] **Step 4: Run the whole suite**

Run: `.venv/bin/pytest -q`. Expected: all pass, including every existing `test_move_point_*` test unchanged.

- [ ] **Step 5: Commit** with `refactor: recompute dependents in dependency order (#108)`.

______________________________________________________________________

### Task 4: Moving a point

**Files:** Modify `geometry/services/commands.py`. Test: `tests/test_intersection_points.py`.

**Interfaces:**

- Consumes: `recompute_dependents` from Task 3.

- Produces: `MovePointCommand(..., altitude=None, detach: bool = False)`.

- Produces: `IntersectionLostError(ValueError)` with `point_ids: tuple[str, ...]` (points that would lose their parents) and `dependent_ids: tuple[str, ...]` (everything built on them), both sorted.

- Produces: `independent_copy(point: Point, new_id: str, *, easting: float, northing: float, altitude: float | None = None) -> Point`.

- [ ] **Step 1: Write the failing tests** on `crossing_scene()` plus `pt_006` and `ln_003` from `pt_006` to `pt_005`

- `test_losing_move_raises_and_changes_nothing`: moving `pt_002` to (10, -10) raises `IntersectionLostError` with `point_ids == ("pt_005",)` and `dependent_ids == ("ln_003",)`. Store and graph are unchanged.

- `test_direct_move_raises_and_changes_nothing`: moving `pt_005` to (6, 5) raises with the same `point_ids` and `dependent_ids`. Store and graph are unchanged.

- `test_detach_do_undo_redo`, parametrized over both moves with `detach=True`: moving `pt_002` leaves `pt_005` at (5, 5), and moving `pt_005` puts it at (6, 5). After do, it has no parents and is not in `graph.dependents_of("ln_001")`. After undo, the store equals a deep copy taken at the start, and the point is in `graph.dependents_of("ln_001")` again. Run do and undo twice, to cover redo. After a last do, deleting `ln_001` keeps `pt_005` and `ln_003`.

- `test_direct_move_updates_dependents`: after the detached move of `pt_005` to (6, 5), the direction of `ln_003` matches its new end.

- `test_altitude_only_move_keeps_parents`: moving `pt_005` to (5, 5) with altitude 9 does not raise. A later move of `pt_002` to (10, 20) keeps altitude 9.

- `test_collapsed_parent_line_is_a_lost_intersection`: moving `pt_002` onto (0, 0) raises `IntersectionLostError`. With `detach=True`, `pt_005` stays at (5, 5) and the direction of `ln_001` is finite.

- `test_independent_copy`: give `pt_005` a colour, alpha and visibility that differ from the builder's defaults. Its copy at (6, 5) has the new ID, name `pt_005_new`, no parents, altitude 7, and the same colour, alpha and visibility. With `altitude=9`, the copy has altitude 9.

- `test_create_new_point_do_undo_redo`, parametrized over a direct move (copy `pt_005` to (6, 5)) and a lost intersection (copy `pt_002` to (10, -10)): push a `CreateObjectCommand` for the copy through `CommandHistory`. The store gains only the copy, undo restores the original store, and redo adds the copy again.

- [ ] **Step 2: Run them and see them fail**

Run: `.venv/bin/pytest tests/test_intersection_points.py -q`. Expected: the new tests fail.

- [ ] **Step 3: Implement**

All checks run in `__init__`, before any change. A changed easting or northing on a point with parents counts as lost, together with `RecomputeResult.lost`. `do` and `undo` call `graph.add` for each detached point, with its after and before copy. Update the docstring that says the graph is never touched, and export the new names in `__all__`.

- [ ] **Step 4: Run the whole suite.** `.venv/bin/pytest -q`. Expected: all pass.

- [ ] **Step 5: Commit** with `feat: ask before a move detaches an intersection point (#108)`.

______________________________________________________________________

### Task 5: Editing a polygon's vertices

**Files:** Modify `geometry/services/commands.py`. Test: `tests/test_intersection_points.py`.

**Interfaces:**

- Consumes: `recompute_dependents` and `IntersectionLostError`.

- Produces: `ModifyPolygonVerticesCommand(objects, graph, bus, polygon_id, new_point_ids, *, detach: bool = False)`.

- [ ] **Step 1: Write the failing tests**

Scene: square `pg_001` (0, 0), (10, 0), (10, 10), (0, 10), line `ln_001` along northing 5, and its two intersection points: `pt_011` at (0, 5) with parents `("ln_001", "pg_001")`, and `pt_012` at (10, 5) with parents `("pg_001", "ln_001")`. Built on them: `ln_002` from (10, -5) to `pt_012`, and `so_001` with `pg_001` as a layer.

- `test_vertex_edit_moves_intersection_points`: with the ring (0, 0), (20, 0), (20, 10), (0, 10) the points are at (0, 5) and (20, 5), and the direction of `ln_002` is π/4. `OBJECT_MODIFIED` fires for `pg_001`, `pt_011`, `pt_012`, `ln_002`, `so_001`, in that order. Undo restores the original store and fires in the same order.

- `test_vertex_edit_that_loses_points_asks_first`: with the ring (0, 0), (10, 0), (10, 4), (0, 4) it raises with both points in `point_ids` and `dependent_ids == ("ln_002",)`, and changes nothing.

- `test_vertex_edit_detach_do_undo_redo`: with the same ring and `detach=True`, both points stay in place without parents and leave `graph.dependents_of("ln_001")`. After undo, the store is as it was and both points are in that set again. Run do and undo twice, to cover redo. After a last do, deleting `ln_001` keeps both points.

- `test_vertex_edit_rejects_a_cycle`: using one of the intersection points as a vertex raises `ValueError` matching `depends on`.

- [ ] **Step 2: Run them and see them fail**

Run: `.venv/bin/pytest tests/test_intersection_points.py -q -k vertex`. Expected: fail.

- [ ] **Step 3: Implement**

Reject any new vertex found in `graph.dependents_of(polygon_id)`. Install, restore and fire events for the polygon first, then its dependents. As in Task 4, `do` and `undo` also call `graph.add` for each detached point, with its after and before copy. A Solid built on the polygon now also fires `OBJECT_MODIFIED`, which is right because its shape changed.

- [ ] **Step 4: Run the whole suite.** `.venv/bin/pytest -q`. Expected: all pass.

- [ ] **Step 5: Commit** with `feat: update intersection points on polygon edits (#108)`.

______________________________________________________________________

### Task 6: Documents and final check

**Files:** Modify `spec/MVP.md`, `docs/geo-sketch-design.md`, `docs/implementation-design.md`, `CLAUDE.md`, `ROADMAP.md`.

- [ ] **Step 1: Update the documents**

- `spec/MVP.md`: add `parent_ids` to the Point properties and a JSON example; drop "if the implementation tags such points with parent IDs" from Deletion; add the three prompt choices and the vertex-edit rule to Modification; add the parent and cycle checks to load validation.

- Design docs: the new field, `recompute.py` in the file lists, and the changed command signatures. In `docs/implementation-design.md`, also update the Point rows that say otherwise: the JSON properties table (§7.2) and both dependency edge tables (`dep_graph.py` in §5, and §11).

- `CLAUDE.md`: items 4 and 5 of the domain model, and `recompute` in the list of finished services.

- `ROADMAP.md`: mark #108 done and remove it from the next pull requests.

- [ ] **Step 2: Run the full gate**

Run: `git add -A && ./scripts/check.sh`. Expected: all nine checks pass.

- [ ] **Step 3: Commit** with `docs: describe intersection parent IDs (#108)`, then open the PR.

- [ ] **Step 4: Check #108 item by item**

Go through its Acceptance Criteria and Definition of Done, and post the result on the issue and the PR, as `CLAUDE.md` requires. Add the load checks to #17 and the prompt to #41 as acceptance criteria, so neither is forgotten.
