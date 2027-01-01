# GeoSketch Design Document

## Overview

GeoSketch is a Python desktop geometry application for creating, visualizing, and analyzing geometric objects in UTM coordinates. Points carry an optional altitude (Z) value (defaulting to 0), enabling a 3D view tab and a general-plane Slice view tab alongside the primary 2D flat view. It is a data-driven CAD-like tool with strong geometric correctness, a render-on-demand canvas model, and a UI guided by `spec/design/geometry-app-ui-ux.md`.

This design targets an Apache 2.0-compatible Python stack. All libraries are permissively licensed and selected for correctness, performance, and low maintenance cost at expected scene sizes (tens to low hundreds of objects).

______________________________________________________________________

## Technology Stack

### Chosen libraries

| Library | Version | Role | License |
| -- | -- | -- | -- |
| `numpy` | `>=2.0` | float64 arithmetic, vectorized operations | BSD-3 |
| `matplotlib` | `>=3.8` | embedded 2D canvas, navigation toolbar | PSF |
| `tkinter` / `ttk` | stdlib | desktop UI, forms, dialogs | Python stdlib |
| `shapely` | `>=2.0` | polygon validity, distance, spatial indexing (`STRtree`) | BSD |
| `scipy` | `>=1.13` | convex hull (QHull), crossing matching (`linear_sum_assignment`) | BSD-3 |

### Performance rationale

**shapely 2.x over 1.x**: The 2.x series rebuilt the Python bindings with a vectorized GEOS API and `STRtree` spatial indexing. The new API calls into GEOS directly from NumPy arrays, eliminating per-object Python overhead. For this project's scene sizes the throughput improvement is secondary; the primary reason to pin `>=2.0` is that the 1.x API is EOL and the 2.x shape-method names are cleaner.

**scipy for convex hull**: `scipy.spatial.ConvexHull` uses QHull (C library, O(n log n) expected). Critically, it returns vertex indices into the original point array, making it trivial to build the hull polygon from existing Point IDs without creating new point objects. `shapely.convex_hull` computes the same geometry but returns a new coordinate array that must then be matched back to existing Point objects — expensive and error-prone. Use `scipy` here.

**matplotlib blitting for selection highlight**: matplotlib redraws are expensive (~50–200 ms for a scene of 50 objects). Selection changes should never trigger a full redraw. Instead, `canvas_view.py` uses matplotlib's **blit API**: the background buffer (the whole scene, without the selection highlight) is saved once after a full refresh; when selection changes, the buffer is restored, only the highlight artists are drawn, and only the area they changed is blitted. The target is under 10 ms (see "Render-on-demand with blitting" for what was measured).

**No numba**: JIT warm-up cost (~1 s for the first call per function) would hurt responsiveness on first use. Scene sizes never justify it. Use NumPy vectorization for any tight loops.

**No jax**: Out-of-scope overhead.

### Library license compatibility

All selected libraries carry BSD-3 or equivalent licenses, which are compatible with Apache 2.0 for application distribution.

______________________________________________________________________

## Package Layout

```text
geometry/               ← main package
  __init__.py
  __main__.py           ← entry point (geometry.__main__:main per pyproject.toml)
  project.py            ← Document/Project: object store, selection, dirty state

  models/               ← pure data classes only — no geometry logic
    __init__.py
    common.py           ← GeoObject base, color/visibility fields, enum definitions
    point.py
    line.py
    polygon.py
    ray.py
    vector.py
    circle.py           ← 2D flat circle (always horizontal)
    ball.py             ← 3D sphere
    cylinder.py         ← 3D cylinder with axis orientation
    solid.py            ← 3D layered solid; references ordered list of Polygon/Point IDs
    tangent.py
    slice_plane.py      ← SlicePlane dataclass (ephemeral view state; not a GeoObject, not persisted)

  services/             ← all business logic; zero tkinter/matplotlib imports
    __init__.py
    geometry.py         ← direction, distance, intersection, area, perimeter, convex hull, convex skull
    validation.py       ← polygon simplicity, tangent membership, tolerance checks
    commands.py         ← undoable command classes and the 100-slot ring-buffer history
    recompute.py        ← dependency-order recompute of dependents after a geometry edit
    render.py           ← produces RenderInstruction lists from model objects (no matplotlib)
    dep_graph.py        ← reverse-reference graph for O(1) cascade delete/recompute
    slice.py            ← slice-plane geometry: plane definition, point membership, segment intersection

  canvas/               ← matplotlib integration
    __init__.py
    canvas_view.py      ← CanvasView: 2D flat tab — FigureCanvasTkAgg, toolbar, cursor read-out, blit strategy, stale tracking
    viewport.py         ← extent arithmetic: clipping, fit, zoom, aspect (no matplotlib or tkinter)
    canvas_view_3d.py   ← CanvasView3D: 3D tab (Axes3D, full-redraw on selection — no blit); not written yet
    canvas_view_slice.py ← CanvasViewSlice: Slice tab canvas — exposes apply_plane(SlicePlane); knows nothing about SliceControlsFrame; not written yet
    interaction.py      ← click-capture state machine (routes to active tab's CanvasView); not written yet

  ui/                   ← tkinter widgets; calls services, never calls geometry directly
    __init__.py
    main_window.py      ← MainWindow: builds the menubar, toolbar, columns and status bar and connects them
    actions.py          ← AppActions: what the menus, toolbar and shortcuts do
    project_files.py    ← ProjectFiles: New/Open/Save/Save As/Close, their dialogs, the project's path
    error_report.py     ← shows errors that leave an event handler
    menubar.py          ← File/Edit/View/Help menus and the keyboard shortcuts
    toolbar.py          ← AppToolbar: icon buttons below the menubar
    status_bar.py       ← StatusBar: title, unsaved-changes dot, cursor position, stale notice
    tooltip.py          ← delayed tooltip for hover and keyboard focus
    icons.py            ← toolbar icons drawn with matplotlib
    side_panel.py       ← SidePanel: collapsible side column
    canvas_tabs.py      ← CanvasTabController (ttk.Notebook): only EventBus subscriber for the views; 2D tab so far, later 3D and Slice tabs + SliceControlsFrame
    slice_controls.py   ← SliceControlsFrame: Z-level entry + slider + plane-mode radios + Apply; not written yet
    dialogs.py          ← create/edit dialogs for all 10 types, import dialogs; not written yet
    properties_panel.py ← right-panel selection details; not written yet
    cards.py            ← left-panel collapsible cards; not written yet

  persistence/          ← JSON serialization; no tkinter
    __init__.py
    serializer.py       ← ProjectData ↔ JSON dict
    schema.py           ← version checking, unknown-key split, load errors
    files.py            ← reads and atomically writes the JSON file

  utils/                ← shared utilities; no geometry logic, no tkinter
    __init__.py
    constants.py        ← EPS_DISTANCE, EPS_ANGLE, EPS_AREA, EPS_PARAM, EPS_ALTITUDE
    angles.py           ← azimuth ↔ angle ↔ radians ↔ degrees conversions
    id_factory.py       ← per-type counter, ID generation, counter reseeding on load
    events.py           ← lightweight synchronous event bus
    version.py          ← APP_VERSION of the installed package

tests/                  ← pytest suite
main.py                 ← thin shim for `python main.py` during development only
pyproject.toml
requirements.txt        ← numpy, matplotlib, shapely, scipy
requirements-dev.in     ← adds ruff, pytest, pytest-cov, flake8, pylint, pyright, yamllint, pymarkdownlnt, mdformat, mdformat-gfm, packaging
requirements-dev.txt    ← lock file compiled from requirements-dev.in; CI and the virtualenv install it
```

> **Entry-point note**: `pyproject.toml` declares `geosketch = "geometry.__main__:main"`, so the real entry point is `geometry/__main__.py`. The root `main.py` is a convenience shim (`from geometry.__main__ import main; main()`) for running with `python main.py` during development. Do not move startup logic into `main.py`.

______________________________________________________________________

## Architecture

### Layer rules

```text
┌─────────────────────────────────────────┐
│  ui/  +  canvas/                        │  calls services; never imports shapely; canvas/ may use numpy
├─────────────────────────────────────────┤
│  project.py                             │  owns object store, selection, history
├─────────────────────────────────────────┤
│  services/                              │  geometry, validation, commands, recompute, dep_graph, render
├─────────────────────────────────────────┤
│  models/                                │  pure data; no logic, no imports above utils/
├─────────────────────────────────────────┤
│  persistence/   utils/                  │  no cross-layer imports
└─────────────────────────────────────────┘
```

- `ui/` and `canvas/` may import from `services/`, `models/`, `utils/`, and `project.py`.
- `ui/` may also import from `persistence/`, to read and write project files.
- **`canvas/` must NOT import from `ui/`** — `ui/` already imports `canvas/`, so the reverse creates a cycle. Coordination between canvas views and UI controls is done via callbacks wired in `ui/canvas_tabs.py`.
- `project.py` may import `services/`, `persistence/`, `models/` and `utils/`.
- `services/` may import `models/` and `utils/` only.
- `persistence/` imports `models/` and `utils/` only.
- Nothing below `project.py` imports `tkinter` or `matplotlib`.

### Data flow

1. **Object creation/update**: dialog validates inputs → calls command (`services/commands.py`) → command calls `services/geometry.py` + `services/validation.py` → mutates `project.py` object store → fires `object_created` / `object_modified` on event bus → `project.py` marks canvas stale
2. **Selection**: canvas click or list click → `project.py.select(id)` → fires `selection_changed` → properties panel refreshes (not written yet) → `CanvasTabController` calls `blit_selection()` on the view (no full redraw). Canvas and list clicks are not written yet
3. **Canvas full refresh**: explicit user action or viewport change → `canvas_view` calls `services/render.py` to get `RenderInstruction` list → draws all visible objects → saves background buffer for blitting → clears stale indicator
4. **Cascade delete**: the UI calls `dep_graph.dependents_of(id)` to collect the full closure → confirmation lists it (a message box until #38) → user confirms → single command removes all; undo restores all
5. **Persistence**: `project.py` converts the project to and from a dict through `persistence/serializer.py`; `persistence/files.py` reads and writes the JSON file. `ui/project_files.py` runs both, shows errors and warnings, and keeps the dirty flag as it was if a write fails. `Project.save` fires no event, so the UI refreshes the title and status bar itself

______________________________________________________________________

## Dependency Graph (`services/dep_graph.py`)

The dependency graph enables O(|affected|) cascade operations instead of O(|all objects|) linear scans.

### Structure

```python
# Forward edges: what this object depends on
_deps: dict[str, set[str]]   # obj_id → {dependency_id, ...}

# Reverse edges: what depends on this object  
_rdeps: dict[str, set[str]]  # obj_id → {dependent_id, ...}
```

When creating an object, register its dependencies (e.g., a Line depends on `point_a_id` and `point_b_id`). When deleting, call `dependents_of(id)` which walks `_rdeps` via BFS to collect the full transitive closure of dependents.

### Update rules

- `register(obj_id, dep_ids)` — called by every create command after the object is added to the store
- `unregister(obj_id)` — called by every delete command; removes the object from both maps and prunes edges
- `dependents_of(obj_id) → set[str]` — returns all objects transitively dependent on `obj_id`

Dependency edges by type:

- Point → set(parent_ids): empty for an ordinary point, the two parents for an intersection point
- Line → {point_a_id, point_b_id}
- Polygon → set(point_ids)
- Ray → {origin_id}
- Vector → {origin_id} ∪ ({endpoint_id} if set)
- Circle → {center_id}
- Ball → {center_id}
- Cylinder → {base_center_id}
- Solid → set(layers) (all referenced Polygon and Point IDs)
- Tangent → {shape_id, point_id}

______________________________________________________________________

## Event Bus (`utils/events.py`)

A minimal synchronous publish-subscribe bus. Components subscribe to named events; the model fires them. This decouples model mutations from UI refreshes and avoids callback spaghetti.

```python
# usage
bus.subscribe("canvas_stale", status_bar.show_stale_indicator)
bus.subscribe("selection_changed", properties_panel.refresh)
bus.subscribe("object_deleted", cards.rebuild_lists)
bus.fire("canvas_stale")
```

### Defined events

| Event | Payload | Fired by |
| -- | -- | -- |
| `object_created` | `obj_id: str` | create command |
| `object_modified` | `obj_id: str` | modify command |
| `object_deleted` | `obj_ids: list[str]` | delete command (full cascade set) |
| `selection_changed` | `obj_id: str \| None` | project.py |
| `canvas_stale` | — | project.py on any model mutation |
| `project_loaded` | — | project.py after `load()` or `new()` |
| `history_changed` | `can_undo: bool, can_redo: bool` | command history |

Keep the bus synchronous. Async dispatch is not needed; tkinter is single-threaded and all handlers run in the main loop.

An event handler must not call `execute`, `undo`, `redo`, `new` or `load` on the project while a change is in progress. Schedule the call with `after_idle` instead.

______________________________________________________________________

## Model Design

### Common object envelope (`models/common.py`)

```python
@dataclass
class GeoObject:
    id: str
    name: str
    type: ObjectType   # Literal of the ten names: "point", "line", etc.
    alpha: float       # [0.0, 1.0]
    visibility: bool
```

Point extends GeoObject with `color`. All other types extend GeoObject with `line_color` + `fill_color`.

`GeoObject` is treated as abstract: its `__post_init__` raises `TypeError` if `type(self) is GeoObject`, so callers cannot construct a base object with an arbitrary `type` string. Every concrete subclass pins `type` to its canonical literal via `field(init=False, default="<type>")`.

### Enumerations

```python
class DirectionMode(Enum):
    AZIMUTH = "azimuth"
    ANGLE = "angle"

class DirectionUnits(Enum):
    RADIANS = "radians"
    DEGREES = "degrees"
```

In-memory: `DirectionMode.AZIMUTH`. JSON wire: `"azimuth"`. Serialization lowercases the `.value`; deserialization is case-insensitive and always re-saves canonical lowercase.

### Object specifics

| Type | Key fields |
| -- | -- |
| Point | `easting: float`, `northing: float`, `altitude: float` (default 0.0), `color: str`, `parent_ids: tuple[str, str] \| None` (default `None`; set on intersection points) |
| Line | `point_a_id`, `point_b_id`, direction + elevation metadata |
| Polygon | `point_ids: list[str]` (CCW by 2D projection), `is_convex: bool` (cached) |
| Ray | `origin_id`, direction + elevation metadata |
| Vector | `origin_id`, `length: float`, `endpoint_id: str \| None`, direction + elevation metadata |
| Circle | `center_id`, `radius: float` — 2D flat, always horizontal |
| Ball | `center_id`, `radius: float` — 3D sphere |
| Cylinder | `base_center_id`, `radius: float`, `height: float`, `axis_mode`, `axis_azimuth`, `axis_elevation`, direction metadata |
| Solid | `layers: list[str]` (ordered Polygon/Point IDs, bottom→top; ≥ 2 entries; ≤ 1 Point) |
| Tangent | `shape_id` (Circle or Ball), `shape_type`, `point_id`, direction + elevation metadata |

Direction metadata = `direction: float` (radians) + `direction_mode: DirectionMode` + `direction_units: DirectionUnits`.

### Immutability convention

Model objects are mutable dataclasses (allows in-place undo). Commands snapshot the before-state when constructed so they can restore it on `undo()`. Do not mutate model objects outside of command `do()` / `undo()`.

In particular, `Polygon.point_ids` is a plain mutable `list[str]`. It must only be modified by `ModifyPolygonVerticesCommand`; nothing else should append, remove, or reorder elements directly. The `Polygon` constructor defensively copies the supplied list (`self.point_ids = list(self.point_ids)`), so two polygons constructed from the same source list never share storage — undo snapshots and command-time mutations therefore cannot leak across polygons.

`dataclasses.replace()` caveat for command authors: `replace(some_point, easting=5.0)` works as expected, but `replace(some_point, type="other")` raises `TypeError` because every concrete subclass declares `type` as `init=False`. This is correct behaviour — `type` is a *construction-time* invariant, pinned by each subclass's `field(init=False, default=...)`. A raw `obj.type = "other"` assignment also fails: `GeoObject.__setattr__` raises `AttributeError` for `type` and `id` after construction. Prefer subclass identity (`isinstance(obj, Point)`) over `obj.type` when the difference matters in code that has to defend itself.

`Line.direction` is authoritative only for UI round-trip (preserving the user's authoring convention). The geometric direction of a `Line` segment is fully determined by `point_a_id` and `point_b_id` coordinates and must be (re)computed from them — moving either endpoint via `MovePointCommand` would otherwise leave the stored `direction` stale. The cascading-update rule (point-move-recompute via `dep_graph`) is responsible for re-recording `Line.direction` whenever an endpoint moves; `Ray`, `Vector`, and `Tangent` do not have this concern because their `direction` is a primary input, not a derived value.

`Polygon.is_convex` follows the same single-writer convention as `point_ids`: it must only be updated by the services layer (specifically `PolygonService.create()` and `ModifyPolygonVerticesCommand.do()`/`undo()`). Nothing else should write to it directly — UI code and other commands must treat it as read-only and let the services layer re-cache it after any vertex change.

______________________________________________________________________

## Geometry Services (`services/geometry.py`)

### Core operations and implementation choices

| Operation | Implementation | Notes |
| -- | -- | -- |
| Azimuth | `np.arctan2(Δe, Δn)` normalized to \[0,2π) | NumPy for float64 semantics |
| Euclidean distance | `np.hypot(Δe, Δn)` | Numerically stable |
| Point-in-polygon | `shapely.contains` | GEOS; handles edge cases |
| Polygon simplicity | `shapely.is_simple` | GEOS Bentley-Ottmann; O(n log n) |
| Polygon signed area | Shoelace via `np.dot` | Vectorized; also provides CCW sign |
| Convexity | Cross-product on consecutive triplets via `np.cross` | Vectorized over vertex array |
| 2D convex hull | `scipy.spatial.ConvexHull` on (E, N) | Returns vertex indices → hull polygon reuses existing Point IDs. Quickhull, Barber et al. 1996. |
| 3D convex hull | `scipy.spatial.ConvexHull` on (E, N, Z) | Returns triangular facets → hull stored as a Solid. Same Quickhull implementation. CudaHull (Stein et al. 2012) noted for GPU-scale future use. |
| 2D convex skull | Approximation, flagged as such; the O(n^7) exact method is not in v1.0 | Exact method: Chang & Yap 1986. **2D planar polygons only.** 3D skull: open problem, to be added. |
| Cylinder volume | `π r² h` | Exact for any axis orientation |
| Solid volume + centroid | Mirtich (1996) O(n) polyhedral mass algorithm | Layer stack → closed B-rep (polygon caps + triangulated lateral faces) → divergence theorem reduction. Cross-check: Vol = ⅓ Σₖ Ar(Γₖ)·r\_⊥ₖ (Wuttke 2021, Eq. 22). For two congruent parallel layers the volume simplifies to base_area × height (Wuttke 2021, §3.5). |
| Line-line intersection | Parametric solve with `np.linalg.solve` | Returns None for parallel |
| Line-polygon intersections | Signed distance of each vertex from the line; interpolation on edges that change side | A vertex within `EPS_DISTANCE` counts as on the line |
| Polygon-polygon intersections | Vertices within `EPS_DISTANCE` of the other boundary, plus proper edge crossings | Same tolerance rule as line-polygon. An `STRtree` limits the test to edges whose bounding boxes nearly meet |
| Ray-polygon distance | Parametric ray + shapely boundary intersection | Custom: filters t ≥ 0 |
| Point-polygon distance | `0 if shapely.contains else shapely.distance` | GEOS distance is exact |
| Polygon-polygon distance | `0 if shapely.intersects else shapely.distance` | GEOS distance |
| Tangent direction | `(atan2(Δe, Δn) + π/2) mod 2π` | Custom per spec formula |
| Vector endpoint | `(origin_e + L·sin(az)·cos(el), origin_n + L·cos(az)·cos(el), origin_z + L·sin(el))` | sin/cos swap is the azimuth convention; do not change |
| Three-point azimuth/elevation (angle at vertex B) | azimuth `= normalize_2π(atan2(C−B) − atan2(A−B))` on (E,N); elevation `= elev(B→C) − elev(B→A)` | Custom; ordered triple A,B,C, so `ABC ≠ CBA`. Azimuth ignores altitude; arms are B→A and B→C |

### Shapely integration pattern

Convert geometry to shapely objects only at the service boundary; keep models as plain dataclasses everywhere else. Create shapely geometries from the project's in-memory coordinates rather than from cached objects to avoid stale wrappers.

```python
# services/geometry.py pattern — create on demand, discard after use
def polygon_contains_point(pg: Polygon, pt: Point, points: dict[str, Point]) -> bool:
    coords = [(points[pid].easting, points[pid].northing) for pid in pg.point_ids]
    return shapely.contains(shapely.Polygon(coords), shapely.Point(pt.easting, pt.northing))
```

______________________________________________________________________

## Validation (`services/validation.py`)

| Rule | Method | Threshold |
| -- | -- | -- |
| Tangent point on circle | `abs(dist(pt, center) - radius) < EPS_DISTANCE` | `1e-6` m |
| Ball tangent point on sphere | `abs(distance_3d(pt, center) - radius) < EPS_DISTANCE` | `1e-6` m |
| Ball tangent perpendicular to radius | `abs(np.dot(dir_unit, rad_unit)) < EPS_ANGLE` | `1e-9` rad |
| Lines parallel | `abs(np.cross(d1, d2)) < EPS_ANGLE` | `1e-9` rad |
| Polygon area | `abs(signed_area) >= EPS_AREA` | `1e-9` m² |
| Polygon thickness | `2 * abs(signed_area) / bbox_diagonal >= EPS_DISTANCE` | `1e-6` m |
| Polygon simple | `shapely.is_simple(shapely.Polygon(coords))` | GEOS |
| Parametric clipping | segment `t ∈ [EPS_PARAM, 1 - EPS_PARAM]` | `1e-9` |
| Cylinder axis elevation | `axis_elevation > 0` (0 = degenerate flat disk, rejected) | strict |

All tolerance constants are imported from `utils/constants.py`; no bare literals in service code.

______________________________________________________________________

## Canvas Design (`canvas/`)

### Three-tab architecture

The center column hosts a `CanvasTabController` (`ui/canvas_tabs.py`, a `ttk.Notebook` subclass) that owns three independent canvas views. Each view has its own `matplotlib.figure.Figure`, `FigureCanvasTkAgg`, and `NavigationToolbar2Tk`. Only the active tab renders; inactive tabs are marked stale and redraw on activation.

| Tab | Class | Axes type | Blit support |
| -- | -- | -- | -- |
| 2D flat | `CanvasView` | `matplotlib.axes.Axes` | Yes — full blit strategy |
| 3D | `CanvasView3D` | `mpl_toolkits.mplot3d.Axes3D` | No — full redraw always |
| Slice | `CanvasViewSlice` | `matplotlib.axes.Axes` | Yes — same blit path as 2D |

`CanvasTabController` is the only EventBus subscriber for the views. A view takes no bus: the controller calls `mark_stale()` on `canvas_stale`, `blit_selection()` on `selection_changed` and `show_new_project()` on `project_loaded`, and `redraw_if_stale()` when a tab is activated. Only the 2D tab exists so far. With three tabs, the controller marks all of them stale and forwards selection to the active one.

### Render-on-demand with blitting (2D flat and Slice tabs)

The full redraw path and the selection-highlight path are distinct. The 2D tab implements both; the Slice tab is to follow them.

**Full redraw** (trigger: view creation, Refresh button, pan/zoom, fit, project load, window resize, tab activation when stale):

1. Build the `RenderInstruction` lists for the scene and the highlight, and their artists, from `services/render.py`. If this fails, the old picture and the stale mark stay. If a later step fails, the picture is marked stale.
2. Remove the old artists but keep the view: `ax.clear()` would reset the limits and undo the pan or zoom that triggered the redraw. After a project load, on a fit, or if the previous picture was empty, fit the view to the scene, because UTM coordinates lie far outside the default limits.
3. Add an artist for each scene instruction. Hidden objects have none; `alpha` and colors are in the style.
4. Set the axes limits from the view and the window shape, and cut lines and rays off just outside the axes.
5. `canvas.draw()` — render the scene.
6. Save the background buffer: `canvas.copy_from_bbox(fig.bbox)`. The edges of `ax.bbox` are not whole pixels, so saving only that area leaves traces of an old highlight on the border.
7. Add the highlight artists, if any, to the axes, draw them and blit the area around them. Step 5 already put the rest of the figure on the screen. They stay on the axes, not `animated`, until the next selection change or full redraw.
8. Clear the stale indicator.

A pan, zoom or resize discards the background buffer and waits until the view has been still for 150 ms before the full redraw. Until then matplotlib shows the old scene at the new position. A selection change in that window does steps 4 to 7 at once with the old scene, and the full redraw still follows.

**Selection-highlight update only** (trigger: selection changes):

1. `canvas.restore_region(bg)` — restore the saved background.
2. Replace the previous highlight artists on the axes with those of `build_2d_highlight()` (2D tab) and draw them. Pass it the objects as they were at the last full redraw, so that on a stale canvas the highlight still matches the drawn scene.
3. `canvas.blit(box)` — push only the changed area to the screen: the box around the previous and the new highlight. If the two are far apart, each box is pushed on its own. Above 80% of the figure, `canvas.blit()` pushes all of it instead, because without a box Tk copies the pixels instead of blending them, which takes less time for an area that large.
4. No other object is recomputed or redrawn.

The highlight artists must stay on the axes because TkAgg calls `draw_idle()` after its resize handlers. That draw would otherwise erase the highlight.

Each box must hold every pixel of its highlight, or traces of it stay on the screen. It therefore allows for the stroke width and antialiasing. Mitered corners can reach any distance beyond a vertex, so the styles in `services/render.py` give polygon outlines round corners.

The target is under 10 ms at the 95th percentile (p95). The cost depends on the size of the canvas and of the changed area, not on the number of objects. Milliseconds until the highlight is on the screen, for 2000 selection changes among 500 objects, measured under `xvfb-run` with `python -m scripts.benchmark_selection 500 --repeats 2000 --geometry SIZE`, where `SIZE` is `1200x900`, `1920x1080` and `2560x1440` (timings vary between runs):

| Canvas | Selection change | Mean | Std. dev. | Median | p95 | Worst of 100 |
| -- | -- | -- | -- | -- | -- | -- |
| 1200x850 | points and circles | 1.6 | 0.3 | 1.6 | 2.2 | 2.5 |
| 1200x850 | from or to a line | 3.3 | 0.9 | 3.3 | 4.6 | 5.0 |
| 1200x850 | all | 2.4 | 1.1 | 2.0 | 4.4 | 4.9 |
| 1920x1030 | points and circles | 2.5 | 0.4 | 2.5 | 3.3 | 3.7 |
| 1920x1030 | from or to a line | 5.9 | 1.9 | 6.0 | 8.9 | 9.9 |
| 1920x1030 | all | 4.1 | 2.1 | 3.0 | 8.4 | 9.3 |
| 2560x1390 | points and circles | 4.0 | 0.6 | 3.9 | 5.2 | 5.7 |
| 2560x1390 | from or to a line | 10.5 | 3.4 | 10.5 | 15.6 | 16.6 |
| 2560x1390 | all | 7.0 | 4.0 | 4.9 | 15.2 | 16.2 |

"Worst of 100" is the median of the worst times of groups of about 100 changes, so that a rare interruption by another program does not count. Single changes took longer: up to 14 ms at 1920x1030 and 20 ms at 2560x1390.

At p95 the target is missed only on very large canvases, for a highlight that spans most of the canvas: a diagonal line, or a polygon or circle that fills the view. This is an accepted limit.

### 3D tab rendering (`canvas/canvas_view_3d.py`)

`CanvasView3D` uses `Axes3D` and cannot use blitting (`Axes3D` does not implement `copy_from_bbox`). Both full redraws and selection changes trigger `canvas.draw()`. Default view: elevation 30°, azimuth 225°; preserved across redraws. Per-object rendering: Points → `ax.scatter`, line objects → `ax.plot([e1,e2],[n1,n2],[z1,z2])`, polygons → `Poly3DCollection`, vectors → `ax.quiver`, circles/tangents → parametric horizontal ring at center altitude. Axes labeled `Easting (m)`, `Northing (m)`, `Altitude (m)`.

### Slice tab controls (`ui/slice_controls.py`)

`SliceControlsFrame` is a `ttk.Frame` docked above the slice canvas. It exposes:

- **Plane mode** radio group: `Horizontal (Z=c)` / `Easting (E=c)` / `Northing (N=c)` / `Custom (aE+bN+cZ=d)`
- **Offset** numeric entry (the constant `c` or `d`) + slider auto-ranged to scene extents along that axis
- **Thickness** numeric entry (metres; default 0 = exact plane). Positive values include objects within ±thickness of the plane.
- **Apply** button — builds a `SlicePlane` and calls `CanvasViewSlice.apply_plane(plane)` via a callback wired by `CanvasTabController`. `SliceControlsFrame` holds no reference to `CanvasViewSlice`; the wiring is entirely in `canvas_tabs.py`.

`SlicePlane` (in `models/slice_plane.py`) is a plain dataclass, not a `GeoObject`. It is ephemeral — never persisted.

### Render instructions (`services/render.py`)

`render.py` translates model objects into `RenderInstruction` dataclasses. No matplotlib or tkinter imports — pure data transformation, fully testable without a display.

```python
@dataclass(frozen=True, eq=False)
class RenderInstruction:
    kind: RenderKind        # "point", "line", "ray", "segment", "arrow", "polygon", "arc"
    coords: np.ndarray      # float64, shape (N, 2), (easting, northing)
    style: dict[str, Any]   # matplotlib artist kwargs
    obj_id: str
    highlight: bool = False
```

`build_2d_instructions(objects, points, selected_id)` describes the visible objects and then the selection highlight; `build_2d_highlight(objects, points, selected_id)` describes only the highlight, for blitting. `docs/implementation-design.md` §5.6 lists the kinds and what each object type becomes. A 3D builder (#62) and a slice builder (#63), which will consume the output of `services/slice.py`, are planned.

`services/slice.py` handles the plane geometry: `SliceGeometry` dataclass, `point_on_plane()`, `segment_plane_intersection()`, `slice_objects()`. No matplotlib or tkinter imports.

### Click interaction state machine (`canvas/interaction.py`)

Not written yet (#21).

```text
IDLE
  ↓ user selects "Create Point" in click mode
AWAITING_1  (expecting first canvas click)
  ↓ click
IDLE + emit point coordinates

IDLE
  ↓ user selects "Create Line/Vector/Circle" in click mode
AWAITING_1
  ↓ click → store origin
AWAITING_2
  ↓ click → emit (origin, target)
IDLE

IDLE
  ↓ user selects "Create Polygon" in click mode
AWAITING_N  (collecting clicks until user double-clicks or presses Enter)
  ↓ double-click or Enter → emit vertex list
IDLE
```

The state machine is owned by `canvas_view.py`. On state transitions it updates cursor shape and a status-bar hint. The `ESC` key always returns to `IDLE` and discards the partial input.

______________________________________________________________________

## Undo/Redo (`services/commands.py`)

### Command protocol

```python
class Command(Protocol):
    def do(self) -> None: ...
    def undo(self) -> None: ...
    description: str   # shown in Edit menu tooltip
    is_applied: bool   # True while the change is in the store
```

Each command captures the full before/after state it needs. Cascading deletes are a single `CascadeDeleteCommand` that stores the snapshot of every removed object and re-inserts them all on `undo()`.

### History ring buffer

```python
class CommandHistory:
    _undo: deque[Command]   # maxlen=100
    _redo: list[Command]
```

A command changes the store completely, sets `is_applied`, and only then fires its events. The history follows `is_applied`, so a change stays undoable even if an event handler raises.

Pushing a new command while `_redo` is non-empty discards the redo stack. When the buffer is full, the oldest command is silently dropped (becomes permanent). The history is not persisted; `project_loaded` clears it.

### Commands that must be undoable

- `CreateObjectCommand` (any type, any input mode)
- `DeleteObjectCommand` (wraps full cascade as a unit; undo restores all removed objects)
- `ModifyObjectCommand` (name, color, alpha, visibility, direction settings; rejects `easting`, `northing` and `altitude`, which belong to `MovePointCommand`, and reference fields such as `parent_ids`)
- `MovePointCommand` (easting/northing/altitude change + snapshot of all recomputed dependent values; raises `IntersectionLostError` unless `detach=True`)
- `ModifyPolygonVerticesCommand` (vertex list change + cached `is_convex` + recomputed dependents; same `detach` option; rejects a dependency cycle)
- `BulkImportCommand` (point text import, polygon file import — entire batch is one command)

`services/recompute.py` does the recomputation for both geometry-changing commands. The services never prompt: the UI catches `IntersectionLostError`, asks the user, then repeats the command with `detach=True` or creates a new point. The rules are in `spec/MVP.md` §Point → Intersection Points and Their Parents.

______________________________________________________________________

## Project (`project.py`)

`Project` is the central coordinator:

```python
class Project:
    objects: dict[str, GeoObject]    # id → object (read-only property)
    metadata: ProjectMetadata        # title, created, last_modified, description (read-only property)
    selection: str | None            # read-only property; set by select()
    history: CommandHistory
    dep_graph: DependencyGraph
    id_factory: IDFactory
    bus: EventBus
    is_dirty: bool

    def execute(self, cmd: Command) -> None: ...   # push to history + mark dirty + canvas stale
    def undo(self) -> Command | None: ...
    def redo(self) -> Command | None: ...
    def select(self, obj_id: str | None) -> None: ...
    def get_objects_of_type(self, type_name: ObjectType) -> list[GeoObject]: ...
    def next_id(self, prefix: str) -> str: ...
    def new(self) -> None: ...
    def load(self, raw: dict[str, Any]) -> list[str]: ...   # returns warnings
    def save(self) -> dict[str, Any]: ...                    # writes no file
```

`Project` depends on `services/`, `persistence/`, `models/` and `utils/`. It does not import `tkinter` or `matplotlib`.

______________________________________________________________________

## Persistence (`persistence/`)

### Serializer (`persistence/serializer.py`)

- `save(data: ProjectData) -> dict` — returns the JSON-serializable dict
- `load(raw: dict) -> ProjectData` — validates version and references, rebuilds objects

`ProjectData` is a plain record of the objects, the metadata and any unknown content to write back. The serializer never imports `Project`, because `project.py` imports the serializer. `Project.load()` fills the store and the dependency graph from the record, reseeds the ID counters, clears the history and fires `project_loaded`. Reading and writing files is the caller's job.

Version policy:

- **Same major, same-or-lower minor** → load directly.
- **Same major, higher minor** → load with warning; re-save keeps the file's version.
- **Different major** → reject with clear error.
- **Missing or malformed version field** → reject.

Unknown keys of the document, the metadata and the objects, and objects of unknown types, are written back on re-save.

### ID allocation (`utils/id_factory.py`)

- Per-type counters: `{type_prefix: int}` (e.g. `"pt": 3` means next ID is `pt_004`)
- `next_id(type_prefix) → str` — atomically increments and returns the formatted ID
- An ID has at most 18 digits
- `reseed(ids: list[str])` — on project load, finds the max `N` per type and sets counters above it

______________________________________________________________________

## UI Architecture (`ui/`)

### Main window (`ui/main_window.py`)

Three columns in a `tk.PanedWindow` (`ttk.PanedWindow` has no minimum pane size). The side columns are `SidePanel` widgets (`ui/side_panel.py`) that collapse to 40 px. Of the diagram below, the columns, the 2D tab and the status bar exist; the panel contents and the other tabs do not. The menubar and the toolbar sit above the columns:

```text
┌──────────────┬─────────────────────────┬──────────────┐
│  Left panel  │  [2D] [3D] [Slice]      │ Right panel  │
│  (280px)     │  ─────────────────────  │  (320px)     │
│              │  CanvasTabController    │              │
│  Cards:      │  (active tab's Figure   │  Properties  │
│  • Create    │   + NavigationToolbar)  │  panel for   │
│  • Import    │                         │  selection   │
│  • Calculate │  Slice tab also has     │              │
│  • Measure   │  SliceControlsFrame     │              │
│              │  above the canvas       │              │
└──────────────┴─────────────────────────┴──────────────┘
│  Status bar: title | dirty | cursor (E, N[, Z]) | stale     │
└──────────────────────────────────────────────────────────────┘
```

### Dialog pattern

All 10 object-type dialogs share a common `ObjectFormDialog` base that provides:

- `Name` entry (full width, row 0)
- Color + alpha row(s) — Point gets one color picker; all others get `line_color` + `fill_color`
- Validation loop: validate-on-keystroke, inline error labels, Submit disabled until valid
- Edit mode: prefill all fields from the existing object

Dialogs are modal (`grab_set()`) and live in `ui/dialogs.py`. The same class handles create and edit (the caller passes an existing object or `None`).

### Reusable reference-point subcomponent

`ui/cards.py` contains `ReferencePointWidget(ttk.Frame)`: a checkbox labeled "Use reference point" + a combobox. When the checkbox is unchecked the combobox is disabled. Used in:

- Point text import dialog
- Polygon file import dialog
- Polygon `Enter Vertices` tab

This is the single source of truth; do not duplicate the logic.

______________________________________________________________________

## Deployment

### Requirements files

`requirements.txt`:

```text
numpy>=2.0
matplotlib>=3.8
shapely>=2.0
scipy>=1.13
```

`requirements-dev.in` adds the development tools. `requirements-dev.txt` is compiled from it and pins the exact version of every package.

### Packaging

```toml
[project]
name = "geosketch"
requires-python = ">=3.14"
dependencies = ["numpy>=2.0", "matplotlib>=3.8", "shapely>=2.0", "scipy>=1.13"]
```

For standalone executables: `briefcase` (cross-platform, PyPI-compatible) preferred over `pyinstaller` because it integrates with `pyproject.toml` and handles the tkinter/matplotlib dependency bundle cleanly.

______________________________________________________________________

## Rationale for Key Choices

**Why `scipy` for convex hull and not `shapely`?**\
`shapely.convex_hull` returns a new geometry with new coordinates; to build the GeoSketch hull Polygon we need to map those coordinates back to existing Point IDs (or create new Point objects and reference them). `scipy.spatial.ConvexHull` returns indices into the original array directly — the hull Polygon is `[point_ids[i] for i in hull.vertices]` in one step, with no coordinate-matching roundtrip.

**Why a render-instruction intermediary (`services/render.py`)?**\
Separating geometry-to-instruction translation from instruction-to-matplotlib rendering makes the geometry engine testable without a display, allows swapping the rendering backend in the future, and keeps `services/` free of matplotlib imports.

**Why a synchronous event bus rather than direct callbacks?**\
Direct callbacks couple publishers to subscriber interfaces. With the bus, `project.py` fires `"canvas_stale"` without knowing that `CanvasTabController` or a status bar subscribes. This lets UI components be added, removed, or replaced without touching the model layer.

**Why `dep_graph.py` as a separate module?**\
Cascading delete and the recompute after a point move or a polygon vertex edit need the same reverse-reference traversal. Centralizing it avoids duplicating the graph walk in the delete command and the two geometry-editing commands, and makes it straightforward to unit-test the traversal independently.

______________________________________________________________________

## Next Steps

The package structure, entry point, CI gate, models, `project.py`, `persistence/`, the geometry, validation, dependency-graph and command services, the 2D builders of `services/render.py`, the 2D canvas and the main window with its menubar, shortcuts, toolbar and status bar are in place. Active work proceeds in this order:

1. Complete `services/geometry.py` — remaining: the convex skull (#111), and Solid measures for unequal layers and 3D hull Solids (#113).
2. Implement `services/slice.py` with tests, then the 3D and slice builders of `services/render.py` (#62, #63).
3. Add click capture (#21).
4. Add cards, dialogs and the properties panel for all 10 object types per the wireframe.
5. Implement CanvasView3D and CanvasViewSlice, and add their tabs (#62 to #65).
