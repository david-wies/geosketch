# Headless core: project coordinator and persistence

Covers #12, #17, #51 and #18, the rest of milestone M1.

## Goal

A scene of all 10 object types can be created, saved, loaded, edited, deleted with its cascade and undone, without a window.

`docs/implementation-design.md` §6 and §7 already describe the modules. This document settles what they leave open. The two must agree when the work is done.

## Modules

| Module | Holds | May import |
| -- | -- | -- |
| `geometry/persistence/schema.py` | Version check, unknown-key split, load errors | Standard library only |
| `geometry/persistence/serializer.py` | `ProjectMetadata`, `UnknownKeys`, `ProjectData`, `save`, `load` | `schema`, `models/`, `utils/` |
| `geometry/project.py` | `Project` | `services/`, `persistence/`, `models/`, `utils/` |

## Schema

```python
CURRENT_VERSION = "1.1"

class ProjectFormatError(ValueError): ...    # the file cannot be loaded
class VersionError(ProjectFormatError): ...  # its version is missing, malformed or incompatible

def check_version(data: Mapping[str, Any]) -> Literal["ok", "warn"]: ...
def extract_unknown_keys(
    raw_obj: Mapping[str, Any], known_top_level: Collection[str], known_properties: Collection[str]
) -> tuple[dict[str, Any], dict[str, Any]]: ...
```

- `check_version` takes the whole document and returns a value, as #18 asks. A different major version raises `VersionError` with a message that contains `incompatible major version`.
- A version is a string of the form `<major>.<minor>`. Anything else raises `VersionError`.
- Everything `load` rejects raises `ProjectFormatError`, so the UI catches one type. The message names the object ID, its position in the list if it has no usable ID, or the part of the document, and is cut to 500 characters. Errors from the model constructors are wrapped and chained.

## Serializer

```python
@dataclass
class UnknownKeys:
    top_level: dict[str, Any]
    properties: dict[str, Any]

@dataclass
class ProjectData:
    objects: dict[str, GeoObject]
    metadata: ProjectMetadata
    unknown_keys: dict[str, UnknownKeys]      # per object ID
    unknown_objects: list[dict[str, Any]]     # raw objects of unknown types
    unknown_top_level: dict[str, Any]         # unknown keys of the document
    unknown_metadata: dict[str, Any]          # unknown keys of the metadata block
    version: str                              # version that save() writes
    warnings: list[str]                       # for the user; not saved, ignored by ==
```

Every field after `metadata` has a default.

- **Version written on save.** A file with a higher minor version keeps that version, because its newer content is still in it. An older or equal version becomes `CURRENT_VERSION`.
- **`lastModified`.** `save(data)` sets `data.metadata.last_modified` to the current UTC time and then writes it. The record and the file therefore agree, and `load(save(data)) == data`, apart from `unknown_keys` of deleted objects, which stay in memory for undo but are not written. If `save` raises, the record is unchanged.
- **Check on save.** `save` passes its result through `load` and raises `ValueError` if `load` rejects it. A corrupt object is then reported while the project is still open and unsaved. Values of the wrong type are not converted, so the check sees them.
- **Numbers.** `save` writes coordinates, angles, lengths and `alpha` as plain `float`, and flags as plain `bool`. NumPy scalars never reach the output, and `100` and `100.0` are saved the same way.
- **Value types.** `load` rejects values of the wrong JSON type, such as a number for a name, a string for a coordinate or `true` for a radius. The models do not check all of these.
- **Defaults.** An absent or null `altitude` or `elevation` becomes 0.0. An absent or null `parent_ids` means an ordinary point. An absent `endpoint_id` means the same as null, which is how it is saved. An absent `description` becomes empty. Every other known key is required.
- **Old Tangents.** A Tangent with `circle_id` and neither `shape_id` nor `shape_type` is read as a tangent to that Circle (`spec/MVP.md` §Tangent). It is saved with the new keys.
- **IDs.** Every ID, including that of an unknown object, must match `<letters>_<positive int>`, with at most 18 digits, and be unique in the file. A known object must also have the prefix of its type.
- **References.** Every referenced ID must exist and have the right type: a Point for point references, the type in `shape_type` for a Tangent, a Polygon or Point for a Solid layer, and a Line or Polygon for a parent. Reference cycles are rejected at any depth, without recursion. An object of an unknown type cannot be referenced by a known one.
- **Geometry is trusted.** `load` does not recompute coordinates or directions and does not reorder vertices. Facets of a 3D hull are not counter-clockwise by design (#83).
- **Copies.** Unknown content is deep-copied on load and on save, so the raw dict, the record and the output share nothing that can change. Unknown content that could not be written as JSON again is rejected on load: `NaN` and `Infinity`, which Python's parser accepts, and nesting of 100 levels or more.
- **Unknown objects** follow the known ones in the saved list.

`persistence/` cannot import `services/`, so the serializer has its own table of reference fields. A test keeps it in step with `deps_for_type`.

## Project

```python
class Project:
    objects, metadata          # read-only properties over the current ProjectData
    selection: str | None      # read-only property; set by select()
    history: CommandHistory
    dep_graph: DependencyGraph
    id_factory: IDFactory
    bus: EventBus
    is_dirty: bool

    def __init__(self, bus: EventBus) -> None: ...
    def execute(self, cmd: Command) -> None: ...
    def undo(self) -> Command | None: ...
    def redo(self) -> Command | None: ...
    def select(self, obj_id: str | None) -> None: ...
    def get_objects_of_type(self, type_name: ObjectType) -> list[GeoObject]: ...
    def next_id(self, prefix: str) -> str: ...
    def new(self) -> None: ...
    def load(self, raw: dict[str, Any]) -> list[str]: ...
    def save(self) -> dict[str, Any]: ...
```

- **`execute`** calls `history.push(cmd)`, which applies the command and records it. `is_dirty` is set first, because the command fires the created, modified or deleted event itself. `CANVAS_STALE` comes last.
- **`undo` and `redo`** do the same through the history. They are new: calling the history directly would leave the project looking saved. With nothing to undo or redo they return `None` and change nothing.
- **A command that raises** also marks the project dirty and fires `CANVAS_STALE`. An event handler can raise after the store has changed, and a needless save prompt is better than lost work.
- **Changes do not nest.** While a change is in progress, `execute`, `undo`, `redo`, `new` and `load` raise `RuntimeError`, because the history is not up to date until its events have been delivered. `undo` and `redo` still return `None` when there is nothing to do. An event handler that wants to change the project schedules it for later.
- **Selection** must name an object in the store; `select` raises `KeyError` otherwise. If a command removes the selected object, `Project` clears the selection and fires `SELECTION_CHANGED` before `CANVAS_STALE`.
- **`load`** builds the record, the graph and the ID counters before it changes anything, so a rejected file leaves the open project as it was. It returns the warnings. The ID counters also skip the IDs of unknown objects.
- **`load` and `new`** replace all state first, then clear the history, fire `SELECTION_CHANGED` if something was selected, and fire `PROJECT_LOADED` last, even if an earlier handler raises. They replace the store and the graph, so a command built earlier must not be executed afterwards.
- **`save`** returns the dict and clears `is_dirty`. It does not write a file. A caller whose write fails must set `is_dirty` back to `True`.

## Changes to the commands

- **`ModifyObjectCommand`** builds the changed copy with the model's constructor, so an edit cannot install a value that the model rejects, such as a negative radius. It also rejects a value of a type that could not be saved, a change of `shape_type`, which belongs to `shape_id`, and a change of `is_convex`, which is derived from the vertices.
- **`CascadeDeleteCommand.undo`** fires its events after every object is back. A handler can follow any reference, and one that raises no longer makes the delete permanent. If the restore itself fails, the deleted objects are kept, so the undo can be repeated.
- **`Command.is_applied`** is new. A command sets it as soon as its change to the store and graph is complete, before it fires any event. `CommandHistory` moves commands between its stacks by this flag, not by whether an exception was raised. A change whose event handler raises therefore stays undoable, an undo stays redoable, and the handler's exception still reaches the caller. A command whose change fails and is rolled back leaves the history as it was.
- **`CommandHistory.push`** refuses a command that is already applied. Applying a delete twice would overwrite the only copies of the deleted objects.
- **`BulkImportCommand`** changes all objects first and fires the events afterwards. A handler that raises leaves the whole import in place, as one undoable step.

## Known limits

- An event handler that raises stops the rest of that event and the command's remaining object events, so other listeners can miss part of a change. The history, selection, `PROJECT_LOADED` and `CANVAS_STALE` events that follow still fire.
- References inside unknown content are not tracked. Deleting an object that only a newer application's object refers to leaves that reference dangling.

## Left out

Reading and writing files, the save prompt and showing the warnings belong to the UI (#22, #23).
