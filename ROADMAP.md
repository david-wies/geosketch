# GeoSketch Roadmap

Snapshot: 2026-12-25, `main` at `db1a102`. Scope comes from `spec/MVP.md`; work items are GitHub issues. Sizes (S/M/L) are relative effort, not dates.

## Where the project stands

- **Built and tested:** models (10 types), utils, and the geometry, validation, dependency-graph and command services. All four gate checks pass, with 806 tests.
- **Not started:** `project.py`, `persistence/`, `services/render.py`, `services/slice.py`, `canvas/` and `ui/`. The app only prints a placeholder.
- **GitHub:** 60 open issues (8 epics, 52 work items), including eight created from this roadmap, 14 closed. No open PRs apart from this roadmap.
- **No release exists**, and none can be cut yet: the wheel build fails (see M0).

The engine is ahead of the product. The priority is therefore the shortest path to a window a user can work in, not more geometry.

## Order of work

```text
M0 Housekeeping
      |
M1 Headless core    create -> save -> load -> undo, no window
      |
M2 First window     open a project and see it in 2D
      |
M3 Object CRUD      create, edit, import, delete          -> v0.2.0
      |
M4 2D analysis      calculations and measurements         -> v0.3.0
      |
M5 3D and slice     Ball, Cylinder, Solid, 3D/Slice tabs
      |
M6 Release          spec acceptance pass                  -> v1.0.0
```

M1 to M5 match the GitHub milestones. Two points shape that order:

1. **M2 does not wait for M5.** M2 ships the `CanvasTabController` with only the 2D tab, and M5 adds the other two. Building the tab host from the start means M5 adds to it rather than replacing it. #19, #21, #22, #23 and #62 to #64 are split this way.
2. **The MVP ends after M5, not M4.** The spec's success criteria include all 10 types, three canvas tabs and the 3D hull.

## M0: Housekeeping

| Item | Size | Why now |
|---|---|---|
| #106 Fix the wheel build | S | setuptools finds two top-level packages (`spec`, `geometry`) and stops, so `release.yml` would fail on the first tag. Declare the packages explicitly and build the wheel in CI |
| #107 Refresh `README.md` | S | It says "pre-implementation" and "seven object types" |
| Add the missing test for #81, then close it | S | Deleting the polygon behind a flat hull already removes the Solid, and undo restores it (checked by running it). Only a test is missing |
| Settle #82 | S | Rotated and reversed rings are now matched and tested. What remains is the documented limit for layers that turn 90° or more; move that to the Solid form (#68) |
| Merge #79 into #80, #81 and #82 | S | It repeats them. Keep its one extra item, rejecting degenerate Solids, in #80 |

## M1: Headless core

**Done when** a test builds a scene of all 10 types, saves, loads, edits, deletes with cascade and undoes, without a display.

| Order | Issue | Size | Notes |
|---|---|---|---|
| 1 | #73 `Literal` type names | S | Do first; the serializer dispatches on these names |
| 2 | #108 Parent IDs on intersection points | M | Decision 1. #41 needs it, no model field exists, and it changes the JSON schema |
| 3 | #12 Project coordinator | M | Everything after this depends on it |
| 4 | #17 + #51 Serializer | L | One PR; #51 is a constraint on #17, not separate work |
| 5 | #18 Schema versioning | M | Design the unknown-key storage together with #17. Must also keep unknown object *types* |
| any | #109 2D scalar measurements | S | Polygon area and perimeter, circle area and circumference, angle between directions, prism and cylinder-by-height volume. Can go in alongside anything else |

Settle one layering conflict in #12: the design says `Project.load()` calls the serializer, yet its layer rules do not let `project.py` import `persistence/`.

Loading must not force hull facet polygons to be CCW (#83), or saving and reopening a 3D hull corrupts it.

Closes epics #1 and #3, and #2 once #61 is tracked under M5 only.

## M2: First window (2D)

**Done when** the app opens a saved project, draws all 2D shapes, selects by click, and undo, redo, save and refresh work.

| Order | Issue | Size | Notes |
|---|---|---|---|
| 1 | #110 Headless UI tests in CI | S | CI has no display setup. Add `xvfb`, keeping `check.sh`, `ci.yml` and `release.yml` in step |
| 2 | #19 Render instructions | M | 2D builder only |
| 3 | #20 2D canvas | L | Riskiest item in M2: measure the 10 ms selection target early |
| 4 | #22 Main window, plus a one-tab #64 | M | First runnable app |
| 5 | #23 Menubar and shortcuts | M | |
| 6 | #24 Toolbar, #25 Status bar | S each | Can run in parallel |
| 7 | #21 Click capture | M | Needed by click modes in M3 |

Closes the 2D scope of epics #4 and #5.

## M3: Object CRUD (release v0.2.0)

**Done when** a user can finish spec workflow 1 (basic geometry), workflow 5 (bad import) and workflow 6 (undo a cascade delete).

| Order | Issue | Size | Notes |
|---|---|---|---|
| 1 | #26 Form base, #39 Left panel | M each | Build the Create card from a list of types so M5 only adds entries |
| 2 | #28 Point form, #29 Line form | M, S | Proves the form pattern end to end before it is repeated |
| 3 | #38 Delete dialog, #37 Properties panel | S, L | Completes create, edit and delete |
| 4 | #27 Reference-point widget | S | #28's relative mode needs it, so finish that part of #28 here |
| 5 | #30 Polygon, #31 Ray, #32 Vector, #33 Circle | L, M, M, S | Independent of each other |
| 5 | #34 Tangent | M | Circle only; Ball mode moves to M5 |
| 6 | #35 Point import, #36 Polygon import | M each | |

Closes the 2D scope of epics #6 and #7.

## M4: 2D analysis (release v0.3.0)

**Done when** spec workflows 2, 3 and 4 work through the UI.

| Order | Issue | Size | Notes |
|---|---|---|---|
| 1 | #42 Distances | S | Simplest; sets the dialog pattern |
| 2 | #41 Intersections | M | Uses the M1 parent IDs |
| 3 | #40 Direction, convexity, 2D hull | M | 3D hull moves to M5 |
| 4 | #43 Measurements | M | Includes prism and cylinder-by-height volume; needs #109 |
| 5 | #111 Convex skull service, then its dialog in #40 | L | See Decision 2 |
| 6 | #112 Settings storage | S | #8 and #39 need settings that survive a restart; nothing defines where they live |
| 7 | #44 Options dialog | M | Tolerances are constants imported by name, so editing them has no effect until services read them from one place. See Decision 3 |

Closes the 2D scope of epic #8.

## M5: 3D and slice

**Done when** all 10 types can be created and edited, and seen in all three tabs.

| Order | Issue | Size | Notes |
|---|---|---|---|
| 1 | #83 Non-CCW hull facets | S | Settle before drawing or editing facets |
| 1 | #113 Complete Solid measures | L | Layers with different vertex counts, and Solids from a 3D hull, raise `ValueError`; the spec promises both |
| 2 | #66 Ball, #67 Cylinder, #68 Solid forms | S, M, L | With their properties-panel sections and #34's Ball mode |
| 3 | #62 3D tab | L | Includes the 3D builder split from #19 |
| 3 | #61 Slice service, #65 Slice controls, #63 Slice tab | L, S, M | #61 first; the other two can follow in parallel |
| 4 | Rest of #64 Tab controller | S | Adds the two tabs, F1 to F3, and per-tab stale state |
| 5 | #80 Sentinel handling | S | Check every `None`, `nan` and `ValueError` path, including degenerate Solids |
| 5 | 3D parts of #40 and #43 | M | 3D hull and 3D measurements |

The forms and the 3D tab can run in parallel with the slice work.

## M6: Release (v1.0.0)

- Check every success criterion and all six workflows in `spec/MVP.md` by hand, and record the results.
- Check the accessibility section of the UI spec.
- Install the wheel on a clean machine and launch the window. Package `GeoSketch.png`, which now sits outside the package.
- Decide whether to ship a standalone build. The design prefers `briefcase`.

## Decisions needed

| # | Decision | Needed before | Recommendation |
|---|---|---|---|
| 1 | Should points made by an intersection remember their parents? The spec leaves it optional, but #41 requires it. | M1 serializer | **Yes**, as optional parent IDs. Adding it later means a schema change |
| 2 | How exact must the convex skull be? | M4 | Ship a flagged approximation and leave the O(n⁷) exact method out of v1.0. The spec only asks to "consider" it |
| 3 | Should tolerances be editable by users? | M4 | Drop the tab from v1.0. It touches every service and model, and changing a tolerance can invalidate existing objects |

Decision 3 changes the UI spec, so update that spec if it is accepted.

## Main risks

| Risk | Early check |
|---|---|
| Selection is slower than 10 ms on large scenes | Benchmark #20 in M2, before M3 builds on it |
| The schema changes after files exist | Settle Decision 1 before #17 merges |
| Seven similar forms drift apart | Prove the base with Point and Line first |
| Solid measures are harder than expected | Keep that work independent, so it blocks only its own panel section |

## Next five pull requests

1. #106 and #107: fix the wheel build, build it in CI, and refresh the README.
2. #73, plus the missing #81 test.
3. #108, after Decision 1.
4. #12 Project coordinator.
5. #17 + #51 serializer, designed together with #18.

#109 can go in alongside any of these.
