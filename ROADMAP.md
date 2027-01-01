# GeoSketch Roadmap

Snapshot: 2027-01-01, with #12, #17, #18, #19, #20, #22, #23, #24, #25, #51, #73, #81, #108, #109 and #110 done. Scope comes from `spec/MVP.md`; work items are GitHub issues. Sizes (S/M/L) are relative effort, not dates.

## Where the project stands

- **Built and tested:** models (10 types), utils, the geometry, validation, dependency-graph and command services, the project coordinator and JSON persistence. All nine gate checks pass.
- **Main window:** menubar with shortcuts, toolbar, status bar and a 2D canvas tab. It opens and saves project files. It cannot yet create or select objects.
- **Not started:** `services/slice.py`, the 3D and Slice tabs, click capture, cards, forms, dialogs and the properties panel.
- **GitHub:** 44 open issues (8 epics, 36 work items), 32 closed.
- **No release exists** yet.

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
| -- | -- | -- |
| #106 Fix the wheel build | S | **Done.** Packages are declared explicitly and CI builds the wheel |
| #107 Refresh `README.md` | S | **Done** |
| #81 Cascade delete with a duplicated layer ID | S | **Done.** The code already handled it; a test now covers delete, undo and redo |
| Settle #82 | S | Rotated and reversed rings are now matched and tested. What remains is the documented limit for layers that turn 90° or more; move that to the Solid form (#68) |
| Merge #79 into #80 and #82 | S | It repeats them, and #81. Keep its one extra item, rejecting degenerate Solids, in #80 |

## M1: Headless core

**Done.** The criterion, now met: a test builds a scene of all 10 types, saves, loads, edits, deletes with cascade and undoes, without a display.

| Order | Issue | Size | Notes |
| -- | -- | -- | -- |
| 1 | #73 `Literal` type names | S | **Done** |
| 2 | #108 Parent IDs on intersection points | M | **Done** |
| 3 | #12 Project coordinator | M | **Done** |
| 4 | #17 + #51 Serializer | L | **Done** |
| 5 | #18 Schema versioning | M | **Done.** Unknown keys and unknown object types are kept |
| any | #109 2D scalar measurements | S | **Done** |

`project.py` may import `persistence/` (decided 2026-12-25), so `Project.load()` can call the serializer. `persistence/` still imports only `models/` and `utils/`: the serializer takes and returns plain `ProjectData`, never a `Project`, so there is no cycle.

Loading must not force hull facet polygons to be CCW (#83), or saving and reopening a 3D hull corrupts it.

M1 completes the scope of epics #1 and #3, and of #2 once #61 is tracked under M5 only.

## M2: First window (2D)

**Done when** the app opens a saved project, draws all 2D shapes, selects by click, and undo, redo, save and refresh work.

| Order | Issue | Size | Notes |
| -- | -- | -- | -- |
| 1 | #110 Headless UI tests in CI | S | **Done.** CI and `check.sh` run the tests under `xvfb-run` |
| 2 | #19 Render instructions | M | **Done** (2D builders). 3D is part of #62, slice of #63 |
| 3 | #20 2D canvas | L | **Done.** Selection target: see below the table |
| 4 | #22 Main window, plus a one-tab #64 | M | **Done.** #64 stays open for M5 |
| 5 | #23 Menubar and shortcuts | M | **Done.** `Ctrl+,` comes with #44, `F1` to `F3` with #64 |
| 6 | #24 Toolbar, #25 Status bar | S each | **Done** |
| 7 | #21 Click capture | M | Needed to select by click, and by the click modes in M3 |

Closes the 2D scope of epics #4 and #5.

**Selection target (10 ms).** Measured under `xvfb-run` with `scripts/benchmark_selection.py`, which times the highlight until it is on screen. Only the area around the old and the new highlight is copied to the screen, so the cost depends on the size of that area and of the canvas. At the 95th percentile the target is met up to 1920x1030, and at 2560x1390 for points and small circles (about 5 ms). A highlight that spans a 2560x1390 canvas takes about 15 ms, which is accepted. `docs/geo-sketch-design.md` has the full table.

## M3: Object CRUD (release v0.2.0)

**Done when** a user can finish spec workflow 1 (basic geometry), workflow 5 (bad import) and workflow 6 (undo a cascade delete).

| Order | Issue | Size | Notes |
| -- | -- | -- | -- |
| 1 | #26 Form base, #39 Left panel | M each | Build the Create card from a list of types so M5 only adds entries |
| 2 | #28 Point form, #29 Line form | M, S | Proves the form pattern end to end before it is repeated |
| 3 | #38 Delete dialog, #37 Properties panel | S, L | Completes create, edit and delete. #38 replaces the message box that confirms a delete now |
| 4 | #27 Reference-point widget | S | #28's relative mode needs it, so finish that part of #28 here |
| 5 | #30 Polygon, #31 Ray, #32 Vector, #33 Circle | L, M, M, S | Independent of each other |
| 5 | #34 Tangent | M | Circle only; Ball mode moves to M5 |
| 6 | #35 Point import, #36 Polygon import | M each |  |
| any | #127 Command and ID safeguards | S | Not urgent: ordinary use does not run into them |

Closes the 2D scope of epics #6 and #7.

## M4: 2D analysis (release v0.3.0)

**Done when** spec workflows 2, 3 and 4 work through the UI.

| Order | Issue | Size | Notes |
| -- | -- | -- | -- |
| 1 | #42 Distances | S | Simplest; sets the dialog pattern |
| 2 | #41 Intersections | M | Uses the M1 parent IDs and adds the lost-intersection prompt |
| 3 | #40 Direction, convexity, 2D hull | M | 3D hull moves to M5 |
| 4 | #43 Measurements | M | Includes prism and cylinder-by-height volume |
| 5 | #111 Convex skull service, then its dialog in #40 | L | See Decision 2 |
| 6 | #112 Settings storage | S | #8 and #39 need settings that survive a restart; nothing defines where they live |
| 7 | #44 Options dialog | M | Tolerances are constants imported by name, so editing them has no effect until services read them from one place. See Decision 3 |

Closes the 2D scope of epic #8.

## M5: 3D and slice

**Done when** all 10 types can be created and edited, and seen in all three tabs.

| Order | Issue | Size | Notes |
| -- | -- | -- | -- |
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
- Ship a standalone build (decided 2026-12-25). The design prefers `briefcase`.

## Decisions needed

| # | Decision | Needed before | Recommendation |
| -- | -- | -- | -- |
| 1 | Should points made by an intersection remember their parents? | M1 serializer | **Accepted 2026-12-25: yes**, as optional parent IDs. **Done** in #108 |
| 2 | How exact must the convex skull be? | M4 | **Accepted 2026-12-25:** ship a flagged approximation and leave the O(n⁷) exact method out of v1.0. The spec only asks to "consider" it |
| 3 | Should tolerances be editable by users? | M4 | Drop the tab from v1.0. It touches every service and model, and changing a tolerance can invalidate existing objects |

Decision 3 changes the UI spec, so update that spec if it is accepted.

## Main risks

| Risk | Early check |
| -- | -- |
| Selection is slower than 10 ms on large windows | Measured in #20 (see M2); accepted for highlights that span a very large canvas. Re-run the benchmark when the highlight path changes |
| The schema changes after files exist | The loader checks the version and keeps unknown keys and object types |
| Seven similar forms drift apart | Prove the base with Point and Line first |
| Solid measures are harder than expected | Keep that work independent, so it blocks only its own panel section |

## Next pull requests

M2 is in progress.

1. #21 Click capture, which completes M2.
2. M3: #26 Form base.
3. M3: #39 Left panel.
