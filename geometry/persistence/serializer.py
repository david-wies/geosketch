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

"""Conversion between project contents and the JSON project format.

The models are flat dataclasses; the format in ``spec/MVP.md`` nests the
type-specific fields of each object under ``properties``. One table, ``_SPECS``,
describes that split for all ten types, and both :func:`save` and :func:`load`
work from it. This module handles dicts only and never touches a file.
"""

import math
import re
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from graphlib import CycleError, TopologicalSorter
from numbers import Real
from typing import Any, NamedTuple

import numpy as np

from geometry.models import (
    Ball,
    Circle,
    Cylinder,
    DirectionMode,
    DirectionUnits,
    GeoObject,
    Line,
    ObjectType,
    Point,
    Polygon,
    Ray,
    Solid,
    Tangent,
    Vector,
)
from geometry.persistence.schema import (
    CURRENT_VERSION,
    ProjectFormatError,
    check_version,
    extract_unknown_keys,
    shorten,
)
from geometry.utils.id_factory import parse_id

# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@dataclass
class ProjectMetadata:
    """The ``metadata`` block of a project file.

    Fields
    ------
    title : str
        User-visible project title.
    created : str
        Creation time, ISO 8601.
    last_modified : str
        Time of the last save, ISO 8601. Written as ``lastModified``.
    description : str
        Free text; empty by default.
    """

    title: str
    created: str
    last_modified: str
    description: str = ""


@dataclass
class UnknownKeys:
    """Keys of one object that this version does not know, kept for re-saving.

    Fields
    ------
    top_level : dict[str, Any]
        Unknown keys of the object itself.
    properties : dict[str, Any]
        Unknown keys of its ``properties`` block.
    """

    top_level: dict[str, Any]
    properties: dict[str, Any]


@dataclass
class ProjectData:
    """The contents of a project file.

    Fields
    ------
    objects : dict[str, GeoObject]
        Objects of the known types, keyed by ID.
    metadata : ProjectMetadata
        Title, description and timestamps.
    unknown_keys : dict[str, UnknownKeys]
        Unknown keys per object ID. Objects without any have no entry, and
        :func:`save` ignores entries whose object no longer exists.
    unknown_objects : list[dict[str, Any]]
        Raw objects of unknown types.
    unknown_top_level : dict[str, Any]
        Unknown keys of the document.
    unknown_metadata : dict[str, Any]
        Unknown keys of the metadata block.
    version : str
        Version that :func:`save` writes.
    warnings : list[str]
        Messages for the user from :func:`load`. Not saved, and ignored by ``==``.
    """

    objects: dict[str, GeoObject]
    metadata: ProjectMetadata
    unknown_keys: dict[str, UnknownKeys] = field(default_factory=dict)
    unknown_objects: list[dict[str, Any]] = field(default_factory=list)
    unknown_top_level: dict[str, Any] = field(default_factory=dict)
    unknown_metadata: dict[str, Any] = field(default_factory=dict)
    version: str = CURRENT_VERSION
    warnings: list[str] = field(default_factory=list, compare=False)


# ---------------------------------------------------------------------------
# Value converters
#
# Each decoder takes the raw value and a description of where it is, which opens
# the error message. Messages give the type of a bad value rather than its repr,
# because the repr of a huge integer or a deeply nested list can itself raise.
# ---------------------------------------------------------------------------


_HEX_COLOR = re.compile("#[0-9A-Fa-f]{6}")


def _wrong_type(where: str, expected: str, value: Any) -> ProjectFormatError:
    """Build the error for a value of the wrong JSON type."""
    return ProjectFormatError(f"{where} must be {expected}; got {type(value).__name__}")


def _decode_text(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise _wrong_type(where, "a string", value)
    return value


def _decode_color(value: Any, where: str) -> str:
    text = _decode_text(value, where)
    if _HEX_COLOR.fullmatch(text) is None:
        raise ProjectFormatError(f"{where} must be a color such as '#FF0000'")
    return text


def _decode_flag(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise _wrong_type(where, "true or false", value)
    return value


def _decode_number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _wrong_type(where, "a number", value)
    try:
        number = float(value)
    except OverflowError as exc:
        raise ProjectFormatError(f"{where} is too large") from exc
    if not math.isfinite(number):
        raise ProjectFormatError(f"{where} must be finite; got {number}")
    return number


def _decode_id_list(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise _wrong_type(where, "a list", value)
    return tuple(_decode_text(item, f"{where}[{index}]") for index, item in enumerate(value))


def _decode_direction_mode(value: Any, where: str) -> DirectionMode:
    text = _decode_text(value, where)
    try:
        return DirectionMode(text.lower())
    except ValueError as exc:
        raise ProjectFormatError(f"{where} must be 'azimuth' or 'angle'; got {text!r}") from exc


def _decode_direction_units(value: Any, where: str) -> DirectionUnits:
    text = _decode_text(value, where)
    try:
        return DirectionUnits(text.lower())
    except ValueError as exc:
        raise ProjectFormatError(f"{where} must be 'radians' or 'degrees'; got {text!r}") from exc


def _encode_flag(value: Any) -> Any:
    """Convert a NumPy flag; anything else is left for the check on save."""
    return bool(value) if isinstance(value, np.bool_) else value


def _encode_number(value: Any) -> Any:
    """Convert any real number to ``float``; the rest is left for the check on save."""
    return float(value) if isinstance(value, Real) and not isinstance(value, bool) else value


def _unchanged(value: Any) -> Any:
    return value


class _Codec(NamedTuple):
    """The two directions of one value conversion."""

    decode: Callable[[Any, str], Any]
    encode: Callable[[Any], Any]


_TEXT = _Codec(_decode_text, _unchanged)
_COLOR = _Codec(_decode_color, _unchanged)
_FLAG = _Codec(_decode_flag, _encode_flag)
_NUMBER = _Codec(_decode_number, _encode_number)
_ID_LIST = _Codec(_decode_id_list, list)
_DIRECTION_MODE = _Codec(_decode_direction_mode, lambda mode: DirectionMode(mode).value)
_DIRECTION_UNITS = _Codec(_decode_direction_units, lambda units: DirectionUnits(units).value)


# ---------------------------------------------------------------------------
# Per-type table
# ---------------------------------------------------------------------------

_REQUIRED: Any = object()


@dataclass(frozen=True)
class _Field:
    """One saved field; the JSON key and the model attribute share its name.

    Fields
    ------
    name : str
        JSON key and attribute name.
    codec : _Codec
        Conversion between the JSON value and the attribute.
    refs : tuple[ObjectType, ...]
        For a field that holds object IDs, the types it may refer to.
    default : Any
        Attribute value for an absent or null key. ``_REQUIRED`` if there is none.
    omit_none : bool
        Leave the key out of the file when the attribute is ``None``.
    """

    name: str
    codec: _Codec
    refs: tuple[ObjectType, ...] = ()
    default: Any = _REQUIRED
    omit_none: bool = False


@dataclass(frozen=True)
class _TypeSpec:
    """How one object type is saved.

    Fields
    ------
    cls : type[GeoObject]
        Model class.
    prefix : str
        ID prefix.
    colors : tuple[_Field, ...]
        Color fields, stored at the top level.
    properties : tuple[_Field, ...]
        Fields stored under ``properties``.
    """

    cls: type[GeoObject]
    prefix: str
    colors: tuple[_Field, ...]
    properties: tuple[_Field, ...]

    @property
    def top_level(self) -> tuple[_Field, ...]:
        """Top-level fields other than ``id`` and ``type``, in file order."""
        return (
            _Field("name", _TEXT),
            *self.colors,
            _Field("alpha", _NUMBER),
            _Field("visibility", _FLAG),
        )


def _point_ref(name: str) -> _Field:
    """Describe a required field that holds one Point ID."""
    return _Field(name, _TEXT, refs=("point",))


_POINT_COLORS = (_Field("color", _COLOR),)
_SHAPE_COLORS = (_Field("line_color", _COLOR), _Field("fill_color", _COLOR))
_DISPLAY_MODES = (
    _Field("direction_mode", _DIRECTION_MODE),
    _Field("direction_units", _DIRECTION_UNITS),
)
_BEARING = (
    _Field("direction", _NUMBER),
    _Field("elevation", _NUMBER, default=0.0),
    *_DISPLAY_MODES,
)

_SPECS: dict[str, _TypeSpec] = {
    "point": _TypeSpec(
        Point,
        "pt",
        _POINT_COLORS,
        (
            _Field("easting", _NUMBER),
            _Field("northing", _NUMBER),
            _Field("altitude", _NUMBER, default=0.0),
            _Field("parent_ids", _ID_LIST, refs=("line", "polygon"), default=None, omit_none=True),
        ),
    ),
    "line": _TypeSpec(
        Line, "ln", _SHAPE_COLORS, (_point_ref("point_a_id"), _point_ref("point_b_id"), *_BEARING)
    ),
    "polygon": _TypeSpec(
        Polygon,
        "pg",
        _SHAPE_COLORS,
        (_Field("point_ids", _ID_LIST, refs=("point",)), _Field("is_convex", _FLAG)),
    ),
    "ray": _TypeSpec(Ray, "ry", _SHAPE_COLORS, (_point_ref("origin_id"), *_BEARING)),
    "vector": _TypeSpec(
        Vector,
        "vc",
        _SHAPE_COLORS,
        (
            _point_ref("origin_id"),
            *_BEARING,
            _Field("length", _NUMBER),
            _Field("endpoint_id", _TEXT, refs=("point",), default=None),
        ),
    ),
    "circle": _TypeSpec(
        Circle, "ci", _SHAPE_COLORS, (_point_ref("center_id"), _Field("radius", _NUMBER))
    ),
    "ball": _TypeSpec(
        Ball, "ba", _SHAPE_COLORS, (_point_ref("center_id"), _Field("radius", _NUMBER))
    ),
    "cylinder": _TypeSpec(
        Cylinder,
        "cy",
        _SHAPE_COLORS,
        (
            _point_ref("base_center_id"),
            _Field("radius", _NUMBER),
            _Field("height", _NUMBER),
            _Field("axis_mode", _TEXT),
            _Field("axis_azimuth", _NUMBER),
            _Field("axis_elevation", _NUMBER),
            *_DISPLAY_MODES,
        ),
    ),
    "solid": _TypeSpec(
        Solid, "so", _SHAPE_COLORS, (_Field("layers", _ID_LIST, refs=("polygon", "point")),)
    ),
    "tangent": _TypeSpec(
        Tangent,
        "tg",
        _SHAPE_COLORS,
        (
            # ``_references`` narrows this to the type named by ``shape_type``.
            _Field("shape_id", _TEXT, refs=("circle", "ball")),
            _Field("shape_type", _TEXT),
            _point_ref("point_id"),
            *_BEARING,
        ),
    ),
}

_DOCUMENT_KEYS = frozenset({"version", "metadata", "objects"})
_METADATA_KEYS = frozenset({"title", "created", "lastModified", "description"})


class _Reference(NamedTuple):
    """One reference from an object: the field, the target ID and its allowed types."""

    field_name: str
    target_id: str
    allowed: tuple[ObjectType, ...]


def _references(obj: GeoObject) -> Iterator[_Reference]:
    """Yield every reference that ``obj`` holds."""
    for spec_field in _SPECS[obj.type].properties:
        value = getattr(obj, spec_field.name)
        if not spec_field.refs or value is None:
            continue
        allowed = spec_field.refs
        if isinstance(obj, Tangent) and spec_field.name == "shape_id":
            allowed = (obj.shape_type,)
        for target_id in (value,) if isinstance(value, str) else value:
            yield _Reference(spec_field.name, target_id, allowed)


# ---------------------------------------------------------------------------
# Save
# ---------------------------------------------------------------------------


def _with_unknown(known: dict[str, Any], unknown: dict[str, Any], where: str) -> dict[str, Any]:
    """Append a deep copy of ``unknown`` to ``known``; a known key wins a clash."""
    return known | {
        key: value for key, value in _copy_unknown(unknown, where).items() if key not in known
    }


def _encode_fields(obj: GeoObject, fields: tuple[_Field, ...]) -> dict[str, Any]:
    """Convert the given attributes of ``obj`` to JSON values."""
    encoded: dict[str, Any] = {}
    for spec_field in fields:
        value = getattr(obj, spec_field.name)
        if value is None and spec_field.omit_none:
            continue
        try:
            encoded[spec_field.name] = spec_field.codec.encode(value)
        except (OverflowError, TypeError, ValueError) as exc:
            raise ValueError(f"object {obj.id!r}: {spec_field.name}: {exc}") from exc
    return encoded


def _encode_object(obj: GeoObject, unknown: UnknownKeys | None) -> dict[str, Any]:
    """Convert one object to its entry in the ``objects`` list."""
    spec = _SPECS[obj.type]
    unknown = unknown or UnknownKeys({}, {})
    where = f"object {obj.id!r}"
    known = {
        "id": obj.id,
        "type": obj.type,
        **_encode_fields(obj, spec.top_level),
        "properties": _with_unknown(
            _encode_fields(obj, spec.properties), unknown.properties, where
        ),
    }
    return _with_unknown(known, unknown.top_level, where)


def utc_timestamp() -> str:
    """Return the current UTC time in the ISO 8601 form that project files use."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def save(data: ProjectData) -> dict[str, Any]:
    """Convert project contents to a JSON-compatible document.

    Numbers are written as plain ``float``, flags as plain ``bool`` and enum
    members as lowercase strings. Unknown content is written back as it was read,
    with unknown objects after the known ones. The result shares nothing mutable
    with ``data``.

    The document is passed through :func:`load` before it is returned, so an object
    that was corrupted in memory is reported now and not when the file is reopened.

    Parameters
    ----------
    data : ProjectData
        The contents to save. ``data.metadata.last_modified`` is set to the current
        UTC time, so ``load(save(data)) == data``, apart from ``unknown_keys`` of
        objects that no longer exist. If this function raises, ``data`` is unchanged.

    Returns
    -------
    dict[str, Any]
        The document: ``version``, ``metadata``, ``objects`` and any unknown keys.

    Raises
    ------
    ValueError
        If an object is stored under an ID other than its own, if a value cannot be
        converted, or if :func:`load` would reject the document.
        The message names the object or the part of the document.
    """
    for key, obj in data.objects.items():
        if key != obj.id:
            raise ValueError(f"object {obj.id!r} is stored under the ID {key!r}")
    now = utc_timestamp()
    metadata = {
        "created": data.metadata.created,
        "lastModified": now,
        "title": data.metadata.title,
        "description": data.metadata.description,
    }
    objects = [_encode_object(obj, data.unknown_keys.get(obj.id)) for obj in data.objects.values()]
    document = _with_unknown(
        {
            "version": data.version,
            "metadata": _with_unknown(metadata, data.unknown_metadata, "metadata"),
            "objects": objects
            + [
                _copy_unknown(raw_obj, f"object {raw_obj['id']!r}")
                for raw_obj in data.unknown_objects
            ],
        },
        data.unknown_top_level,
        "the project file",
    )
    load(document)
    data.metadata.last_modified = now
    return document


# ---------------------------------------------------------------------------
# Load
# ---------------------------------------------------------------------------


# Deepest nesting of unknown content. A fixed limit makes the result independent of
# how much of the interpreter's stack the caller has already used.
_MAX_NESTING = 100


def _copy_unknown(value: Any, where: str, depth: int = 0) -> Any:
    """Deep-copy unknown JSON content, rejecting what could not be written again.

    ``json.loads`` accepts ``NaN`` and ``Infinity``, but they are not valid JSON.
    """
    if isinstance(value, float) and not math.isfinite(value):
        raise ProjectFormatError(f"{where}: unknown content must be finite; got {value}")
    if not isinstance(value, (dict, list)):
        return value
    if depth == _MAX_NESTING:
        raise ProjectFormatError(f"{where}: unknown content is nested too deeply")
    if isinstance(value, dict):
        return {key: _copy_unknown(item, where, depth + 1) for key, item in value.items()}
    return [_copy_unknown(item, where, depth + 1) for item in value]


def _require(raw: dict[str, Any], key: str, where: str) -> Any:
    """Return ``raw[key]``, or raise ``ProjectFormatError`` if it is absent."""
    if key not in raw:
        raise ProjectFormatError(f"{where}: {key} is missing")
    return raw[key]


def _decode_fields(raw: dict[str, Any], fields: tuple[_Field, ...], where: str) -> dict[str, Any]:
    """Convert the given keys of ``raw`` to attribute values."""
    decoded: dict[str, Any] = {}
    for spec_field in fields:
        name = spec_field.name
        if spec_field.default is not _REQUIRED and raw.get(name) is None:
            decoded[name] = spec_field.default
        else:
            value = _require(raw, name, where)
            decoded[name] = spec_field.codec.decode(value, f"{where}: {name}")
    return decoded


def _decode_metadata(raw: Any) -> tuple[ProjectMetadata, dict[str, Any]]:
    """Return the metadata and a copy of its unknown keys."""
    if not isinstance(raw, dict):
        raise _wrong_type("metadata", "a JSON object", raw)

    def text(key: str) -> str:
        return _decode_text(_require(raw, key, "metadata"), f"metadata: {key}")

    metadata = ProjectMetadata(
        title=text("title"),
        created=text("created"),
        last_modified=text("lastModified"),
        description=text("description") if "description" in raw else "",
    )
    unknown = {key: value for key, value in raw.items() if key not in _METADATA_KEYS}
    return metadata, _copy_unknown(unknown, "metadata")


def _decode_identity(raw: Any, position: str) -> tuple[str, str]:
    """Return the ID and type of a raw object after checking the form of both."""
    if not isinstance(raw, dict):
        raise _wrong_type(position, "a JSON object", raw)
    obj_id = _decode_text(_require(raw, "id", position), f"{position}: id")
    try:
        prefix, _ = parse_id(obj_id)
    except ValueError as exc:
        raise ProjectFormatError(f"{position}: {exc}") from exc
    where = f"object {obj_id!r}"
    type_name = _decode_text(_require(raw, "type", where), f"{where}: type")
    spec = _SPECS.get(type_name)
    if spec is not None and prefix != spec.prefix:
        raise ProjectFormatError(
            f"{where}: the ID of a {type_name} must start with '{spec.prefix}_'"
        )
    return obj_id, type_name


def _upgrade_tangent(properties: dict[str, Any], where: str) -> dict[str, Any]:
    """Replace the ``circle_id`` of a pre-1.1 Tangent with ``shape_id`` and ``shape_type``."""
    if "circle_id" not in properties or "shape_id" in properties or "shape_type" in properties:
        return properties
    # Checked here, because later errors would name ``shape_id``, which is not in the file.
    circle_id = _decode_text(properties["circle_id"], f"{where}: circle_id")
    upgraded = {key: value for key, value in properties.items() if key != "circle_id"}
    return upgraded | {"shape_id": circle_id, "shape_type": "circle"}


def _decode_object(
    raw: dict[str, Any], obj_id: str, spec: _TypeSpec
) -> tuple[GeoObject, UnknownKeys]:
    """Rebuild one object of a known type and collect a copy of its unknown keys."""
    where = f"object {obj_id!r}"
    properties = _require(raw, "properties", where)
    if not isinstance(properties, dict):
        raise _wrong_type(f"{where}: properties", "a JSON object", properties)
    if spec.cls is Tangent:
        properties = _upgrade_tangent(properties, where)
    attributes = _decode_fields(raw, spec.top_level, where)
    attributes |= _decode_fields(properties, spec.properties, where)
    try:
        obj = spec.cls(id=obj_id, **attributes)
    except (TypeError, ValueError) as exc:
        raise ProjectFormatError(f"{where}: {exc}") from exc
    top_level, unknown_properties = extract_unknown_keys(
        {**raw, "properties": properties},
        {"id", "type", *(spec_field.name for spec_field in spec.top_level)},
        {spec_field.name for spec_field in spec.properties},
    )
    return obj, UnknownKeys(
        _copy_unknown(top_level, where), _copy_unknown(unknown_properties, where)
    )


def _check_references(objects: dict[str, GeoObject], unknown_ids: set[str]) -> None:
    """Reject references that are missing, of the wrong type or part of a cycle."""
    graph: dict[str, set[str]] = {}
    for obj_id, obj in objects.items():
        graph[obj_id] = set()
        for field_name, target_id, allowed in _references(obj):
            where = f"object {obj_id!r}: {field_name} refers to {target_id!r}"
            if target_id in unknown_ids:
                raise ProjectFormatError(f"{where}, whose type this version does not know")
            target = objects.get(target_id)
            if target is None:
                raise ProjectFormatError(f"{where}, which is not in the file")
            if target.type not in allowed:
                raise ProjectFormatError(
                    f"{where}, which is a {target.type}, not a {' or '.join(allowed)}"
                )
            graph[obj_id].add(target_id)
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        # The cycle lists each target before the object that refers to it.
        cycle: list[str] = exc.args[1][::-1]
        shown = cycle if len(cycle) <= 10 else [*cycle[:9], "..."]
        raise ProjectFormatError(
            f"object {cycle[0]!r} is part of a reference cycle: {' -> '.join(shown)}"
        ) from exc


def _unknown_types_warning(unknown_types: Counter[str]) -> str:
    """Tell the user which types this version does not know, with object counts."""
    counts = ", ".join(f"{name!r} ({count})" for name, count in unknown_types.items())
    return shorten(f"Objects of unknown types are kept but not shown: {counts}")


def load(raw: dict[str, Any]) -> ProjectData:
    """Rebuild project contents from a parsed JSON document.

    Coordinates, directions and vertex order are taken as saved, except that the
    models reduce bearings into ``[0, 2π)``. Unknown content is kept for the next
    save, and ``warnings`` tells the user about it. The result shares nothing mutable
    with ``raw``.

    Parameters
    ----------
    raw : dict[str, Any]
        The document, as returned by ``json.load``.

    Returns
    -------
    ProjectData
        The contents. ``version`` is the file's own if its minor version is newer
        than this application's, otherwise the current one.

    Raises
    ------
    VersionError
        If the version is missing, malformed or incompatible.
    ProjectFormatError
        If anything else in the document is invalid. The message names the object,
        its position in the list if it has no usable ID, or the part of the document.
    """
    if not isinstance(raw, dict):
        raise _wrong_type("the project file", "a JSON object", raw)
    warnings: list[str] = []
    version = CURRENT_VERSION
    if check_version(raw) == "warn":
        version = raw["version"]
        warnings.append(
            shorten(
                f"Content that this application does not know is kept but not shown. "
                f"The project was saved by a newer version of the format ({version})."
            )
        )
    metadata, unknown_metadata = _decode_metadata(_require(raw, "metadata", "the project file"))
    raw_objects = _require(raw, "objects", "the project file")
    if not isinstance(raw_objects, list):
        raise _wrong_type("objects", "a list", raw_objects)

    data = ProjectData(
        objects={},
        metadata=metadata,
        unknown_top_level=_copy_unknown(
            {key: value for key, value in raw.items() if key not in _DOCUMENT_KEYS},
            "the project file",
        ),
        unknown_metadata=unknown_metadata,
        version=version,
        warnings=warnings,
    )
    unknown_ids: set[str] = set()
    unknown_types: Counter[str] = Counter()
    for index, raw_obj in enumerate(raw_objects):
        obj_id, type_name = _decode_identity(raw_obj, f"objects[{index}]")
        if obj_id in data.objects or obj_id in unknown_ids:
            raise ProjectFormatError(f"object {obj_id!r}: the ID is used more than once")
        spec = _SPECS.get(type_name)
        if spec is None:
            unknown_ids.add(obj_id)
            unknown_types[type_name] += 1
            data.unknown_objects.append(_copy_unknown(raw_obj, f"object {obj_id!r}"))
            continue
        data.objects[obj_id], unknown = _decode_object(raw_obj, obj_id, spec)
        if unknown.top_level or unknown.properties:
            data.unknown_keys[obj_id] = unknown
    _check_references(data.objects, unknown_ids)

    if unknown_types:
        warnings.append(_unknown_types_warning(unknown_types))
    return data


__all__ = ["ProjectData", "ProjectMetadata", "UnknownKeys", "load", "save", "utc_timestamp"]
