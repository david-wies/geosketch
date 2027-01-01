# GeoSketch — Implementation Design Document

**Version**: 2.0
**Date**: 2026-06-01
**Author**: Architecture pass for the 10-type, 3D-capable spec

______________________________________________________________________

## Preamble

This document supersedes and refines `docs/geo-sketch-design.md`. It is reconciled with the current `spec/MVP.md` (v1.1, which added Ball, Cylinder, Solid, altitude on Point, elevation on Line/Ray/Vector, and the `shape_id`+`shape_type` Tangent binding) and with `spec/design/geometry-app-ui-ux.md` (v1.1, 2026-05-31).

The existing GitHub issue backlog (#12–#44) was written against the old **7-type, 2D-only** model. Every open issue that touches models, services, persistence, or UI must be re-scoped against this document. The most material delta is:

- Issues #10, #13, #17, #26–#34, #37–#39 assumed 7 types. They now cover **10 types**: Point, Line, Polygon, Ray, Vector, Circle, Ball, Cylinder, Solid, Tangent.
- `distance()` (#13) was 2D; it is now 3D.
- `vector_endpoint()` (#13) was 2D; it now carries elevation.
- `Tangent.circle_id` becomes `Tangent.shape_id` + `Tangent.shape_type` — touching models (#10), serializer (#17), dep-graph (#15), and validation (#16). The model has no `circle_id`; the loader still maps the key in older files (§7.2).
- Three new model files must be created: `ball.py`, `cylinder.py`, `solid.py`.
- Two new service files must be created: `services/slice.py`, `models/slice_plane.py`.
- `ui/canvas_tabs.py` and `ui/slice_controls.py` are net-new.

______________________________________________________________________

## 1. Tolerance Constants

File: `geometry/utils/constants.py`

All floating-point comparisons use named constants from this module. No service or model file may use a bare numeric literal for a tolerance.

| Constant | Value | Unit | Use |
| -- | -- | -- | -- |
| `EPS_DISTANCE` | `1e-6` | m | Point-on-circle, segment-coincident, polygon-touch, polygon thickness |
| `EPS_ANGLE` | `1e-9` | rad | Parallelism (cross-product zero test), convexity |
| `EPS_AREA` | `1e-9` | m² | Smallest polygon area |
| `EPS_VOLUME` | `1e-9` | m³ | Solid degeneracy: `\|volume\| < EPS_VOLUME` rejects (3D analog of `EPS_AREA`) |
| `EPS_PARAM` | `1e-9` | dimensionless | Parametric `t` clipping on segment intersection |
| `EPS_ALTITUDE` | `1e-6` | m | Slice-plane membership: `\|aE+bN+cZ−d\| ≤ EPS_ALTITUDE + slab_thickness` when normal is unit-length |

**Delta from current**: `EPS_ALTITUDE` and `EPS_VOLUME` are both new. Add them to `__all__`. The four existing constants are correct.

`EPS_VOLUME` is the 3D counterpart of `EPS_AREA`: just as a polygon with `|signed_area| < EPS_AREA` is degenerate (zero extent in 2D), a Solid with `|volume| < EPS_VOLUME` is degenerate (zero extent in 3D — e.g. a coplanar-layer Solid). Ball and Cylinder are gated on their radius and height instead. It is the floor for the "is this volume effectively zero?" test that the coplanar-hull fallback and the volume measurements rely on; without it those paths would have to compare against a bare `0.0` or an inline literal, which the no-bare-literals rule forbids.

______________________________________________________________________

## 2. Object Identity & ID Prefixes

The `IDFactory` in `geometry/utils/id_factory.py` creates these IDs, with at most 18 digits. The full prefix table:

| Object type | ID prefix | Example |
| -- | -- | -- |
| Point | `pt` | `pt_001` |
| Line | `ln` | `ln_001` |
| Polygon | `pg` | `pg_001` |
| Ray | `ry` | `ry_001` |
| Vector | `vc` | `vc_001` |
| Circle | `ci` | `ci_001` |
| Ball | `ba` | `ba_001` |
| Cylinder | `cy` | `cy_001` |
| Solid | `so` | `so_001` |
| Tangent | `tg` | `tg_001` |

`Project.load()` calls `reseed()` with all loaded IDs, including those of objects with an unknown type (§6).

______________________________________________________________________

## 3. Models Package (`geometry/models/`)

### 3.1 Ten-type model matrix

| Type | Base class | Key type-specific fields | `type` literal | Has `fill_color` rendered |
| -- | -- | -- | -- | -- |
| Point | `GeoObject` | `easting`, `northing`, `color`, `altitude`, `parent_ids` | `"point"` | N/A (single `color`) |
| Line | `ElevatedObject` | `point_a_id`, `point_b_id`, `line_color`, `fill_color` | `"line"` | No |
| Polygon | `GeoObject` | `point_ids`, `is_convex`, `line_color`, `fill_color` | `"polygon"` | Yes |
| Ray | `ElevatedObject` | `origin_id`, `line_color`, `fill_color` | `"ray"` | No |
| Vector | `ElevatedObject` | `origin_id`, `length`, `endpoint_id`, `line_color`, `fill_color` | `"vector"` | No |
| Circle | `GeoObject` | `center_id`, `radius`, `line_color`, `fill_color` | `"circle"` | Yes |
| Ball | `GeoObject` | `center_id`, `radius`, `line_color`, `fill_color` | `"ball"` | Yes |
| Cylinder | `GeoObject` | `base_center_id`, `radius`, `height`, `axis_mode`, `axis_azimuth`, `axis_elevation`, `direction_mode`, `direction_units`, `line_color`, `fill_color` | `"cylinder"` | Yes |
| Solid | `GeoObject` | `layers`, `line_color`, `fill_color` | `"solid"` | Yes |
| Tangent | `ElevatedObject` | `shape_id`, `shape_type`, `point_id`, `line_color`, `fill_color` | `"tangent"` | No |

### 3.2 `geometry/models/common.py`

**Δ from current**: rename `DirectedObject` → `ElevatedObject` and give it an `elevation` field. The project is pre-release, so this is a hard rename with **no alias** — every reference (`models/__init__.py`, `line.py`, `ray.py`, `vector.py`, `tangent.py`, `services/geometry.py`) moves to the new name in the same change and `DirectedObject` disappears entirely.

Rationale: the spec gives Line, Ray, Vector, **and** Tangent an `elevation: float` in `[-π/2, π/2]` (Tangent needs it for Ball tangents). Those four are exactly the current subclasses of the shared direction-bearing base, so `elevation` belongs on that base — a rename plus one field, not a class split. `Cylinder` is deliberately **not** an `ElevatedObject`: it stores `axis_azimuth`/`axis_elevation` as its own named geometry parameters rather than the generic `direction`/`elevation` of a directed line. Ball and Circle have no direction at all.

`elevation` is a **required, defaultless** field, matching the existing convention in which every concrete model receives all of its envelope and geometry fields explicitly (the only defaulted field on any model is the `init=False` `type` literal). It sits next to `direction` so the two angles stay together; because no field after it carries a default, dataclass field-ordering is satisfied with no special handling. The "default 0.0" for a horizontal object lives at the boundaries — the UI form pre-fills `0.0` and the loader injects `0.0` when JSON omits it (§7) — not in the dataclass.

```python
@dataclass
class ElevatedObject(GeoObject):
    """Abstract base for direction-bearing objects that also carry a vertical angle.

    Fields
    ------
    direction : float
        Horizontal bearing in radians (internal storage).
    elevation : float
        Angle above the horizontal plane in radians, range [-π/2, π/2];
        0.0 = horizontal. Required at construction (forms/loader supply 0.0).
    direction_mode : DirectionMode
    direction_units : DirectionUnits
        Applies to both ``direction`` and ``elevation`` display.
    """
    direction: float
    elevation: float
    direction_mode: DirectionMode
    direction_units: DirectionUnits

    def __post_init__(self) -> None:
        super().__post_init__()
        if type(self) is ElevatedObject:
            raise TypeError(
                "ElevatedObject is abstract; use Line, Ray, Vector, or Tangent."
            )
```

The `GeoObject.__post_init__` guard message must be updated to reference the 10 concrete types.

`common.py` also defines `ObjectType`, the `Literal` of the ten `type` names in §3.1, and annotates `GeoObject.type` with it. Pyright then rejects a misspelt name in an assignment, an argument, a comparison or a simple `match` pattern. It misses some inline `in` collections and nested or-patterns, so annotate a collection of names with `ObjectType`, and test each name of an or-pattern.

### 3.3 `geometry/models/point.py`

```python
@dataclass
class Point(GeoObject):
    easting: float
    northing: float
    color: str
    altitude: float = 0.0
    parent_ids: tuple[str, str] | None = None
    type: ObjectType = field(init=False, default="point")
```

`altitude` *defaults to 0.0 when absent or null in the JSON*. The serializer always writes it.

`parent_ids` is `None` for an ordinary point. On an intersection point it holds two different IDs, each starting with `ln_` or `pg_`, in no meaningful order; `__post_init__` stores a tuple. It raises `ValueError` for a wrong count, a repeated ID or a wrong prefix, and `TypeError` if the value is not iterable. Its behaviour is specified in `spec/MVP.md` §Point → Intersection Points and Their Parents.

### 3.4 `geometry/models/line.py`

**Δ from current**: change the base class from `DirectedObject` to `ElevatedObject`. `elevation` is inherited, so no field is added to `Line` itself; every `Line(...)` call site now passes `elevation` explicitly (forms supply `0.0` for a horizontal line).

No other changes. `fill_color` remains stored-but-not-rendered.

### 3.5 `geometry/models/ray.py`

Same delta as Line: replace `DirectedObject` with `ElevatedObject`. No new fields in `Ray` itself.

### 3.6 `geometry/models/vector.py`

Same delta. The endpoint formula changes: the 2D `vector_endpoint()` signature in geometry.py will be extended to 3D (see §5.1). The model stores `length`, `endpoint_id`, and the inherited `elevation` from `ElevatedObject`.

### 3.7 `geometry/models/tangent.py`

**Delta from current**: This is the most invasive model change.

- Replace `DirectedObject` with `ElevatedObject` (elevation field inherited).
- Replace `circle_id: str` with `shape_id: str` and `shape_type: str`.
- `elevation` is `0.0` for Circle tangents and user-supplied for Ball tangents.

```python
@dataclass
class Tangent(ElevatedObject):
    """Tangent to a Circle or Ball at a point on its surface.

    Fields
    ------
    shape_id : str
        ID of the target Circle or Ball.
    shape_type : str
        ``"circle"`` or ``"ball"``. Identifies which object ``shape_id`` refers to.
    point_id : str
        ID of the surface point.
    line_color : str
    fill_color : str
        Stored; not rendered.
    """
    shape_id: str
    shape_type: str
    point_id: str
    line_color: str
    fill_color: str
    type: ObjectType = field(init=False, default="tangent")
```

**`shape_type` drives dispatch**: services and validation pick the Circle-tangent vs Ball-tangent path on `shape_type` — `"circle"` → 2D horizontal tangent (`elevation = 0.0`); `"ball"` → 3D tangent perpendicular to the sphere radius (user-supplied `elevation`). The dep-graph edge is `Tangent → {shape_id, point_id}` for both. The persistence layer **must** map a legacy `circle_id` key to `shape_id = circle_id, shape_type = "circle"` for backward compatibility — see the JSON migration note in `spec/MVP.md §9 (Tangent)` and the comment in `geometry/models/tangent.py`.

### 3.8 `geometry/models/polygon.py`

No changes. Polygon is unchanged by the 3D expansion. Its vertices carry 3D altitude via their Point references; the polygon's 2D geometry calculations use only `(easting, northing)`.

### 3.9 `geometry/models/circle.py`

No changes. Circle is always a horizontal 2D disk; it renders at `center.altitude` in the 3D view.

### 3.10 `geometry/models/ball.py` (NEW)

```python
@dataclass
class Ball(GeoObject):
    """A 3D sphere defined by a center Point and radius.

    Fields
    ------
    center_id : str
        ID of the Point at the geometric center of the sphere.
    radius : float
        Radius in metres; must be > 0.
    line_color : str
        Wireframe/stroke color.
    fill_color : str
        Interior fill color (rendered in 3D and Slice views; projected circle in 2D flat).
    """
    center_id: str
    radius: float
    line_color: str
    fill_color: str
    type: ObjectType = field(init=False, default="ball")
```

### 3.11 `geometry/models/cylinder.py` (NEW)

```python
@dataclass
class Cylinder(GeoObject):
    """A 3D cylinder defined by a base-center Point, radius, height, and axis orientation.

    ``axis_mode`` controls whether the axis is vertical (axis points straight up,
    azimuth and elevation are forced to 0 and π/2 respectively) or inclined
    (azimuth and elevation are user-supplied).

    Fields
    ------
    base_center_id : str
        ID of the Point at the center of the base circular face.
    radius : float
        Radius in metres; must be > 0.
    height : float
        Length of the cylinder along its axis in metres; must be > 0.
    axis_mode : str
        ``"vertical"`` or ``"inclined"``.
    axis_azimuth : float
        Horizontal bearing of the axis in radians (stored even when vertical, as 0.0).
    axis_elevation : float
        Angle of the axis above the horizontal plane in radians; range ``(0, π/2]``.
        π/2 = vertical. Must be > 0 (0 = flat disk, rejected by validation).
    direction_mode : DirectionMode
        Controls display of ``axis_azimuth``.
    direction_units : DirectionUnits
        Controls display of both ``axis_azimuth`` and ``axis_elevation``.
    line_color : str
    fill_color : str
    """
    base_center_id: str
    radius: float
    height: float
    axis_mode: str
    axis_azimuth: float
    axis_elevation: float
    direction_mode: DirectionMode
    direction_units: DirectionUnits
    line_color: str
    fill_color: str
    type: ObjectType = field(init=False, default="cylinder")
```

Note: `Cylinder` intentionally does **not** extend `ElevatedObject`. Its `axis_azimuth`/`axis_elevation` are geometry parameters with their own names, not the generic `direction`/`elevation` of a directed line. Using `ElevatedObject` would add an unwanted `direction` field and confuse serialization.

### 3.12 `geometry/models/solid.py` (NEW)

```python
@dataclass
class Solid(GeoObject):
    """A 3D solid defined by an ordered stack of cross-section layers.

    Each layer is a Polygon ID or a Point ID (apex/nadir). Layers are ordered
    bottom-to-top by user declaration — not derived from altitude. The closed
    shell is formed by connecting adjacent layers; the volume is computed by
    the Mirtich (1996) polyhedral mass algorithm.

    Fields
    ------
    layers : list[str]
        Ordered references to existing Polygon or Point IDs. At least 2 entries.
        At most one entry may be a Point ID; it must be first or last.
    line_color : str
        Edge/stroke color.
    fill_color : str
        Face fill color (fills the 2D footprint; also rendered in 3D and Slice views).
    """
    layers: list[str]
    line_color: str
    fill_color: str
    type: ObjectType = field(init=False, default="solid")

    def __post_init__(self) -> None:
        super().__post_init__()
        self.layers = list(self.layers)   # defensive copy, same pattern as Polygon.point_ids
```

### 3.13 `geometry/models/slice_plane.py` (NEW)

`SlicePlane` is **not** a `GeoObject`. It is ephemeral UI state and is never persisted.

```python
@dataclass
class SlicePlane:
    """Cutting plane definition for the Slice view tab.

    The plane equation is ``a·E + b·N + c·Z = d`` where the coefficients
    (a, b, c) form a unit normal vector for the three axis-aligned presets.
    For Custom mode the UI must normalize before constructing this object
    (see ``EPS_ALTITUDE`` contract in ``spec/MVP.md``).

    Fields
    ------
    mode : str
        One of ``"horizontal"``, ``"easting"``, ``"northing"``, ``"custom"``.
    a : float
        Coefficient of Easting in the plane equation.
    b : float
        Coefficient of Northing.
    c : float
        Coefficient of Altitude.
    d : float
        Right-hand-side constant.
    thickness : float
        Half-thickness of the slab in metres (default 0 = exact plane).
        Points within ±``thickness`` of the plane are included.
        Inclusion test: ``|a·E + b·N + c·Z - d| ≤ EPS_ALTITUDE + thickness``.

    Preset encodings
    ----------------
    Horizontal Z=v  →  a=0, b=0, c=1, d=v
    Easting E=v     →  a=1, b=0, c=0, d=v
    Northing N=v    →  a=0, b=1, c=0, d=v
    Custom          →  UI normalizes so sqrt(a²+b²+c²)=1, then d is offset.
    """
    mode: str
    a: float
    b: float
    c: float
    d: float
    thickness: float = field(default=0.0)
```

### 3.14 `geometry/models/__init__.py`

**Δ from current**: add Ball, Cylinder, Solid, SlicePlane to imports and `__all__`. Update the `GeoObject.__post_init__` docstring reference. Export `ElevatedObject` (replaces `DirectedObject` outright — no alias; `DirectedObject` is gone).

```python
from geometry.models.ball import Ball
from geometry.models.cylinder import Cylinder
from geometry.models.solid import Solid
from geometry.models.slice_plane import SlicePlane
# ... existing imports ...

__all__ = [
    "GeoObject", "ElevatedObject", "ObjectType",
    "DirectionMode", "DirectionUnits",
    "Point", "Line", "Polygon", "Ray", "Vector",
    "Circle", "Ball", "Cylinder", "Solid", "Tangent",
    "SlicePlane",
]
```

______________________________________________________________________

## 4. Utils Package (`geometry/utils/`)

### 4.1 `geometry/utils/constants.py`

Add `EPS_ALTITUDE = 1e-6` and `EPS_VOLUME = 1e-9`, plus their `__all__` entries. No other changes.

### 4.2 `geometry/utils/angles.py`

No changes. All existing functions are correct. New callers that handle `elevation` use the same `to_radians()` / `to_degrees()` helpers — elevation is just another angle.

### 4.3 `geometry/utils/id_factory.py`

The new prefixes (`ba`, `cy`, `so`) work automatically. The module also provides `parse_id(raw) -> tuple[str, int]`, which `reseed()` and the serializer use. It rejects an ID with more than 18 digits.

### 4.4 `geometry/utils/events.py`

No changes. The seven event constants cover all new functionality.

______________________________________________________________________

## 5. Services Package (`geometry/services/`)

### 5.1 `geometry/services/geometry.py`

This is the largest set of changes. Existing functions keep their names; several gain a 3D-aware signature (noted per function). The project is pre-release, so callers are updated in lockstep with each signature change — there is no compatibility shim.

#### 5.1.1 Changes to existing functions

**`distance(pt_a, pt_b)`** — currently 2D (`np.hypot(Δe, Δn)`). Must become 3D:

```python
def distance(pt_a: Point, pt_b: Point) -> np.float64:
    """3D Euclidean distance: sqrt(Δe² + Δn² + Δz²)."""
    d_e = np.float64(pt_b.easting) - np.float64(pt_a.easting)
    d_n = np.float64(pt_b.northing) - np.float64(pt_a.northing)
    d_z = np.float64(pt_b.altitude) - np.float64(pt_a.altitude)
    return np.sqrt(d_e**2 + d_n**2 + d_z**2)
```

This is a **breaking change** for the one test that currently asserts 2D distance. When both altitudes are 0.0, the result equals the old 2D formula — existing tests pass without change if their test points have no altitude.

**`vector_endpoint(origin, length, az)`** — currently 2D. New signature adds `el`:

```python
def vector_endpoint(
    origin: Point,
    length: float,
    az: float,
    el: float = 0.0,
) -> np.ndarray:
    """3D endpoint of a vector.

    Formula (azimuth convention, intentional sin/cos swap):
        E = origin.easting  + L * sin(az) * cos(el)
        N = origin.northing + L * cos(az) * cos(el)
        Z = origin.altitude + L * sin(el)

    Parameters
    ----------
    origin : Point
    length : float
    az : float
        Azimuth in radians (clockwise from North).
    el : float
        Elevation in radians, range [-π/2, π/2]. Default 0.0.

    Returns
    -------
    numpy.ndarray
        Shape (3,): (easting, northing, altitude).
    """
```

`el` defaults to `0.0` purely as ergonomics for a horizontal vector; callers normally pass the vector's stored elevation. The return shape changes from `(2,)` to `(3,)`, so every caller (tests, command layer) updates from `e, n = vector_endpoint(...)` to `e, n, z = vector_endpoint(...)`.

**`horizontal_unit_vector(obj)`** (renamed from `direction_unit_vector`) — returns a 2D `(e, n)` unit vector from `ElevatedObject.direction`. This function is used for `ray_polygon_distance` (2D ray-polygon test) which is correct — the ray-polygon intersection is a 2D operation on `(easting, northing)`. The 2D projection is intentional; the rename makes the horizontal-only semantics explicit now that `ElevatedObject` also carries an out-of-plane `elevation`.

**`_xy(point)`** — currently returns `(easting, northing)`. No change; it is used by 2D operations only. A new helper `_xyz(point)` is added for 3D operations:

```python
def _xyz(point: Point) -> np.ndarray:
    """Return point as float64 (easting, northing, altitude) array."""
    return np.array([point.easting, point.northing, point.altitude], dtype=np.float64)
```

**`convex_hull(polygon, points, new_id)`** — operates on `(E, N)` only. Raises `ValueError` for non-finite coordinates.

**`tangent_direction(center, point)`** — unchanged. Circle tangent is 2D and horizontal, so its zero-radius guard compares the horizontal offset (not the 3D `distance()`) with `EPS_DISTANCE`.

#### 5.1.2 New functions

```python
# --- elevation helpers ---

def elevation(pt_a: Point, pt_b: Point) -> np.float64:
    """Elevation angle from pt_a to pt_b: atan2(Δz, sqrt(Δe²+Δn²)).

    Returns float64 in [-π/2, π/2]. Returns 0.0 if both points are coincident.
    """

# --- 3D hull → Solid ---

class HullFallback(enum.Enum):
    """Which path convex_hull_3d took: NONE (real hull), COPLANAR (flat input),
    or QHULL_FAILURE (rank-3 input QHull rejected, flattened)."""

def convex_hull_3d(
    points_3d: Mapping[str, Point],
    point_ids: Sequence[str],
    id_factory: IDFactory,
) -> tuple[Solid, list[Polygon], HullFallback]:
    """Convex hull of 3D points via scipy.spatial.ConvexHull on (E,N,Z).

    Returns a Solid whose layers are the triangulated facets of the hull, wound
    outward. Each facet is a new Polygon (triangle) referencing existing Point
    IDs; no points are created. If all input points are coplanar, returns the 2D
    hull taken within their own plane, wrapped in a Solid with two identical
    layers (degenerate flat solid — caller must handle; see §13.7).

    Parameters
    ----------
    points_3d : Mapping[str, Point]
        Full point lookup.
    point_ids : Sequence[str]
        IDs of the input points (subset of points_3d).
    id_factory : IDFactory
        Source of the Solid and facet Polygon IDs (see §13.12).

    Returns
    -------
    tuple[Solid, list[Polygon], HullFallback]
        The Solid, its constituent Polygons (to be inserted into the project
        store by the command layer), and the path taken.

    Raises
    ------
    ValueError
        If fewer than 4 distinct point IDs are given, a point ID is missing, a coordinate is
        non-finite, or all points are collinear.
    """

# --- Ball geometry ---

def ball_cross_section_radius(ball_radius: float, distance_to_plane: float) -> np.float64 | None:
    """Radius of the circular cross-section of a ball at a given plane distance.

    Parameters
    ----------
    ball_radius : float
    distance_to_plane : float
        Signed distance from the ball's center to the cutting plane.

    Returns
    -------
    numpy.float64 or None
        Cross-section radius, or None if |distance_to_plane| > ball_radius.
    """

def ball_volume(radius: float) -> np.float64:
    """(4/3) * π * r³"""

def ball_surface_area(radius: float) -> np.float64:
    """4 * π * r²"""

def ball_tangent_direction(center: Point, surface_point: Point) -> np.float64:
    """Azimuth from center to surface point (the radius direction).

    The Ball tangent must be perpendicular to this; validation uses
    abs(dot(direction_unit, radius_unit)) < EPS_ANGLE.
    Returns azimuth of the radius in [0, 2π).
    """

# --- Cylinder geometry ---

def cylinder_volume(radius: float, height: float) -> np.float64:
    """π * r² * h"""

def cylinder_lateral_surface_area(radius: float, height: float) -> np.float64:
    """2 * π * r * h"""

def cylinder_total_surface_area(radius: float, height: float) -> np.float64:
    """2 * π * r * h + 2 * π * r²"""

def cylinder_axis_vector(cylinder: "Cylinder") -> np.ndarray:
    """Unit vector along the cylinder axis in (E, N, Z) space.

    For vertical mode: (0, 0, 1).
    For inclined: (sin(az)*cos(el), cos(az)*cos(el), sin(el)).
    """

CylinderCrossSection = CircleSection | EllipseSection | RectangleSection
# CircleSection(radius), EllipseSection(semi_major, semi_minor),
# RectangleSection(width, height) — frozen dataclasses.

def cylinder_cross_section(cylinder: "Cylinder", plane_normal: np.ndarray) -> CylinderCrossSection:
    """Classify a planar cut by the angle θ between plane normal and axis.

    θ = 0 → circle of radius r; θ = π/2 → rectangle 2r × h; otherwise an ellipse
    with semi-axes r/cos(θ) and r. Only the normal is used: the rectangle assumes
    a plane containing the axis, and the ellipse is not clipped by the end caps.
    """

# --- Solid geometry (Mirtich 1996) ---

def solid_faces(
    solid: "Solid",
    objects: Mapping[str, "GeoObject"],
    points: Mapping[str, Point],
) -> list[list[np.ndarray]]:
    """Convert a Solid's layer stack to a closed list of face vertex lists
    (polygon caps plus triangle/quad lateral faces). See §13.8, including the
    layer stacks it rejects with ValueError.

    Used by solid_volume_centroid; solid_lateral_surface_area and
    solid_total_surface_area measure the same faces.
    Returns list of faces, each face being a list of (E,N,Z) numpy arrays.
    """

def solid_volume_centroid(
    solid: "Solid",
    objects: Mapping[str, "GeoObject"],
    points: Mapping[str, Point],
) -> tuple[np.float64, np.ndarray]:
    """Mirtich (1996) polyhedral mass properties.

    Converts the layer stack to a closed B-rep (base face + top face +
    lateral triangulated faces), then runs the O(n) divergence-theorem
    surface-integral pass. Returns (volume, centroid) where centroid is
    a (3,) float64 array (E, N, Z). A degenerate solid (|volume| < EPS_VOLUME)
    returns (0.0, nan-filled centroid). Raises ValueError as solid_faces does.

    Cross-check formula (Wuttke 2021, Eq. 22):
        Vol = (1/3) * Σ_k Ar(face_k) * r_perp_k
    """

def solid_lateral_surface_area(
    solid: "Solid",
    objects: Mapping[str, "GeoObject"],
    points: Mapping[str, Point],
) -> np.float64:
    """Sum of all lateral face areas (triangles between layers)."""

def solid_total_surface_area(
    solid: "Solid",
    objects: Mapping[str, "GeoObject"],
    points: Mapping[str, Point],
) -> np.float64:
    """Lateral area + cap face areas (polygon layers at bottom and top)."""

# --- Measurements (scalars, no objects created) ---

def polygon_area(polygon: "Polygon", points: Mapping[str, Point]) -> np.float64:
    """abs(signed_area(polygon, points)) — always non-negative."""

def polygon_perimeter(polygon: "Polygon", points: Mapping[str, Point]) -> np.float64:
    """Sum of 2D edge lengths (easting, northing only)."""

def circle_area(radius: float) -> np.float64:
    """π * r²"""

def circle_circumference(radius: float) -> np.float64:
    """2 * π * r"""

def polygon_prism_volume(
    polygon: "Polygon", points: Mapping[str, Point], height: float
) -> np.float64:
    """polygon_area * height. Raises ValueError unless height is finite and > 0."""

def circle_cylinder_volume(radius: float, height: float) -> np.float64:
    """π * r² * height. Raises ValueError unless height is finite and > 0."""

def angle_between_directions(obj_a: "ElevatedObject", obj_b: "ElevatedObject") -> np.float64:
    """Unsigned angle between two direction-bearing objects in [0, π/2].

    Formula: arccos(|cos(d1 - d2)|) where d1, d2 are horizontal directions in radians.
    Evaluated as atan2(|cross|, |dot|) of the unit vectors: mathematically equal,
    but accurate for nearly parallel directions, where arccos loses precision.
    """

def three_point_azimuth_elevation(
    a: Point, b: Point, c: Point
) -> tuple[np.float64 | None, np.float64]:
    """Angle at vertex B subtended by the arms B→A and B→C (ordered triple).

    Returns ``(azimuth, elevation)`` in radians:

    - ``azimuth`` — directed horizontal turn from arm BA to arm BC, altitude
      ignored, normalized to [0, 2π):
      ``normalize_2pi(atan2(c.e - b.e, c.n - b.n) - atan2(a.e - b.e, a.n - b.n))``.
      ``None`` when either arm has no horizontal extent (purely vertical arm,
      horizontal length < EPS_DISTANCE) — the azimuth is undefined there.
    - ``elevation`` — difference of the two arms' elevation angles, range [-π, π]:
      ``elev(b->c) - elev(b->a)`` where ``elev = atan2(Δz, hypot(Δe, Δn))``.

    Order-dependent: ``three_point_azimuth_elevation(a, b, c)`` and
    ``(c, b, a)`` give explementary azimuth (2π - az) and negated elevation.

    Raises
    ------
    ValueError
        If either arm has zero 3D length (distance(a, b) or distance(c, b)
        < EPS_DISTANCE) — the angle is undefined.
    """
```

`three_point_azimuth_elevation` is a measurement (no object created); it is surfaced by the *Angle at Vertex* measurement dialog (§9) with three ordered Point pickers. It is the three-point sibling of `angle_between_directions` (which takes two existing direction-bearing objects).

**`__all__`** must be updated to include all new public names.

### 5.2 `geometry/services/validation.py`

Design:

```python
# Public API

def validate_polygon_non_degenerate(
    polygon: Polygon, points: Mapping[str, Point]
) -> None:
    """Raise ValueError if the polygon is too small or too thin.

    Too small: |signed_area| < EPS_AREA.
    Too thin: 2 * |signed_area| / bounding-box diagonal < EPS_DISTANCE.
    """

def validate_polygon_simple(
    polygon: Polygon, points: Mapping[str, Point]
) -> None:
    """Raise ValueError if shapely.is_simple() returns False."""

def validate_polygon_vertex_count(polygon: Polygon) -> None:
    """Raise ValueError if fewer than 3 point_ids."""

def validate_circle_tangent_point(
    center: Point, surface_point: Point, radius: float
) -> None:
    """Raise ValueError if |distance_2d(center, surface_point) - radius| >= EPS_DISTANCE.
    Uses 2D horizontal (easting, northing) distance because a circle is planar.
    Also rejects if radius <= EPS_DISTANCE (radius must be strictly positive).
    """

def validate_ball_tangent_point(
    center: Point, surface_point: Point, radius: float
) -> None:
    """Raise ValueError if |distance_3d(center, surface_point) - radius| >= EPS_DISTANCE.
    Uses 3D distance.
    Also rejects if radius <= EPS_DISTANCE (radius must be strictly positive).
    """

def validate_ball_tangent_perpendicular(
    center: Point,
    surface_point: Point,
    tangent_direction: float,
    tangent_elevation: float,
) -> None:
    """Raise ValueError if |dot(tangent_unit_3d, radius_unit_3d)| >= EPS_ANGLE.

    tangent_unit_3d = (sin(az)*cos(el), cos(az)*cos(el), sin(el))
    radius_unit_3d  = unit vector from center to surface_point in 3D
    """

def validate_cylinder_axis_elevation(axis_elevation: float) -> None:
    """Raise ValueError if axis_elevation <= 0 (degenerate flat disk)."""

def validate_positive_radius(radius: float) -> None:
    """Raise ValueError if radius <= EPS_DISTANCE (matches Circle/Ball/Cylinder constructors)."""

def validate_solid_layers(layers: Sequence[str], objects: Mapping[str, GeoObject]) -> None:
    """Raise ValueError if:
    - fewer than 2 layers
    - more than one Point layer
    - the Point layer is not first or last
    - any layer ID references a non-existent object
    - any layer references an object that is not a Polygon or Point
    """

def validate_solid_non_degenerate(volume: float) -> None:
    """Raise ValueError if |volume| < EPS_VOLUME.

    The 3D analog of validate_polygon_non_degenerate. Called after
    geometry.solid_volume_centroid() computes the volume, to reject solids
    whose layers are coplanar (zero extent) — including the coplanar-hull
    fallback case from geometry.convex_hull_3d() (see §13.7). The structural
    validate_solid_layers() check cannot catch this on its own, because a
    layer stack can be structurally valid yet geometrically flat.
    """

def validate_reference_exists(obj_id: str, objects: Mapping[str, GeoObject]) -> None:
    """Raise ValueError if obj_id not in objects."""

def validate_altitude_finite(altitude: float) -> None:
    """Raise ValueError if not math.isfinite(altitude)."""
```

All tolerance constants imported from `utils/constants.py`. No bare literals.

### 5.3 `geometry/services/slice.py` (NEW)

Pure geometric functions for the Slice tab. No matplotlib, no tkinter.

```python
from geometry.models.slice_plane import SlicePlane
from geometry.models.point import Point
from geometry.models.common import GeoObject

# --- membership ---

def signed_plane_distance(plane: SlicePlane, pt: Point) -> np.float64:
    """Signed distance of pt from the plane: a*E + b*N + c*Z - d.

    For unit-normal planes (the three presets and normalized Custom mode),
    this equals the geometric signed distance in metres.
    """

def point_on_plane(plane: SlicePlane, pt: Point) -> bool:
    """True if |signed_plane_distance(plane, pt)| <= EPS_ALTITUDE + plane.thickness."""

# --- segment intersection ---

def segment_plane_intersection(
    plane: SlicePlane,
    p1: np.ndarray,  # (3,) float64: (E, N, Z)
    p2: np.ndarray,
) -> np.ndarray | None:
    """Intersection of segment p1→p2 with plane, or None if parallel/miss.

    Returns the (3,) float64 intersection point.
    Uses parametric t = (d - dot(normal, p1)) / dot(normal, p2-p1).
    """

# --- object slicing ---

@dataclass
class SliceGeometry:
    """Intersection geometry produced for one GeoObject.

    Fields
    ------
    obj_id : str
    kind : str
        ``"point"``, ``"segment"``, ``"polygon"``, ``"arc"``.
    coords : np.ndarray
        Shape (N, 3) for 3D intersection coords. The Slice canvas
        projects these onto the plane's 2D local axes.
    style : dict
        Matplotlib kwargs (color, linewidth, alpha, etc.).
    """
    obj_id: str
    kind: str
    coords: np.ndarray
    style: dict

def slice_objects(
    objects: Mapping[str, GeoObject],
    points: Mapping[str, Point],
    plane: SlicePlane,
) -> list[SliceGeometry]:
    """Compute all slice geometries for the current plane.

    For each visible object, determines which part (if any) intersects
    the slab around the plane. Returns a list of SliceGeometry records
    for the render layer to consume.

    Per-type behavior:
    - Point: included if point_on_plane(); kind="point"
    - Line/Ray: intersect each infinite line with plane; kind="segment"
    - Vector: intersect the finite segment origin→endpoint with plane; kind="segment"
    - Polygon: intersect each edge with plane; collect segments; kind="polygon"
    - Circle: parametric arc intersection; kind="arc"
    - Ball: if |d_to_center| <= radius, emit circle cross-section; kind="arc"
    - Cylinder: ellipse/rectangle depending on cut angle; kind="polygon"
    - Solid: intersect each lateral face quad/triangle with plane; kind="polygon"
    - Tangent: treated as an infinite directed line
    """

def project_to_plane_axes(
    plane: SlicePlane,
    coords_3d: np.ndarray,  # (N, 3)
) -> np.ndarray:
    """Project 3D intersection coords onto the plane's 2D local axes.

    Returns (N, 2) array in the plane's intrinsic coordinate system.

    For axis-aligned planes:
    - Horizontal (Z=c): axes are (E, N)
    - Easting (E=c):   axes are (N, Z)
    - Northing (N=c):  axes are (E, Z)
    - Custom:          axes are two orthonormal vectors in the plane
                       (derived from the normal via Gram-Schmidt).
    """
```

### 5.4 `geometry/services/dep_graph.py`

The dependency edge table for all 10 types:

| Object type | Direct dependencies (forward edges) |
| -- | -- |
| Point | `set(parent_ids)`, or ∅ for an ordinary point |
| Line | `{point_a_id, point_b_id}` |
| Polygon | `set(point_ids)` |
| Ray | `{origin_id}` |
| Vector | `{origin_id}` ∪ (`{endpoint_id}` if not None) |
| Circle | `{center_id}` |
| Ball | `{center_id}` |
| Cylinder | `{base_center_id}` |
| Solid | `set(layers)` — all referenced Polygon and Point IDs |
| Tangent | `{shape_id, point_id}` |

```python
class DependencyGraph:
    """Reverse-reference graph for O(|affected|) cascade operations.

    Fields
    ------
    _deps : dict[str, set[str]]
        Forward edges: obj_id → set of IDs it depends on.
    _rdeps : dict[str, set[str]]
        Reverse edges: obj_id → set of IDs that depend on it.
    """

    def __init__(self) -> None:
        self._deps: dict[str, set[str]] = {}
        self._rdeps: dict[str, set[str]] = {}

    def register(self, obj_id: str, dep_ids: set[str]) -> None:
        """Record that obj_id depends on every id in dep_ids.

        Safe to call multiple times (re-registration replaces old edges).
        """

    def unregister(self, obj_id: str) -> None:
        """Remove obj_id from both maps and prune its reverse edges."""

    def dependents_of(self, obj_id: str) -> set[str]:
        """Transitive closure via BFS over _rdeps. Does not include obj_id itself."""

    def deps_for_type(
        self,
        obj: "GeoObject",
    ) -> set[str]:
        """Helper: derive the dep_ids set for any GeoObject instance.

        Centralises the per-type edge table so command code never has to
        pattern-match on type names.
        """
```

### 5.5 `geometry/services/commands.py`

The Command protocol and CommandHistory ring buffer are straightforward; the edge cases are in the snapshot logic.

```python
from typing import Protocol, runtime_checkable

@runtime_checkable
class Command(Protocol):
    description: str
    is_applied: bool  # set when the store change is complete, before any event
    def do(self) -> None: ...
    def undo(self) -> None: ...

class CommandHistory:
    """Bounded deque of 100 commands with undo/redo stacks.

    Fields
    ------
    _undo : deque[Command]
        Commands that have been executed (maxlen=100).
    _redo : list[Command]
        Commands available for redo. Cleared on new do().
    _bus : EventBus
        Fires history_changed after every push/undo/redo.

    Commands move between the stacks by is_applied, even when an event handler
    raises; its exception still propagates. A change that fails and is rolled
    back leaves both stacks as they were.
    """

    def __init__(self, bus: "EventBus") -> None: ...

    def push(self, cmd: Command) -> None:
        """Call cmd.do(); once is_applied is set, record cmd in _undo, clear _redo
        and fire history_changed. ValueError if cmd is already applied.
        """

    def undo(self) -> Command | None:
        """Call undo() on the newest command; once is_applied is False, move it to
        _redo and fire history_changed. Return it, or None if there is none.
        """

    def redo(self) -> Command | None:
        """Call do() on the last undone command; once is_applied is set, move it to
        _undo and fire history_changed. Return it, or None if there is none.
        """

    @property
    def can_undo(self) -> bool: ...

    @property
    def can_redo(self) -> bool: ...

    def clear(self) -> None:
        """Clear both stacks and fire history_changed.

        Project calls it when it replaces its contents. The history also calls it on
        project_loaded, if there is still something to clear.
        """
```

**Command classes** (all in `services/commands.py`):

```python
class CreateObjectCommand:
    """Create any single GeoObject.

    do():  insert into objects, register in graph, fire object_created.
    undo(): unregister, remove from objects, fire object_deleted([obj_id]).
    """
    def __init__(
        self,
        objects: dict[str, GeoObject],
        graph: DependencyGraph,
        bus: EventBus,
        obj: GeoObject,
    ) -> None: ...

class CascadeDeleteCommand:
    """Delete an object and all its transitive dependents as one atomic unit.

    do() keeps the removed objects; undo() puts them back at the end of the store,
    in their earlier relative order.

    do():  collect closure via graph.dependents_of(),
           remove all from objects, fire object_deleted(all_ids).
    undo(): re-insert all objects, re-register all dep edges,
            then fire object_created for each.
    """
    def __init__(
        self,
        objects: dict[str, GeoObject],
        graph: DependencyGraph,
        bus: EventBus,
        root_id: str,
    ) -> None: ...

class ModifyObjectCommand:
    """Modify scalar properties (name, color, alpha, visibility, direction settings).

    Snapshots the object before and after the edit; undo restores the first.
    Does NOT handle coordinate moves or vertex list changes. Rejects easting,
    northing and altitude (use MovePointCommand) and reference fields such as
    point_ids and the derived is_convex (use ModifyPolygonVerticesCommand),
    parent_ids and shape_type. Rejects values that the model rejects or that could
    not be saved.
    """
    def __init__(
        self,
        objects: dict[str, GeoObject],
        graph: DependencyGraph,
        bus: EventBus,
        obj_id: str,
        changes: dict[str, Any],  # field name → new value; validated on construction
    ) -> None: ...

class MovePointCommand:
    """Move a Point's (easting, northing, altitude) and recompute all dependents.

    Snapshots the Point and every dependent before and after the move, using
    recompute_dependents (§5.7). On do(): installs the after-state, updates the
    graph for detached points, fires object_modified for the point and all
    dependents. On undo(): restores the before-state and the graph edges.

    A point loses its intersection when a parent edit removes its crossing, or
    when it is itself moved in easting or northing. Then the constructor raises
    IntersectionLostError and nothing changes, unless detach=True, which clears
    parent_ids on those points.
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
    ) -> None: ...

class ModifyPolygonVerticesCommand:
    """Replace a polygon's vertex list, update is_convex, recompute dependents.

    Snapshots the polygon and every dependent. Rejects a vertex that depends on
    the polygon (cycle). A lost intersection raises IntersectionLostError unless
    detach=True; do() and undo() then update the graph for the detached points.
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
    ) -> None: ...

class IntersectionLostError(ValueError):
    """An edit would remove an intersection.

    Fields
    ------
    action : str
        The rejected edit, for example "move point 'pt_001'".
    point_ids : tuple[str, ...]
        Points that would lose their parents, sorted.
    dependent_ids : tuple[str, ...]
        Everything built on those points, sorted.
    """

def independent_copy(
    point: Point,
    new_id: str,
    *,
    easting: float,
    northing: float,
    altitude: float | None = None,
) -> Point:
    """Ordinary copy of a point at a new position, named '<name>_new'.

    The "Create new point" choice: pass the result to CreateObjectCommand.
    """

class BulkImportCommand:
    """Create multiple objects as a single undoable unit (text import, file import).

    do():  create all objects in the given order; the caller puts Points before
           the objects that use them.
    undo(): delete all in reverse order.
    Both fire their events only after every object has been changed.
    """
    def __init__(
        self,
        objects: dict[str, GeoObject],
        graph: DependencyGraph,
        bus: EventBus,
        objs: Sequence[GeoObject],
        description: str | None = None,
    ) -> None: ...
```

### 5.6 `geometry/services/render.py`

The 2D builders are implemented (#19). The 3D builder (#62) and the slice builder (#63) are planned. The module only describes what to draw: the canvas creates the matplotlib artists, and nothing here imports matplotlib or tkinter.

```python
RenderKind = Literal["point", "line", "ray", "segment", "arrow", "polygon", "arc"]

@dataclass(frozen=True, eq=False)
class RenderInstruction:
    """One primitive to draw for one object."""
    kind: RenderKind
    coords: np.ndarray      # float64, shape (N, 2), (easting, northing)
    style: dict[str, Any]   # keyword arguments for the matplotlib artist
    obj_id: str
    highlight: bool = False
```

`eq=False` because comparing arrays gives no single truth value; instructions compare by identity.

#### 2D kinds

`style` holds only keyword arguments that the artist class accepts, so the canvas can pass it as `**style`. Every style has `alpha` and an explicit `zorder`.

| `kind` | `coords` | Artist | Other style keys |
| -- | -- | -- | -- |
| `"point"` | one position | `Line2D` | `color`, `marker`, `markersize`; `fillstyle` and `markeredgewidth` on a highlight |
| `"line"` | two points; the canvas extends the line to the viewport | `Line2D` | `color`, `linewidth` |
| `"ray"` | origin and a second point; the canvas extends it past the second | `Line2D` | `color`, `linewidth` |
| `"segment"` | both ends; not extended | `Line2D` | `color`, `linewidth`, `linestyle` when dashed |
| `"arrow"` | tail and tip | `FancyArrowPatch` | `color`, `linewidth`, `arrowstyle`, `mutation_scale`, `shrinkA`, `shrinkB` |
| `"polygon"` | vertices | `patches.Polygon` | `edgecolor`, `facecolor`, `linewidth`, `joinstyle` |
| `"arc"` | centre of a full circle | `patches.Circle` | `edgecolor`, `facecolor`, `linewidth`, `joinstyle`, `radius` |

`joinstyle` is always `"round"`. The canvas blits only the area around a highlight and relies on corners not reaching beyond the stroke width.

#### 2D instructions per object type

| Type | Instructions |
| -- | -- |
| Point | `"point"` |
| Line | `"line"` through its two Points |
| Ray | `"ray"` from the origin, with the second point 1 m along the horizontal direction |
| Tangent | `"line"` through its Point and a point 1 m along the horizontal direction |
| Vector | `"arrow"` to the Point `endpoint_id`, or to `length · cos(elevation)` along the horizontal direction when that is `None` |
| Polygon | `"polygon"`, vertices in stored order; never re-wound, because hull facets may be clockwise |
| Circle, Ball | `"arc"` |
| Cylinder | `"arc"` for the base; an inclined one adds a dashed `"segment"` to the projected centre of the top, unless that is within `EPS_DISTANCE` of the base centre |
| Solid | `"polygon"` of the first Polygon in `layers`; the first layer may be a nadir Point |

**Vertical objects** have no direction in the plane, so they become a `"point"` in their `line_color`. That marker is larger than a Point marker and has a `zorder` between strokes and Points, so it shows as a ring around the Point it starts from. The rule applies to a Line or Vector whose ends are within `EPS_DISTANCE` in `(E, N)`, and to a Ray or Tangent that moves no more than `EPS_DISTANCE` horizontally over 1 m. The canvas therefore never receives a zero-length line.

**Known limit:** for a Solid from a rank-3 `convex_hull_3d()`, `layers` are facets in no particular order, so the first one is not the outline of the Solid.

#### Builders

```python
def build_2d_instructions(
    objects: Mapping[str, GeoObject],
    points: Mapping[str, Point],
    selected_id: str | None = None,
) -> list[RenderInstruction]:
    """Describe every visible object, followed by the selection highlight."""

def build_2d_highlight(
    objects: Mapping[str, GeoObject],
    points: Mapping[str, Point],
    selected_id: str | None,
) -> list[RenderInstruction]:
    """Describe only the highlight of the selected object."""
```

Objects are drawn in store order, and `zorder` puts surfaces below strokes, strokes below point markers and the highlight on top. A missing Point or layer that the drawing needs raises `KeyError`, a layer of the wrong type before the first Polygon `TypeError`, and an unsupported object type `ValueError`.

**Selection highlight**: the selected object's own instructions, repeated with `highlight=True` in the accent colour, with the stroke width or marker size doubled, no fill and `alpha` 1.0. A marker's highlight is therefore a ring around it. The object's normal instructions do not change with the selection, so the canvas can save the background without the highlight and call only `build_2d_highlight` when the selection changes. There is no highlight for `None`, an unknown ID or a hidden object.

#### Planned builders

- `build_3d_instructions` (#62): `(N, 3)` coordinates in `(E, N, Z)` for `Axes3D`, and wireframe shells for Ball, Cylinder and Solid. That issue decides how an instruction marks 3D coordinates.
- `build_slice_instructions` (#63): converts the `SliceGeometry` records of `services/slice.py`, in plane-local axes.

______________________________________________________________________

### 5.7 `geometry/services/recompute.py`

Recomputes everything that depends on an edited object. `MovePointCommand` and `ModifyPolygonVerticesCommand` both use it. It changes nothing that is passed in.

```python
@dataclass(frozen=True)
class RecomputeResult:
    updated: dict[str, GeoObject]  # new copies, in dependency order, without the root
    lost: tuple[str, ...]  # points whose intersection disappeared, sorted

def recompute_dependents(
    root: GeoObject,
    before: Mapping[str, GeoObject],
    graph: DependencyGraph,
    action: str,
) -> RecomputeResult: ...
```

`root` is the edited copy, `before` is the store before the edit, and `action` completes the message "Cannot ...". Objects are processed in dependency order, smallest ready ID first, and each result feeds the next.

Intersection points use two functions in `services/geometry.py`: `intersection_crossings(parent_a, parent_b, points)` and `match_crossings(old, new)`, which pairs old and new crossings by smallest total distance, with near-ties (about one millionth of the longest distance between any old and any new crossing) broken by squared distance. Points with the same two parents share one matching. An edit that changes no crossing leaves the points as they are.

______________________________________________________________________

## 6. Project Coordinator (`geometry/project.py`)

```python
class Project:
    """Central coordinator: object store, selection, history, dep graph.

    Fields
    ------
    objects : dict[str, GeoObject]
        All objects in the current scene, keyed by ID. Read-only property.
    metadata : ProjectMetadata
        Read-only property; the class comes from persistence/serializer.py (§7.2).
    selection : str | None
        ID of the currently selected object, or None. Read-only property.
    history : CommandHistory
    dep_graph : DependencyGraph
    id_factory : IDFactory
    bus : EventBus
    is_dirty : bool
        True when there are unsaved changes.
    """

    def __init__(self, bus: EventBus) -> None: ...

    def execute(self, cmd: Command) -> None:
        """Mark dirty, history.push(cmd), fire CANVAS_STALE."""

    def undo(self) -> Command | None:
        """Undo the newest command and return it; None if there is none."""

    def redo(self) -> Command | None:
        """Redo the last undone command and return it; None if there is none."""

    def select(self, obj_id: str | None) -> None:
        """Set selection and fire SELECTION_CHANGED. KeyError for an unknown ID."""

    def get_objects_of_type(self, type_name: ObjectType) -> list[GeoObject]:
        """Return all objects whose .type == type_name."""

    def next_id(self, prefix: str) -> str:
        """Delegate to self.id_factory.next_id(prefix)."""

    def new(self) -> None:
        """Replace the open project with an empty one. Same events as load()."""

    def load(self, raw: dict[str, Any]) -> list[str]:
        """Replace the open project with the one in ``raw``; return the warnings.

        Steps:
        1. serializer.load(raw) returns a ProjectData.
        2. Register every object in a fresh DependencyGraph.
        3. Reseed a fresh IDFactory with the IDs of the known and unknown objects.
           If any of steps 1-3 raises, the open project is unchanged.
        4. Replace the record, graph and factory; clear the selection and the dirty
           flag, then the history, which fires HISTORY_CHANGED.
        5. Fire SELECTION_CHANGED if something was selected.
        6. Fire PROJECT_LOADED, even if a handler of steps 4-5 raises.
        """

    def save(self) -> dict[str, Any]:
        """Return serializer.save() of the current ProjectData and clear is_dirty.

        If serializer.save() raises ValueError, is_dirty is unchanged.
        """
```

- Change objects through `execute`, `undo` and `redo` only. Calling `history` directly leaves `is_dirty` and the selection out of date.
- The object and history events fire during the change, when `selection` may still name a deleted object. `CANVAS_STALE` fires last.
- The fields of `metadata` can be edited; a caller that does so sets `is_dirty`.
- A command that raises still marks the project dirty and fires `CANVAS_STALE`, because an event handler can raise after the store has changed.
- If a command removes the selected object, `Project` clears the selection and fires `SELECTION_CHANGED` before `CANVAS_STALE`.
- An event handler must not call `execute`, `undo`, `redo`, `new` or `load` while a change is in progress, which includes the handlers of `CANVAS_STALE` and `PROJECT_LOADED`; they raise `RuntimeError`. `undo` and `redo` still return `None` when there is nothing to do. The history is not up to date until its events have been delivered.
- `execute` raises `ValueError` for a command that is already applied. After a handler raised, the change is in place, so do not execute the command again.
- `load` raises `ProjectFormatError` for a rejected document, and the open project is then unchanged. An exception from a handler arrives after the new project has been opened. `project.py` re-exports `ProjectFormatError`, so that `ui/` can catch it without importing `persistence/`.
- `new` and `load` replace the store, metadata, graph and ID factory. Do not keep references to them across those calls, and do not execute a command built before one.
- `save` writes no file. A caller whose write fails must restore the earlier value of `is_dirty`.

`Project` does not import `tkinter` or `matplotlib`. It subscribes to no events itself — it fires them.

______________________________________________________________________

## 7. Persistence Package (`geometry/persistence/`)

### 7.1 `geometry/persistence/schema.py`

Imports the standard library only.

```python
CURRENT_VERSION = "1.1"

class ProjectFormatError(ValueError):
    """The file cannot be loaded. Every rejection by load() is of this type.

    The message is cut to 500 characters, because it can quote the file.
    """

class VersionError(ProjectFormatError):
    """The version is missing, malformed or incompatible."""

def check_version(data: Mapping[str, Any]) -> Literal["ok", "warn"]:
    """Check the version of the whole document.

    The version is a "<major>.<minor>" string.

    Same major, lower-or-equal minor → "ok".
    Same major, higher minor → "warn".
    Different major → VersionError ("incompatible major version").
    Missing or malformed version → VersionError.
    """

def extract_unknown_keys(
    raw_obj: Mapping[str, Any],
    known_top_level: Collection[str],
    known_properties: Collection[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (unknown_top_level, unknown_properties) dicts for round-trip passthrough.

    "properties" always counts as a known top-level key. Raises ProjectFormatError
    if it is present but not a JSON object.
    """

def shorten(message: str) -> str:
    """Cut a message for the user to 500 characters."""
```

### 7.2 `geometry/persistence/serializer.py`

The JSON envelope structure: top-level fields `id`, `type`, `name`, `alpha`, `visibility`, plus color fields (`color` for Point; `line_color` + `fill_color` for all others), with type-specific fields nested under `"properties"`.

#### JSON properties split per type

| Type | Top-level color fields | `properties` keys |
| -- | -- | -- |
| Point | `"color"` | `easting`, `northing`, `altitude`, `parent_ids` (intersection points only) |
| Line | `"line_color"`, `"fill_color"` | `point_a_id`, `point_b_id`, `direction`, `elevation`, `direction_mode`, `direction_units` |
| Polygon | `"line_color"`, `"fill_color"` | `point_ids`, `is_convex` |
| Ray | `"line_color"`, `"fill_color"` | `origin_id`, `direction`, `elevation`, `direction_mode`, `direction_units` |
| Vector | `"line_color"`, `"fill_color"` | `origin_id`, `direction`, `elevation`, `direction_mode`, `direction_units`, `length`, `endpoint_id` |
| Circle | `"line_color"`, `"fill_color"` | `center_id`, `radius` |
| Ball | `"line_color"`, `"fill_color"` | `center_id`, `radius` |
| Cylinder | `"line_color"`, `"fill_color"` | `base_center_id`, `radius`, `height`, `axis_mode`, `axis_azimuth`, `axis_elevation`, `direction_mode`, `direction_units` |
| Solid | `"line_color"`, `"fill_color"` | `layers` |
| Tangent | `"line_color"`, `"fill_color"` | `shape_id`, `shape_type`, `point_id`, `direction`, `elevation`, `direction_mode`, `direction_units` |

`SlicePlane` is **never persisted**.

The serializer works on `ProjectData`, not on `Project`. `project.py` imports this module, so importing `Project` here would create a cycle.

```python
@dataclass
class ProjectMetadata:
    """JSON metadata block.

    Fields
    ------
    title : str
    created : str
        ISO-8601 datetime string.
    last_modified : str
        ISO-8601 datetime string.
    description : str
        Optional; defaults to empty string.
    """
    title: str
    created: str
    last_modified: str
    description: str = field(default="")


@dataclass
class UnknownKeys:
    """Unknown keys of one object, kept for re-saving.

    Fields
    ------
    top_level : dict[str, Any]
    properties : dict[str, Any]
    """
    top_level: dict[str, Any]
    properties: dict[str, Any]


@dataclass
class ProjectData:
    """Plain contents of a project file.

    Fields
    ------
    objects : dict[str, GeoObject]
        Rebuilt objects, keyed by ID.
    metadata : ProjectMetadata
    unknown_keys : dict[str, UnknownKeys]
        Unknown keys per object ID, re-emitted on save.
    unknown_objects : list[dict[str, Any]]
        Raw objects of unknown types, re-emitted on save.
    unknown_top_level : dict[str, Any]
        Unknown keys of the document.
    unknown_metadata : dict[str, Any]
        Unknown keys of the metadata block.
    version : str
        Version that save() writes.
    warnings : list[str]
        Messages for the user from load(). Not saved, and ignored by ==.
    """
    objects: dict[str, GeoObject]
    metadata: ProjectMetadata
    unknown_keys: dict[str, UnknownKeys] = field(default_factory=dict)
    unknown_objects: list[dict[str, Any]] = field(default_factory=list)
    unknown_top_level: dict[str, Any] = field(default_factory=dict)
    unknown_metadata: dict[str, Any] = field(default_factory=dict)
    version: str = CURRENT_VERSION
    warnings: list[str] = field(default_factory=list, compare=False)


def utc_timestamp() -> str:
    """Current UTC time in the ISO 8601 form that project files use."""


def save(data: ProjectData) -> dict[str, Any]:
    """Serialize a project's contents to a JSON-compatible dict.

    Sets data.metadata.last_modified to the current UTC time, so
    load(save(data)) == data, apart from unknown_keys entries of objects that no
    longer exist, which are not written. Writes data.version: the file's own
    version if its minor version was newer, otherwise CURRENT_VERSION.

    Coordinates, angles, lengths and alpha are written as plain float, flags as
    plain bool and enum values as lowercase strings. Unknown content is written
    back, unknown objects after the known ones. The result shares nothing mutable
    with data.

    The document is passed through load() before it is returned. Raises
    ValueError, naming the object, if an object is stored under an ID other than
    its own, a value cannot be converted or load() would reject the document;
    data is then unchanged.
    """

def load(raw: dict[str, Any]) -> ProjectData:
    """Deserialize a JSON dict to a ProjectData.

    Project.load() (§6) does the rest: dependency graph, ID counters, history
    and the PROJECT_LOADED event.

    Steps:
    1. schema.check_version(raw); a "warn" result adds a warning.
    2. Decode the metadata. title, created and lastModified are required;
       description defaults to "".
    3. For each object, check the ID (<letters>_<positive int> with at most 18
       digits, unique in the file, and the prefix of its type for a known type),
       then dispatch on type.
    4. Unknown object types: keep a copy of the raw dict in unknown_objects and do
       not insert into objects. One warning lists the types and their counts.
    5. For a known type, rebuild the model. An absent or null altitude or
       elevation becomes 0.0; an absent or null parent_ids means an ordinary
       point; an absent endpoint_id means null. Every other known key is
       required, and a value of the wrong JSON type or a color that is not
       #RRGGBB is rejected. A Tangent with circle_id and neither shape_id nor
       shape_type is read as a tangent to that Circle.
    6. Check references: each referenced ID exists and has the right type, no
       known object refers to one of unknown type, and there is no cycle.

    Unknown content that holds NaN or Infinity, or that is nested 100 levels deep
    or more, is rejected, because it could not be written as JSON again.

    Coordinates, directions and vertex order are trusted, not recomputed; the
    models only reduce bearings into [0, 2π).

    Raises ProjectFormatError (VersionError for the version), naming the object
    ID, its position in the list if it has no usable ID, or the part of the
    document.
    """
```

`persistence/` cannot import `services/`, so the serializer has its own table of reference fields. It must stay in step with `deps_for_type`.

#### JSON examples

**Point with altitude**:

```json
{
  "id": "pt_001",
  "type": "point",
  "name": "Summit",
  "color": "#FF0000",
  "alpha": 1.0,
  "visibility": true,
  "properties": {
    "easting": 400000.0,
    "northing": 5000000.0,
    "altitude": 1234.5
  }
}
```

**Ball**:

```json
{
  "id": "ba_001",
  "type": "ball",
  "name": "Test sphere",
  "line_color": "#0000FF",
  "fill_color": "#AAAAFF",
  "alpha": 0.7,
  "visibility": true,
  "properties": {
    "center_id": "pt_001",
    "radius": 50.0
  }
}
```

**Cylinder (inclined)**:

```json
{
  "id": "cy_001",
  "type": "cylinder",
  "name": "Inclined bore",
  "line_color": "#008800",
  "fill_color": "#AAFFAA",
  "alpha": 1.0,
  "visibility": true,
  "properties": {
    "base_center_id": "pt_002",
    "radius": 5.0,
    "height": 30.0,
    "axis_mode": "inclined",
    "axis_azimuth": 0.7854,
    "axis_elevation": 1.0472,
    "direction_mode": "azimuth",
    "direction_units": "radians"
  }
}
```

**Solid (pyramid)**:

```json
{
  "id": "so_001",
  "type": "solid",
  "name": "Pyramid",
  "line_color": "#884400",
  "fill_color": "#FFCC88",
  "alpha": 0.9,
  "visibility": true,
  "properties": {
    "layers": ["pg_001", "pt_005"]
  }
}
```

**Tangent (new schema)**:

```json
{
  "id": "tg_001",
  "type": "tangent",
  "name": "Ball tangent",
  "line_color": "#00FF66",
  "fill_color": "#00FF66",
  "alpha": 1.0,
  "visibility": true,
  "properties": {
    "shape_id": "ba_001",
    "shape_type": "ball",
    "point_id": "pt_003",
    "direction": 2.3562,
    "elevation": 0.5236,
    "direction_mode": "azimuth",
    "direction_units": "radians"
  }
}
```

### 7.3 `geometry/persistence/files.py`

Reads and writes the JSON text only; the serializer checks the content. It is imported as `geometry.persistence.files`, not re-exported by the package.

```python
def read_document(path: Path) -> dict[str, Any]:
    """Return the JSON object in a UTF-8 file, with or without a BOM.

    Raises ProjectFormatError if the file is not UTF-8 or not valid JSON, is
    nested too deeply or holds no object, and OSError if it cannot be read.
    """

def write_document(path: Path, document: dict[str, Any]) -> None:
    """Write a temporary file beside the target, then replace the target.

    A failed write leaves an existing file as it was. Permission bits are kept,
    a symbolic link stays a link, and a write-protected file raises
    PermissionError. Anything but a regular file raises OSError. A non-finite number raises ValueError.
    """
```

______________________________________________________________________

## 8. Canvas Package (`geometry/canvas/`)

### Layer rule

`canvas/` may import from `services/`, `models/`, `utils/`, and `project.py`. **`canvas/` must not import from `ui/`**. `ui/canvas_tabs.py` drives the views by method calls, and a view reports back only through callbacks passed to it. A view takes no `EventBus` and never subscribes.

### 8.1 `geometry/canvas/canvas_view.py`

Implemented (#20). The 2D flat tab canvas. It draws the instructions of §5.6, creating the artist listed there for each `kind`, and cuts `"line"` and `"ray"` off just outside the axes.

```python
class CanvasView:
    def __init__(
        self,
        parent: tk.Misc,
        project: Project,
        on_cursor_move: Callable[[tuple[float, float] | None], None] | None = None,
        *,
        on_stale_change: Callable[[bool], None] | None = None,
        on_tool_change: Callable[[Literal["pan", "zoom"] | None], None] | None = None,
    ) -> None:
        """Fill parent and do a first full redraw.

        on_cursor_move receives the (easting, northing) under the pointer when
        the pointer moves and after every view change and redraw, and None when
        the pointer leaves the axes or the window is resized.

        on_stale_change receives is_stale when it changes; a redraw reports only
        its outcome. on_tool_change receives active_tool when it changes.
        """

    # fig, ax, canvas: FigureCanvasTkAgg, toolbar: NavigationToolbar2Tk

    @property
    def is_stale(self) -> bool: ...
    @property
    def active_tool(self) -> Literal["pan", "zoom"] | None: ...
    @property
    def grid_visible(self) -> bool: ...
    @property
    def min_width(self) -> int: ...  # shows every toolbar button

    def mark_stale(self) -> None:
        """Pulse the Refresh button. Does not redraw."""

    def redraw_if_stale(self) -> None: ...

    def full_redraw(self) -> None:
        """Draw the project and highlight project.selection. Keeps the view,
        but fits it to the scene after a project load, or if the previous
        picture was empty. If an object cannot be drawn, raises KeyError,
        TypeError or ValueError and keeps the old picture.
        """

    def blit_selection(self, obj_id: str | None) -> None:
        """Restore the saved pixels, draw the highlight, blit the area around
        the old and the new highlight. Uses the objects as they were at the
        last full redraw. If the saved pixels are out of date (the view just
        changed), draws the same picture in the new view first.
        """

    def show_new_project(self) -> None:
        """Mark stale, then redraw fitted to the new project."""

    def toggle_pan(self) -> None: ...  # as the toolbar's Pan button
    def toggle_zoom_tool(self) -> None: ...  # as the toolbar's Zoom button
    def set_grid_visible(self, visible: bool) -> None:
        """Show or hide the grid and repaint the current picture at once."""

    def zoom_in(self) -> None: ...
    def zoom_out(self) -> None: ...
    def fit_to_scene(self) -> None: ...

    def teardown(self) -> None:
        """Cancel pending jobs and disconnect the matplotlib callbacks.
        Also runs when the view's frame is destroyed. Safe to call again.
        """
```

The toolbar has Home, Back, Forward, Pan, Zoom, Save and Refresh. A cursor read-out sits in the lower left corner of the canvas. It also changes when the view moves under a pointer that stands still.

A pan, zoom or window resize moves the old scene at once. The full redraw follows when the view has been still for 150 ms, so a drag does not redraw at every step.

The view stores the rectangle that was asked for (by a fit, pan or zoom) apart from the axis limits, which are that rectangle widened to the shape of the window. Resizing the window back and forth therefore returns to the same view. The toolbar history holds these rectangles too, and a pan moves the rectangle without changing its size.

#### `geometry/canvas/viewport.py`

Implemented. Pure extent arithmetic on `(easting, northing)`, with no matplotlib or tkinter.

```python
class Extent(NamedTuple):  # east_min, north_min, east_max, north_max
    ...

EMPTY_SCENE_EXTENT = Extent(0.0, 0.0, 1000.0, 1000.0)
MIN_SPAN: float = 1e-2
MAX_SPAN: float = 1e9

def clip_to_extent(
    coords: np.ndarray, kind: Literal["line", "ray"], extent: Extent
) -> np.ndarray | None: ...  # Liang-Barsky
def scene_extent(instructions: Iterable[RenderInstruction]) -> Extent | None: ...
def fit_extent(scene: Extent | None) -> Extent: ...  # 5 % margin; 100 m for a single point
def zoom_extent(extent: Extent, scale: float) -> Extent: ...
def limit_spans(extent: Extent) -> Extent: ...
def expand_to_aspect(extent: Extent, ratio: float) -> Extent: ...  # ratio = height / width
```

### 8.2 `geometry/canvas/canvas_view_3d.py` (NEW)

```python
class CanvasView3D:
    """3D matplotlib canvas (Axes3D). No blit support — full redraw on every change.

    Parameters
    ----------
    parent : tk.Widget
    project : Project
    """

    def __init__(self, parent: tk.Widget, project: Project) -> None: ...

    def mark_stale(self) -> None: ...

    def redraw_if_stale(self) -> None: ...

    def full_redraw(self) -> None:
        """Build 3D instructions, draw all objects via Axes3D.
        Default view: elev=30, azim=225; preserve user's current rotation.
        """

    def teardown(self) -> None: ...
```

### 8.3 `geometry/canvas/canvas_view_slice.py` (NEW)

```python
class CanvasViewSlice:
    """Slice tab canvas. Holds the current SlicePlane and rerenders on apply_plane().

    Parameters
    ----------
    parent : tk.Widget
    project : Project
    """

    def __init__(self, parent: tk.Widget, project: Project) -> None: ...

    def apply_plane(self, plane: SlicePlane) -> None:
        """Store plane and trigger full_redraw. Called by CanvasTabController
        after the Apply button is pressed. CanvasViewSlice holds no reference to
        SliceControlsFrame; wiring is in canvas_tabs.py only.
        """

    def mark_stale(self) -> None: ...

    def redraw_if_stale(self) -> None: ...

    def full_redraw(self) -> None:
        """Call slice_objects(), build_slice_instructions(), draw, blit."""

    def teardown(self) -> None: ...
```

### 8.4 `geometry/canvas/interaction.py`

State machine for click-capture on the 2D canvas. Not yet written.

```python
class InteractionMode(enum.Enum):
    IDLE = "idle"
    AWAITING_1 = "awaiting_1"
    AWAITING_2 = "awaiting_2"
    AWAITING_N = "awaiting_n"

class InteractionController:
    """Click-capture state machine.

    Owned by CanvasView (2D). Routes canvas click events to the active dialog's
    on_canvas_click callback. The dialog registers a callback and arms the state
    machine; ESC always returns to IDLE.

    The 3D tab does not support click-creation (Axes3D click coordinates are
    ambiguous without a z-depth pick). The Slice tab supports click-select only.
    """

    def __init__(self, canvas_view: CanvasView) -> None: ...

    def arm(
        self,
        mode: InteractionMode,
        on_click: Callable[[float, float], None],  # (easting, northing)
        on_complete: Callable[[], None] | None = None,
    ) -> None:
        """Arm the state machine. The canvas switches cursor to crosshair."""

    def disarm(self) -> None:
        """Return to IDLE, restore cursor."""

    def on_canvas_click(self, event) -> None:
        """Dispatch click to the registered callback or to select logic (IDLE)."""

    def on_key_press(self, event) -> None:
        """ESC → disarm(). Enter → emit completion in AWAITING_N."""
```

______________________________________________________________________

## 9. UI Package (`geometry/ui/`)

### Layer rule

`ui/` may import from `canvas/`, `services/`, `persistence/`, `models/`, `utils/`, and `project.py`. `canvas/` must not import from `ui/`.

### 9.1 `geometry/ui/main_window.py`

Implemented (#22, #23, #24, #25). The left-panel cards and the properties panel are not.

```python
class MainWindow:
    """Menubar, toolbar, three columns and status bar.

    Creates and owns the EventBus and the Project. Closing the window through the
    window manager asks about unsaved changes first.
    """

    def __init__(self, root: tk.Tk) -> None: ...

    # root, bus, project, files, actions, menubar, toolbar, status_bar,
    # panes: tk.PanedWindow, left_panel: SidePanel, canvas_tabs: CanvasTabController, right_panel: SidePanel

    def close(self) -> None:
        """Destroy the window without asking about unsaved changes. Safe to call again."""
```

The columns sit in a `tk.PanedWindow`, not a `ttk.PanedWindow`, because only the classic widget has a minimum pane size. The left panel starts 280 px wide and the right 320 px. The canvas column has a minimum of 400 px and takes the extra width on resize. The window opens at 1280x800 and has a minimum size of 1012x600. On a dense screen both minimum widths grow, so that every toolbar button fits.

**Window icon**: `GeoSketch.png` from the repository root, shrunk by a whole factor to at most 128 px before `root.iconphoto()`, because the full-size image can exceed the X server's request limit. The wheel does not include the file yet; if it is absent or damaged, a warning is logged and the window has no icon of its own.

#### `geometry/ui/side_panel.py`

```python
class SidePanel(ttk.Frame):
    """Collapsible column that adds itself as the next pane of panes."""

    def __init__(
        self, panes: tk.PanedWindow, title: str, side: Literal["left", "right"], width: int
    ) -> None: ...

    # body: ttk.Frame (empty so far), button: ttk.Button (chevron)

    @property
    def collapsed(self) -> bool: ...
    def toggle(self) -> None: ...
    def collapse(self) -> None: ...
    def expand(self) -> None: ...
```

A collapsed panel is 40 px wide (`COLLAPSED_WIDTH`). A sash drag leaves an expanded panel at least 200 px wide (`MIN_EXPANDED_WIDTH`). Dragging the sash of a collapsed panel outwards expands it. Expanding restores the initial width or the one last set by a drag.

`MainWindow` connects the parts: the view's `on_cursor_move` goes to the status bar, `on_stale_change` to the status bar and toolbar, and `on_tool_change` to the toolbar. The window title is `<file name> - GeoSketch`, or `GeoSketch` for a project without a file.

#### `geometry/ui/actions.py`

`AppActions(root, project, files, get_view, on_exit)` holds the user's actions as methods without arguments, so that the menu, toolbar and shortcuts share them: `undo`, `redo`, `delete_selection`, `deselect`, `refresh`, `fit_to_scene`, `zoom_in`, `zoom_out`, `toggle_grid`, `toggle_pan`, `toggle_zoom_tool`, `show_about`, `open_spec` and `exit`. `get_view` returns the view of the active tab.

`delete_selection` asks in a message box that lists the selected object and its dependents (at most 15, then a count), with Cancel as the default, then runs `CascadeDeleteCommand`. The dialog of #38 replaces the box. `open_spec` opens `spec/MVP.md` from the checkout, or its page on GitHub for an installed copy.

`exit` does nothing but ring the bell while a modal dialog is open.

#### `geometry/ui/error_report.py`

`show_unhandled_errors(root)` logs every error that leaves an event handler and shows it in a message box, because Tk only prints it. `geometry/__main__.py` calls it, not `MainWindow`, so that the tests keep their own error handler.

#### `geometry/ui/project_files.py`

```python
class ProjectFiles:
    def __init__(self, root: tk.Misc, project: Project, on_change: Callable[[], None]) -> None: ...

    @property
    def path(self) -> Path | None: ...

    def confirm_discard(self) -> bool: ...  # False: the project must stay open
    def new(self) -> None: ...
    def close_project(self) -> None: ...  # same as new()
    def open(self) -> None: ...
    def save(self) -> bool: ...  # False: cancelled or failed
    def save_as(self) -> bool: ...
```

`new`, `open` and exit offer to save unsaved changes first. A file that cannot be read, loaded or written is reported in a message box, and load warnings are shown after opening. A failed write leaves the path and the unsaved mark as they were.

`on_change` is called when `path` or `is_dirty` may have changed without a bus event, because `Project.save` fires none. While `PROJECT_LOADED` is delivered, `path` is still that of the previous project; `on_change` follows when it is up to date.

#### `geometry/ui/menubar.py`

`Menubar(root, bus, actions, left_panel, right_panel)` attaches these menus to the window:

| Menu | Items |
| -- | -- |
| File | New, Open…, Save, Save As…, Close, Exit |
| Edit | Undo, Redo, Delete, Options… |
| View | Refresh canvas, Fit to extent, Toggle grid, Toggle left panel, Toggle right panel |
| Help | About, Spec |

Undo and Redo follow `HISTORY_CHANGED`, Delete follows `SELECTION_CHANGED`, and Options is disabled until its dialog exists (#44).

**Keyboard shortcuts.** `bind_shortcuts(root, actions)` binds them to the main window, so they do not act through dialogs:

| Shortcut | Action | While a text field has focus |
| -- | -- | -- |
| `Ctrl+N`, `Ctrl+O`, `Ctrl+S` | New, Open, Save | Active |
| `Ctrl+Shift+S` | Save As | Active |
| `F5` | Refresh canvas | Active |
| `Ctrl++` (also `Ctrl+=`), `Ctrl+-` | Zoom in, zoom out | Active |
| `Ctrl+0` | Fit to extent | Active |
| `Ctrl+Z` | Undo | Left to the field |
| `Ctrl+Y`, `Ctrl+Shift+Z` | Redo | Left to the field |
| `Del` | Delete selection | Left to the field |
| `Esc` | Deselect | Left to the field |

Zoom and fit also work on the keypad, as does `Del`. `Ctrl+,` (Options) is not bound until #44, and `F1`, `F2` and `F3` (canvas tabs) are not bound until #64.

#### `geometry/ui/toolbar.py`

`AppToolbar(parent, bus, commands)` shows Open, Save, Undo, Redo, Refresh canvas, Pan, Zoom to rectangle and Options as icon buttons with tooltips. `commands` is a `ToolbarCommands` dataclass; `options=None` disables that button (#44). Undo and Redo follow `HISTORY_CHANGED`. The owner calls `show_stale(stale)`, which makes Refresh pulse with a badge, and `show_tool(tool)`, which shows Pan or Zoom as pressed.

#### `geometry/ui/status_bar.py`

`StatusBar(parent, project, bus, on_refresh)` shows the project title (cut off with an ellipsis, with the whole title in a tooltip), a dot for unsaved changes, the cursor position and, while the canvas is stale, a notice with a `Refresh` link. It reads the title and dirty flag on `CANVAS_STALE` and `PROJECT_LOADED`. The owner calls `refresh_project()` after a save, `show_cursor(position)` and `show_stale(stale)`.

#### `geometry/ui/tooltip.py` and `geometry/ui/icons.py`

`Tooltip(widget, text)` shows its text after 500 ms of hover or keyboard focus. `icon_png(name, size, color)` draws a toolbar icon with matplotlib as PNG data, so the wheel needs no image files.

### 9.2 `geometry/ui/canvas_tabs.py`

The controller is the only `EventBus` subscriber for the views. It drives them by method calls.

Implemented with the 2D tab only:

```python
class CanvasTabController(ttk.Notebook):
    def __init__(
        self,
        parent: tk.Misc,
        project: Project,
        bus: EventBus,
        on_cursor_move: Callable[[tuple[float, float] | None], None] | None = None,
        *,
        on_stale_change: Callable[[bool], None] | None = None,
        on_tool_change: Callable[[Literal["pan", "zoom"] | None], None] | None = None,
    ) -> None: ...

    @property
    def active_view(self) -> CanvasView: ...
    @property
    def min_width(self) -> int: ...  # of the view and the notebook border

    def teardown(self) -> None:
        """Unsubscribe from the bus and tear down the views. Safe to call again."""

    def destroy(self) -> None:
        """teardown(), then destroy the widget."""
```

| Trigger | Call on the view |
| -- | -- |
| `CANVAS_STALE` | `mark_stale()` |
| `SELECTION_CHANGED` | `blit_selection(obj_id)` |
| `PROJECT_LOADED` | `show_new_project()` |
| Tab changed | `redraw_if_stale()` on the active view |

The three callbacks are passed on to the 2D view (§8.1).

Planned (#64):

- Add the 3D tab (`CanvasView3D`) and the Slice tab (`SliceControlsFrame` above `CanvasViewSlice`), and `switch_to_2d/3d/slice()` for `F1`, `F2` and `F3`.
- Mark all three views stale on `CANVAS_STALE`, and forward selection to the active tab only.
- Wire the Apply button: `canvas_view_slice.apply_plane(slice_controls.build_plane())`. This is the only wiring between the two, which do not know each other.
- The 3D tab's cursor read-out has a Z value, so the `on_cursor_move` type has to widen.

### 9.3 `geometry/ui/slice_controls.py`

```python
class SliceControlsFrame(ttk.Frame):
    """Control strip above the Slice canvas.

    Does NOT hold a reference to CanvasViewSlice. Exposes build_plane() for
    CanvasTabController to call when Apply is pressed.

    Parameters
    ----------
    parent : tk.Widget
    project : Project
        Needed to auto-range the offset slider to scene extents.
    """

    def __init__(self, parent: tk.Widget, project: Project) -> None: ...

    def build_plane(self) -> SlicePlane:
        """Read current control state and return a SlicePlane.

        For Custom mode: reads a, b, c, d fields; normalizes (a,b,c) to unit
        length; raises ValueError with a user-visible message if the normal
        is the zero vector.
        """

    def _on_mode_changed(self) -> None:
        """Show/hide Custom coefficient fields. Update slider range."""
```

### 9.4 `geometry/ui/dialogs.py`

All 10 object-type forms live here. The base class pattern:

```python
class ObjectFormDialog(tk.Toplevel):
    """Base for all create/edit forms.

    Provides the shared skeleton: Name row, color/alpha rows, validate-on-keystroke,
    OK/Cancel buttons, modal grab.

    Subclasses implement _build_body() and _collect_result().
    """

    def __init__(
        self,
        parent: tk.Widget,
        project: Project,
        existing: GeoObject | None = None,  # None = create mode; object = edit mode
    ) -> None: ...

    def _build_shared_header(self) -> None:
        """Name entry (full width). Color picker(s) + alpha slider."""

    def _build_body(self) -> None:
        """Override in subclass: type-specific body widgets."""

    def _validate(self) -> bool:
        """Override in subclass: return True if all fields are valid."""

    def _collect_result(self) -> Command:
        """Override in subclass: build and return the appropriate Command."""

    def _on_ok(self) -> None:
        """Validate, collect command, execute via project.execute(), close."""

    def _on_cancel(self) -> None:
        """Close without executing."""
```

Concrete dialogs (one class each, all in `dialogs.py`):

- `PointFormDialog` — easting/northing/altitude fields + reference-point subcomponent + click-mode capture
- `LineFormDialog` — point A/B comboboxes + read-only direction/elevation display
- `PolygonFormDialog` — two tabs: `SelectPointsTab`, `EnterVerticesTab`
- `RayFormDialog` — origin + direction/elevation fields + click mode
- `VectorFormDialog` — two tabs: `OriginEndpointTab`, `LengthDirectionTab`
- `CircleFormDialog` — center + radius + click mode
- `BallFormDialog` — center + radius + click mode (radius = 3D distance)
- `CylinderFormDialog` — base center + radius + height + axis orientation section
- `SolidFormDialog` — ordered layers list with shape-type radios and reorder buttons
- `TangentFormDialog` — shape-type radio (Circle/Ball) + shape combobox + point combobox; Ball mode reveals direction/elevation fields

**Edit mode**: dialog title becomes `"Edit <type>"`, OK label becomes `"Save changes"`. All fields prefilled from the existing object.

### 9.5 `geometry/ui/cards.py`

Left-panel collapsible cards and the shared `ReferencePointWidget`.

```python
class ReferencePointWidget(ttk.Frame):
    """Reusable checkbox + combobox for reference-point offset mode.

    Used in: PointFormDialog, PolygonFileImportDialog, EnterVerticesTab.

    When checkbox is checked, combobox is enabled and (E,N,Z) inputs are
    interpreted as deltas. When unchecked, combobox is disabled and inputs
    are absolute UTM. The combobox lists all Points by "id — name (E, N)".

    If the scene has no Points, the checkbox is disabled with tooltip
    "Create a point first to enable relative offsets".
    """

    def __init__(self, parent: tk.Widget, project: Project) -> None: ...

    @property
    def is_active(self) -> bool: ...

    @property
    def reference_point(self) -> Point | None:
        """Returns the selected Point, or None if checkbox is unchecked."""

class CollapsibleCard(ttk.Frame):
    """Disclosure widget with a chevron header and collapsible body."""

    def __init__(self, parent: tk.Widget, title: str) -> None: ...
    def toggle(self) -> None: ...

class LeftCardsPanel(ttk.Frame):
    """Stacks the four collapsible cards in the left column.

    Cards: Create objects, Import, Calculations, Measurements.
    Each card's buttons open the corresponding dialog or run the calculation.

    The Measurements card includes "Angle at Vertex (3-pt)", which opens a small
    dialog with three ordered Point comboboxes (A = first arm, B = vertex,
    C = second arm) and calls geometry.three_point_azimuth_elevation(a, b, c).
    The result row shows azimuth (altitude ignored) and elevation = elev(BC) -
    elev(BA) in the user's direction units, with an "order matters (A-B-C !=
    C-B-A)" hint. No object is created.
    """

    def __init__(self, parent: tk.Widget, project: Project, bus: EventBus) -> None: ...
```

### 9.6 `geometry/ui/properties_panel.py`

```python
class PropertiesPanel(ttk.Frame):
    """Right-panel display of the currently selected object's properties.

    Subscribes to SELECTION_CHANGED. On change: looks up the object in
    project.objects, rebuilds type-specific property rows, and auto-computes
    measurements for objects that show them automatically.

    Auto-shown measurements by type:
    - Polygon: area, perimeter (cheap; always shown when selected)
    - Circle: area, circumference
    - Ball: volume, surface area
    - Cylinder: volume, lateral area, total area
    - Solid: volume, centroid, lateral area, total area (Mirtich pass)
    """

    def __init__(self, parent: tk.Widget, project: Project, bus: EventBus) -> None: ...

    def _on_selection_changed(self, obj_id: str | None) -> None:
        """Rebuild the panel for the newly selected object (or clear if None)."""

    def _build_for(self, obj: GeoObject) -> None:
        """Dispatch to type-specific builder."""

    def _inline_edit_commit(self, obj_id: str, field: str, value) -> None:
        """Fires a ModifyObjectCommand for inline Name/color edits."""
```

______________________________________________________________________

## 10. Layer Rules and Import Graph

```text
┌──────────────────────────────────────────────────────┐
│  ui/    (tkinter widgets)                            │
│  canvas/ (matplotlib)    ← NO import from ui/        │
├──────────────────────────────────────────────────────┤
│  project.py  (coordinator)                           │
├──────────────────────────────────────────────────────┤
│  services/   (geometry, validation, commands,        │
│               recompute, render, dep_graph, slice)   │
├──────────────────────────────────────────────────────┤
│  models/     (pure dataclasses; no logic)            │
├──────────────────────────────────────────────────────┤
│  persistence/    utils/                              │
└──────────────────────────────────────────────────────┘
```

Enforced rules:

- `services/` imports only `models/` and `utils/`. Never `tkinter`, never `matplotlib`.
- `persistence/` imports only `models/` and `utils/`.
- `canvas/` imports `services/`, `models/`, `utils/`, `project.py`. Never `ui/`.
- `ui/` imports `canvas/`, `services/`, `persistence/`, `models/`, `utils/`, `project.py`.
- `project.py` imports `services/`, `persistence/`, `models/`, `utils/`. Never `tkinter`, never `matplotlib`.
- `models/` imports only `utils/` and Python stdlib.
- `utils/` imports only Python stdlib and `numpy`.

**The canvas↛ui cycle prevention**: `SliceControlsFrame` knows nothing about `CanvasViewSlice`. The Apply button's `command=` callback is `lambda: canvas_view_slice.apply_plane(slice_controls.build_plane())`, to be set in `CanvasTabController` with the Slice tab (#64). This is the only wiring point; it lives in `ui/canvas_tabs.py` which is in `ui/` and is allowed to import both.

______________________________________________________________________

## 11. Dependency Graph Edge Table (full, all 10 types)

| Object type | Forward edges (`_deps[obj_id]`) | Cascade note |
| -- | -- | -- |
| Point | `set(parent_ids)`, or `∅` for an ordinary point | Deleting a Point cascades to all dependents |
| Line | `{point_a_id, point_b_id}` | Deleting a Line cascades to its intersection Points |
| Polygon | `set(point_ids)` | Deleting a Polygon cascades to any Solid referencing it and to its intersection Points |
| Ray | `{origin_id}` |  |
| Vector | `{origin_id}` ∪ (`{endpoint_id}` if set) |  |
| Circle | `{center_id}` | Deleting a Circle cascades to Tangents with shape_type="circle" |
| Ball | `{center_id}` | Deleting a Ball cascades to Tangents with shape_type="ball" |
| Cylinder | `{base_center_id}` | No dependents beyond the base center |
| Solid | `set(layers)` (all Polygon and Point IDs) | No objects depend on Solid |
| Tangent | `{shape_id, point_id}` | shape_id is the Circle or Ball ID |

______________________________________________________________________

## 12. Build Sequence for a Fresh Implementer

Implement in this order; each phase depends only on phases before it.

### Phase 1 — Foundation (no deps)

- [x] `geometry/utils/constants.py` — add `EPS_ALTITUDE`, `EPS_VOLUME`
- [x] `geometry/utils/angles.py` — already complete; no changes
- [x] `geometry/utils/id_factory.py` — add `parse_id` and the 18-digit limit (§4.3)
- [x] `geometry/utils/events.py` — already complete; no changes
- [x] `geometry/utils/version.py` — `APP_VERSION`

### Phase 2 — Models

- [x] `geometry/models/common.py` — rename `DirectedObject` → `ElevatedObject` (no alias); add `elevation` field
- [x] `geometry/models/point.py` — add required `altitude: float` field (no constructor default; loader injects 0.0)
- [x] `geometry/models/line.py` — replace base class reference
- [x] `geometry/models/ray.py` — replace base class reference
- [x] `geometry/models/vector.py` — replace base class reference
- [x] `geometry/models/tangent.py` — replace base class; replace `circle_id` → `shape_id`+`shape_type`
- [x] `geometry/models/polygon.py` — no change
- [x] `geometry/models/circle.py` — no change
- [x] `geometry/models/ball.py` — NEW
- [x] `geometry/models/cylinder.py` — NEW
- [x] `geometry/models/solid.py` — NEW
- [x] `geometry/models/slice_plane.py` — NEW
- [x] `geometry/models/__init__.py` — update exports

### Phase 3 — Services (geometry engine)

- [ ] `geometry/services/geometry.py` — update `distance()` to 3D; update `vector_endpoint()` to 3D with `el`; add `_xyz()`, `elevation()`, all new 3D functions (Ball, Cylinder, Solid, convex_hull_3d, measurements); convex skull (#111) and part of the Solid measures (#113) remain
- [x] `geometry/services/validation.py` — full implementation (all 7 public validators)
- [x] `geometry/services/dep_graph.py` — full implementation
- [x] `geometry/services/commands.py` — full implementation
- [x] `geometry/services/recompute.py` — dependency-order recompute (§5.7)
- [ ] `geometry/services/slice.py` — NEW; full implementation
- [ ] `geometry/services/render.py` — 2D builders done (#19); 3D builder (#62) and slice builder (#63) remain

### Phase 4 — Project + Persistence

- [x] `geometry/project.py` — full implementation
- [x] `geometry/persistence/schema.py` — version check + unknown-key extraction
- [x] `geometry/persistence/serializer.py` — full round-trip for all 10 types
- [x] `geometry/persistence/files.py` — read and atomically write the JSON file (§7.3)

### Phase 5 — Canvas

- [x] `geometry/canvas/canvas_view.py` — 2D flat blit canvas
- [x] `geometry/canvas/viewport.py` — extent arithmetic
- [ ] `geometry/canvas/canvas_view_3d.py` — NEW; 3D Axes3D canvas
- [ ] `geometry/canvas/canvas_view_slice.py` — NEW; Slice blit canvas + `apply_plane()`
- [ ] `geometry/canvas/interaction.py` — click-capture state machine

### Phase 6 — UI

- [ ] `geometry/ui/canvas_tabs.py` — NEW; `CanvasTabController` wiring all three tabs; the 2D tab is done, 3D and Slice remain (#64)
- [ ] `geometry/ui/slice_controls.py` — NEW; `SliceControlsFrame`
- [x] `geometry/ui/main_window.py` — three-column layout and wiring
- [x] `geometry/ui/actions.py`, `project_files.py` — user actions and file commands
- [x] `geometry/ui/menubar.py` — menus and keyboard shortcuts (#23); `Ctrl+,` waits for #44, `F1`–`F3` for #64
- [x] `geometry/ui/toolbar.py`, `tooltip.py`, `icons.py` — toolbar (#24)
- [x] `geometry/ui/status_bar.py` — status bar (#25)
- [x] `geometry/ui/error_report.py` — message box for unhandled errors
- [x] `geometry/ui/side_panel.py` — collapsible side column
- [ ] `geometry/ui/cards.py` — `ReferencePointWidget`, collapsible cards, left panel
- [ ] `geometry/ui/dialogs.py` — all 10 object forms + import dialogs + cascade-delete dialog
- [ ] `geometry/ui/properties_panel.py` — auto-measurements per type

### Phase 7 — Tests (incrementally alongside each phase)

- [x] `tests/test_models.py` — dataclass construction, defensive copy, type guard
- [x] `tests/test_utils.py` — angle conversions, ID factory, event bus
- [x] `tests/test_geometry.py` — update for 3D `distance()`, 3D `vector_endpoint()`, new functions
- [x] `tests/test_validation.py` — all 7 validators
- [x] `tests/test_dep_graph.py` — register/unregister/transitive BFS
- [x] `tests/test_commands.py` — undo/redo for each command class
- [ ] `tests/test_slice.py` — plane membership, segment intersection, project_to_plane_axes
- [x] `tests/test_viewport.py`, `test_canvas_view.py`, `test_canvas_tabs.py`, `test_main_window.py`, `test_main.py` — canvas, window and entry point
- [x] `tests/test_actions.py`, `test_error_report.py`, `test_files.py`, `test_menubar.py`, `test_project_files_ui.py`, `test_status_bar.py`, `test_toolbar.py`, `test_tooltip.py` — actions, files and window parts
- [x] `tests/test_serializer.py` — round-trip all 10 types; unknown-key passthrough; altitude/elevation default-injection on load

______________________________________________________________________

## 13. Risks, Edge Cases, and Open Problems

### 13.1 Zero-length vector

`vector_endpoint()` with `length=0` produces the origin point as the endpoint. Validation in `VectorFormDialog` must reject `length <= 0`. The geometry module does not guard against it (documented in the `vector_endpoint` docstring as a caller responsibility, same as the existing 2D version).

### 13.2 Vertical cylinder azimuth degeneracy

When `axis_mode = "vertical"`, `axis_azimuth` is meaningless. The model stores it as `0.0`; the form hides the azimuth field. `cylinder_axis_vector()` must short-circuit to `(0, 0, 1)` when `axis_mode == "vertical"`, never computing `sin(axis_azimuth) * cos(axis_elevation)` which would return `0*cos(π/2)` — a numerically fragile path.

### 13.3 Ball cross-section outside radius

`ball_cross_section_radius(r, d)` returns `None` when `|d| > r`. The Slice renderer must skip the ball entirely in this case rather than passing a negative radicand to `sqrt`. The caller checks for `None` before emitting a `SliceGeometry`.

### 13.4 Custom slice-plane normalization

The `SliceControlsFrame.build_plane()` must normalize `(a, b, c)` before constructing `SlicePlane`. If `sqrt(a²+b²+c²) == 0` (all zeros), raise `ValueError` with a user-visible message. Never silently construct a `SlicePlane` with a zero normal — the `EPS_ALTITUDE` tolerance only holds when the normal is unit length.

### 13.5 Polygon winding under 2D projection of 3D points

All existing polygon operations (CCW winding, signed area, convexity, simplicity) operate on `(easting, northing)` only — they ignore altitude. This is correct and intentional. However, a polygon whose points have varying altitudes will render as a non-planar quadrilateral in the 3D view. GeoSketch does not enforce planarity for Polygon objects; that constraint applies only to the vertical-prism measurement (which explicitly documents that "area" is the 2D shoelace area). The Solid type is the correct model for arbitrary 3D planar faces.

### 13.6 Tangent `shape_type` dispatch

`Tangent` binds to a Circle or a Ball, distinguished only by `shape_type`. Every consumer must branch on it: validation (`validate_circle_tangent_point` vs `validate_ball_tangent_point`/`validate_ball_tangent_perpendicular`), the geometry that computes/redraws the tangent line, and the properties panel. A `shape_type` that disagrees with the actual type of `shape_id` (e.g. `shape_type="ball"` pointing at a `ci_` ID) is a corrupt object — load validation must verify `objects[shape_id].type == shape_type` and reject the file otherwise. `circle_id` is not part of the current schema. The loader reads a Tangent that has `circle_id` and neither `shape_id` nor `shape_type` as a tangent to that Circle, and `save()` writes the current keys.

### 13.7 3D convex hull — coplanar degenerate case

`scipy.spatial.ConvexHull` (QHull — the Quickhull algorithm, Barber et al. 1996; §14) raises `QhullError` if all input points are coplanar in 3D, but it raises the same error for unrelated precision failures. `convex_hull_3d()` therefore checks the rank of the mean-centred coordinates first (the largest point extent along each principal axis against `EPS_DISTANCE`) and reports the outcome in the returned `HullFallback`:

- **Rank 3** — a real hull (`NONE`). If QHull still rejects the set, a warning is logged and the points are flattened onto their best-fit plane (`QHULL_FAILURE`).
- **Rank 2** — a degenerate Solid (`COPLANAR`): the 2D hull, taken in the points' own plane so that vertical and sloped planes work, stored as two identical Polygon layers. The ring is CCW in `(E, N)`, except that a vertical plane has no `(E, N)` winding. (Rank-3 hull facets are instead wound outward.)
- **Rank below 2** — collinear or coincident points; raises `ValueError`.

The degenerate Solid has zero volume — detected via `validate_solid_non_degenerate(volume)` against `EPS_VOLUME` (`|volume| < EPS_VOLUME`). This is a recognized, correct outcome rather than a crash, but it should be surfaced to the user with a warning dialog rather than silently creating an invisible zero-extent Solid.

### 13.8 Solid Mirtich algorithm — winding order for B-rep faces

The Mirtich (1996) algorithm (§14) requires consistent outward-facing normals on all faces of the closed B-rep. When building the B-rep from the layer stack: the top cap uses the polygon's CCW order (as stored, facing upward); the bottom cap reverses the winding (to face downward); lateral faces are wound from the correspondence between adjacent layer vertices. A sign error in any face normal flips the contribution of that face and produces a wrong volume. Test with a unit cube (known volume = 1) and a tetrahedron (volume = base_area * height / 3).

Adjacent rings are matched in two separate steps, each done once per ring:

1. **Winding.** The first polygon ring is made CCW in `(E, N)`; each later one is reversed if its 3D normal opposes the ring below. `(E, N)` winding alone is not enough: two near-vertical layers leaning opposite ways are both CCW there but wind oppositely around the solid. **Limit:** adjacent layers must turn by less than 90° relative to each other. At or beyond a right angle the relative winding is ambiguous, and the closed but folded shell gives a wrong volume without an error. Split a sharper bend with an intermediate layer.
2. **Start vertex.** The ring is rotated to the closest match with the ring below. Closeness must never decide winding.

The caps and both neighbouring bands must all use that same matched ring; otherwise the shell is left open and the volume is silently wrong. A non-planar lateral quad is split along the diagonal from its first vertex, for both volume and area. A non-planar cap is split the same way for volume (the top cap from the vertex matched to the first layer's first vertex), but total surface area counts its projected (Newell) area.

**Not yet implemented**, although `spec/MVP.md` promises measures for any solid. Both cases currently raise `ValueError`:

- Adjacent polygon layers with different vertex counts, for which the spec calls for triangulated fan faces. When added, that triangulation must also produce consistent outward normals.
- A Solid from a rank-3 `convex_hull_3d()`. Its `layers` hold hull facets, not cross-sections, so the `solid_*` functions detect and reject it.

`convex_hull_3d()` also deviates from `spec/MVP.md` on input size: the spec offers the 3D hull from 3 points, while the function requires at least 4 distinct point IDs, since 3 points can only give a flat Solid.

### 13.9 EventBus listener retention

The `EventBus` holds subscribers strongly (confirmed by implementation). UI components that subscribe in `__init__` must call `bus.unsubscribe(event, handler)` in their teardown path. Canvas views do not subscribe. `Menubar`, `AppToolbar` and `StatusBar` subscribe and unsubscribe in `destroy()`. `CanvasTabController.teardown()` unsubscribes and calls `teardown()` on its views (only the 2D view so far); `MainWindow.close()` destroys the window, and `CanvasTabController.destroy()` calls `teardown()`. Failure to unsubscribe causes dead-widget callbacks after tkinter destroys the widget, producing `TclError` on the next event fire.

### 13.10 `horizontal_unit_vector()` is 2D — intentional

`horizontal_unit_vector(obj)` (renamed from `direction_unit_vector`) returns a 2D `(e, n)` unit vector. It is used by `ray_polygon_distance()`, which is a 2D operation (ray-polygon in the horizontal plane), and by the 2D render builders. For the 3D view, rays are rendered using `(sin(az)*cos(el), cos(az)*cos(el), sin(el))` — this computation will live in `build_3d_instructions()` (#62) and will not go through `horizontal_unit_vector()`. Do not change `horizontal_unit_vector()` to 3D; doing so would break the 2D ray-polygon distance calculation and the 2D builders.

### 13.11 `distance()` is now 3D — test impact

The existing test suite for `geometry.py` calls `distance()` on Points without altitude. After the change, those calls still pass because `altitude` defaults to `0.0` and `sqrt(Δe² + Δn² + 0²) == sqrt(Δe² + Δn²)`. No test changes are required for existing test cases, but new test cases must verify the 3D formula with non-zero altitudes.

### 13.12 `convex_hull_3d` allocates new Polygon IDs

`convex_hull_3d()` accepts the `IDFactory` as a parameter and calls `next_id()` internally to mint the required Polygon and Solid IDs. This is the one permitted case where a service function mints IDs rather than the command layer. It is the correct choice here because the number of hull facets is not known until QHull runs; requiring the caller to pre-allocate would force either a double-QHull pass (count facets, allocate, compute) or a complicated count-then-allocate-then-pass protocol. `IDFactory` lives in `utils/`, so this injection is legal under the layer rules (services may import `utils/`). Callers (command layer) pass `project.id_factory` as the argument.

______________________________________________________________________

## 14. Algorithm references (local copies)

The non-trivial geometric algorithms are backed by papers stored in `docs/articles/`. Each link is relative to this document (which lives in `docs/`).

| Algorithm | Used by | Role | Paper (local) |
| -- | -- | -- | -- |
| **Quickhull** — Barber, Dobkin & Huhdanpaa 1996 | `convex_hull` (2D) and `convex_hull_3d` (3D), via `scipy.spatial.ConvexHull` (QHull is the Quickhull implementation) | Primary | [The Quickhull Algorithm for Convex Hulls](articles/The%20Quickhull%20Algorithm%20for%20Convex%20Hulls.pdf) |
| **Polyhedral mass properties** — Mirtich 1996 | `solid_volume_centroid` (B-rep → divergence-theorem pass; see §13.8) | Primary | [Fast and accurate computation of polyhedral mass properties](articles/Fast%20and%20accurate%20computation%20of%20polyhedral%20mass%20properties.pdf) |
| **Stable polygon/polyhedron form factor** — Wuttke 2021 | `solid_volume_centroid` | Volume **cross-check only** (Eq. 22), not the primary computation | [Numerically stable form factor of any polygon and polyhedron](articles/Numerically%20stable%20form%20factor%20of%20any%20polygon%20and%20polyhedron.pdf) |

Two further algorithms are cited in the spec/design but have **no local paper** in `docs/articles/` (noted so the gap is explicit):

- **Convex skull / potato-peeling** — Chang & Yap 1986 (O(n⁷) exact); cited for the 2D convex-skull operation, which ships as an approximation in v1.0. No local copy.
- **CudaHull** — Stein, Geva & El-Sana 2012; referenced only as a future GPU option, not implemented. No local copy.

______________________________________________________________________

The above is the complete implementation design document.

**Files directly referenced**:

- `/home/david/VS Code Projects/Geometry/geometry/models/common.py` — `ElevatedObject` replaces `DirectedObject`; `elevation` field added
- `/home/david/VS Code Projects/Geometry/geometry/models/point.py` — required `altitude: float` added after `northing` (no default; loader/form supply 0.0)
- `/home/david/VS Code Projects/Geometry/geometry/models/tangent.py` — `circle_id` → `shape_id` + `shape_type`; base class → `ElevatedObject`
- `/home/david/VS Code Projects/Geometry/geometry/models/__init__.py` — exports Ball, Cylinder, Solid, SlicePlane
- `/home/david/VS Code Projects/Geometry/geometry/utils/constants.py` — `EPS_ALTITUDE = 1e-6`, `EPS_VOLUME = 1e-9` added
- `/home/david/VS Code Projects/Geometry/geometry/services/geometry.py` — `distance()` goes 3D; `vector_endpoint()` gains `el` param; ~12 new functions
- `/home/david/VS Code Projects/Geometry/geometry/services/validation.py` — full implementation from stub
- `/home/david/VS Code Projects/Geometry/docs/geo-sketch-design.md` — this document supersedes it (do not delete the old file; it is referenced by existing issues)

**New files to create**:

- `/home/david/VS Code Projects/Geometry/geometry/models/ball.py`
- `/home/david/VS Code Projects/Geometry/geometry/models/cylinder.py`
- `/home/david/VS Code Projects/Geometry/geometry/models/solid.py`
- `/home/david/VS Code Projects/Geometry/geometry/models/slice_plane.py`
- `/home/david/VS Code Projects/Geometry/geometry/services/slice.py`
- `/home/david/VS Code Projects/Geometry/geometry/services/recompute.py`
- `/home/david/VS Code Projects/Geometry/geometry/canvas/canvas_view_3d.py`
- `/home/david/VS Code Projects/Geometry/geometry/canvas/canvas_view_slice.py`
- `/home/david/VS Code Projects/Geometry/geometry/ui/canvas_tabs.py`
- `/home/david/VS Code Projects/Geometry/geometry/ui/slice_controls.py`
- `/home/david/VS Code Projects/Geometry/docs/implementation-design.md` (this document, to be saved verbatim)
