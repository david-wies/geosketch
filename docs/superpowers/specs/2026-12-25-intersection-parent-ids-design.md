# Parent IDs on intersection points (#108)

Status: approved 2026-12-25.

## Goal

A point created by an intersection remembers the two objects that produced it. It is deleted with them and follows them when they change. When it can no longer follow, the user decides what happens.

This settles the model and JSON format before the serializer (#17). The intersection dialogs (#41) and the prompt window are built later.

## Field

`Point.parent_ids: tuple[str, str] | None = None`

- `None` means an ordinary point.
- Otherwise it holds two different IDs: line and line, line and polygon, or polygon and polygon. Ray and polygon gives a distance, so it creates no point.
- `deps_for_type` returns both IDs, so the existing cascade delete and undo cover these points.
- `parent_ids` joins `REFERENCE_FIELDS`, so `ModifyObjectCommand` refuses to change it.

## JSON

`parent_ids` is written inside `properties` and left out for ordinary points:

```json
"properties": {
  "easting": 123470.0,
  "northing": 4567910.0,
  "altitude": 0.0,
  "parent_ids": ["ln_001", "pg_001"]
}
```

Loading fails if a parent is missing, has the wrong type, or is part of a cycle. Saved coordinates are trusted and not recomputed.

## Normal case: the intersection still exists

The point is recomputed in the same command as the edit, without a prompt, and one undo restores everything. Its altitude is kept, because intersections are 2D.

When the parents cross several times, all their crossings before the edit are matched to all their crossings after it, by smallest total distance. Each point then follows the old crossing it sits on. Matching every old crossing, not only those that have a point, is what shows that a crossing is gone: otherwise its point would jump to an unrelated one. Points at the same position follow the same crossing. Extra crossings create no new points.

A crossing must not depend on rounding. A line through a polygon's corner, or along one of its edges, still meets that corner or edge when some other vertex moves.

## When the user is asked

1. **An edit makes an intersection disappear**, for example two lines become parallel.
2. **The user moves an intersection point itself** in easting or northing. Changing only its altitude needs no prompt.

The prompt names every point that would lose its intersection and every object built on those points.

| Choice | Result |
| -- | -- |
| **Move** | The move happens and every object that uses the moved point updates. A point that lost its intersection becomes an ordinary point: `parent_ids` is cleared, and it stays at its last position, or goes to the requested position if it is the point being moved. Objects built on it are kept |
| **Create new point** | The original point and all its objects stay unchanged. A new ordinary point, with no parents, is created at the requested position |
| **Cancel** | Nothing changes |

The new point copies the colour, alpha and visibility, and its name is the original name plus `_new`. Move and Create new point are each one undo step.

Editing a polygon's vertex list can also remove an intersection. No point is being moved there, so the prompt offers only Apply and Cancel.

A move that would break a tangent or collapse a vector is still rejected, as today.

## Changes to existing code

- **`MovePointCommand`** recomputes dependents in ID order, against a store where only the moved point is updated. It must work in dependency order and feed each result into the next. It must also update the dependency graph when a point loses its parents, and restore it on undo.
- **`line_polygon_intersections`** can miss a corner that the line touches, and return a point in the middle of an edge that the line follows, because it has no tolerance. It must accept a vertex within `EPS_DISTANCE` of the line, and return both ends of an edge that lies on the line.
- **`ModifyPolygonVerticesCommand`** recomputes no dependents today. It must update intersection points and everything built on them. Like a move, it must update the dependency graph for points that lose their parents, and restore it on undo. It must also reject a vertex that depends on the polygon itself, because that is a cycle.
- **Asking the user** stays out of the services. By default a command raises an error that lists the affected points and changes nothing. The UI shows the prompt, then either repeats the command with an explicit "detach" option, or runs `CreateObjectCommand` for the new point. Tests can cover all of this without a window.
- **`spec/MVP.md`** and the design docs gain the field, its JSON form and the rules above.

## Approaches considered

| Approach | Trade-off |
| -- | -- |
| **Ask the user (chosen)** | Nothing is lost silently, but the edit takes one more step |
| Always reject the move | Matches tangents and vectors, but blocks a move the user may want |
| Delete the point | The move always works, but a small move can remove objects built on the point |
| Keep the point with a stale flag | Nothing is blocked, but a wrong position stays on screen and needs an extra saved field |

## Tests

- Cascade delete from either parent, with undo and redo.
- Recompute through a chain: point, line, intersection point, then a line built on it.
- Several crossings: the count stays the same, grows and shrinks. A point whose crossing vanishes is lost, even when other crossings remain.
- A line through a corner or along an edge, at UTM scale, while another vertex moves.
- Lost intersection and direct move, each with Move, Create new point and Cancel, including undo and redo.
- Polygon vertex edit: recompute, objects built on the points, lost intersection with undo and redo, and cycle rejection.

JSON round-trip and load errors are tested in #17.
