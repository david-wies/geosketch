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

"""Tests for ``save`` and ``load`` of the JSON project format."""

import copy
import dataclasses
import json
import math
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pytest

from geometry.models import (
    DirectionMode,
    GeoObject,
    Line,
    Point,
    Polygon,
    Tangent,
    Vector,
)
from geometry.models.common import normalize_bearing
from geometry.persistence import serializer
from geometry.persistence.schema import ProjectFormatError
from geometry.persistence.serializer import ProjectData, UnknownKeys, load, save, utc_timestamp
from geometry.services.dep_graph import deps_for_type
from tests.project_files import (
    ID_OF_TYPE,
    OBJECT_TYPES,
    entry_of,
    model_scene,
    project_data,
    sample_document,
)

STAMP = "2026-12-26T12:00:00Z"
ALL_IDS = [entry["id"] for entry in sample_document()["objects"]]
# Keys that a file may leave out.
OPTIONAL_KEYS = {"altitude", "elevation", "endpoint_id"}


@pytest.fixture(autouse=True)
def _frozen_timestamp(monkeypatch):
    monkeypatch.setattr(serializer, "utc_timestamp", lambda: STAMP)


def _keys(obj_id: str) -> list[tuple[str, bool, str]]:
    """Every ``(object, is_property, key)`` of one sample entry, bar ``id`` and ``type``."""
    entry = entry_of(sample_document(), obj_id)
    top = [(obj_id, False, key) for key in entry if key not in ("id", "type", "properties")]
    return top + [(obj_id, True, key) for key in entry["properties"]]


ALL_KEYS = [case for obj_id in ALL_IDS for case in _keys(obj_id)]


def _closure(obj_id: str, scene: dict[str, GeoObject]) -> dict[str, GeoObject]:
    """The object and everything it depends on, in scene order."""
    wanted = {obj_id}
    pending = [obj_id]
    while pending:
        new = deps_for_type(scene[pending.pop()]) - wanted
        wanted |= new
        pending += new
    return {key: obj for key, obj in scene.items() if key in wanted}


def _with_property(obj_id: str, key: str, value: Any) -> dict[str, Any]:
    document = sample_document()
    entry_of(document, obj_id)["properties"][key] = value
    return document


def _with_value(obj_id: str, key: str, value: Any) -> dict[str, Any]:
    document = sample_document()
    entry_of(document, obj_id)[key] = value
    return document


def _assert_rejected(document: Any, *fragments: str) -> str:
    """Load must raise ``ProjectFormatError`` with every fragment in its message."""
    with pytest.raises(ProjectFormatError) as caught:
        load(document)
    message = str(caught.value)
    for fragment in fragments:
        assert fragment in message
    return message


def _typed[T: GeoObject](data: ProjectData, obj_id: str, cls: type[T]) -> T:
    """The loaded object, checked to be of the given model class."""
    obj = data.objects[obj_id]
    assert isinstance(obj, cls)
    return obj


def _unknown(obj_id: str, **extra: Any) -> dict[str, Any]:
    return {"id": obj_id, "type": "torus", **extra}


# ---------------------------------------------------------------------------
# Shape and round trips
# ---------------------------------------------------------------------------


def test_sample_document_holds_every_type():
    assert {entry["type"] for entry in sample_document()["objects"]} == set(OBJECT_TYPES)


def test_save_of_loaded_sample_gives_the_same_nested_document():
    expected = sample_document()
    expected["metadata"]["lastModified"] = STAMP

    saved = save(load(sample_document()))

    # Compared as text, so that key order and number types count too.
    assert json.dumps(saved) == json.dumps(expected)
    assert entry_of(saved, "vc_001")["properties"]["endpoint_id"] is None


def test_load_of_sample_converts_enums_and_sequences():
    data = load(sample_document())

    assert list(data.objects) == ALL_IDS
    assert _typed(data, "ln_001", Line).direction_mode is DirectionMode.AZIMUTH
    assert _typed(data, "pg_001", Polygon).point_ids == ("pt_001", "pt_002", "pt_003")
    assert data.metadata.last_modified == "2026-05-16T10:45:00Z"
    assert not data.warnings


@pytest.mark.parametrize("type_name", OBJECT_TYPES)
def test_round_trip_of_each_type_preserves_models_and_text(type_name):
    data = project_data(_closure(ID_OF_TYPE[type_name], model_scene()))
    first = json.dumps(save(data))

    reloaded = load(json.loads(first))

    assert reloaded == data
    assert json.dumps(save(reloaded)) == first
    assert load(save(data)) == data


def test_round_trip_of_the_whole_scene_keeps_object_order():
    data = project_data(model_scene())

    reloaded = load(save(data))

    assert reloaded == data
    assert list(reloaded.objects) == list(data.objects)


def test_save_sets_last_modified_on_the_record_and_in_the_file():
    data = project_data({})

    saved = save(data)

    assert data.metadata.last_modified == saved["metadata"]["lastModified"] == STAMP
    assert data.metadata.created == saved["metadata"]["created"] == "2026-01-02T03:04:05Z"


def test_utc_timestamp_is_the_time_in_utc(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 2, 10 if tz is UTC else 12, tzinfo=tz)

    monkeypatch.setattr(serializer, "datetime", Clock)

    assert utc_timestamp() == "2026-01-02T10:00:00Z"


def test_warnings_are_neither_saved_nor_compared():
    data = load(sample_document() | {"version": "1.2"})
    other = copy.deepcopy(data)
    other.warnings.clear()

    assert data.warnings
    assert data == other
    assert "warnings" not in save(data)


@pytest.mark.parametrize("type_name", OBJECT_TYPES)
def test_save_writes_every_field_of_the_model(type_name):
    # A field missing from the table would be lost without an error, because the
    # model gives it its default value again on load.
    scene = model_scene()
    # An ordinary Point leaves out ``parent_ids``, so use an intersection Point.
    target = scene[ID_OF_TYPE[type_name] if type_name != "point" else "pt_005"]
    entry = entry_of(save(project_data(scene)), target.id)

    saved = {*entry, *entry["properties"]} - {"properties"}

    assert saved == {spec_field.name for spec_field in dataclasses.fields(target)}


# ---------------------------------------------------------------------------
# References
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("type_name", OBJECT_TYPES)
def test_load_requires_exactly_the_dependencies_of_the_graph(type_name):
    scene = model_scene()
    target = scene[ID_OF_TYPE[type_name] if type_name != "point" else "pt_005"]
    document = save(project_data(_closure(target.id, scene)))
    deps = deps_for_type(target)

    assert deps
    assert target.id in load(document).objects
    for dep in deps:
        without = dict(document, objects=[e for e in document["objects"] if e["id"] != dep])
        # The first object to miss it may be another dependent, so match the target only.
        _assert_rejected(without, f"'{dep}', which is not in the file")


@pytest.mark.parametrize(
    ("obj_id", "key", "value"),
    [
        ("ln_001", "point_a_id", "pt_099"),
        ("ln_001", "point_b_id", "pt_099"),
        ("pg_001", "point_ids", ["pt_001", "pt_002", "pt_099"]),
        ("ry_001", "origin_id", "pt_099"),
        ("vc_001", "origin_id", "pt_099"),
        ("vc_001", "endpoint_id", "pt_099"),
        ("ci_001", "center_id", "pt_099"),
        ("ba_001", "center_id", "pt_099"),
        ("cy_001", "base_center_id", "pt_099"),
        ("so_001", "layers", ["pg_099", "pt_004"]),
        ("tg_001", "shape_id", "ci_099"),
        ("tg_001", "point_id", "pt_099"),
    ],
)
def test_load_missing_reference_is_rejected(obj_id, key, value):
    _assert_rejected(_with_property(obj_id, key, value), f"'{obj_id}'", key, "not in the file")


@pytest.mark.parametrize(
    ("obj_id", "key", "value"),
    [
        ("ln_001", "point_a_id", "ci_001"),
        ("ln_001", "point_b_id", "ln_001"),
        ("pg_001", "point_ids", ["pt_001", "pt_002", "ln_001"]),
        ("ry_001", "origin_id", "pg_001"),
        ("vc_001", "origin_id", "ci_001"),
        ("vc_001", "endpoint_id", "ln_001"),
        ("ci_001", "center_id", "ba_001"),
        ("ba_001", "center_id", "ci_001"),
        ("cy_001", "base_center_id", "pg_001"),
        ("tg_001", "shape_id", "pt_001"),
        ("tg_001", "shape_id", "ba_001"),
        ("tg_001", "point_id", "ci_001"),
    ],
)
def test_load_reference_of_the_wrong_type_is_rejected(obj_id, key, value):
    _assert_rejected(_with_property(obj_id, key, value), f"'{obj_id}'", key, ", not a ")


def test_load_ball_tangent_that_names_a_circle_is_rejected():
    document = _with_property("tg_001", "shape_type", "ball")

    _assert_rejected(document, "'tg_001'", "is a circle, not a ball")


def test_load_reference_to_an_unknown_object_is_rejected():
    document = _with_property("ln_001", "point_a_id", "pt_099")
    document["objects"].append(_unknown("pt_099"))

    _assert_rejected(document, "'ln_001'", "does not know")


def _with_crossing(parent_ids: Any) -> dict[str, Any]:
    """The sample plus a second Line and a point ``pt_005`` with the given parents."""
    document = sample_document()
    second: dict[str, Any] = copy.deepcopy(entry_of(document, "ln_001")) | {"id": "ln_002"}
    crossing: dict[str, Any] = copy.deepcopy(entry_of(document, "pt_001")) | {"id": "pt_005"}
    crossing["properties"]["parent_ids"] = parent_ids
    document["objects"] += [second, crossing]
    return document


@pytest.mark.parametrize(
    "parent_ids", [["ln_001", "ln_002"], ["ln_002", "pg_001"]], ids=["lines", "polygon"]
)
def test_parent_ids_round_trip_in_order(parent_ids):
    data = load(_with_crossing(parent_ids))
    saved = save(data)

    assert _typed(data, "pt_005", Point).parent_ids == tuple(parent_ids)
    assert entry_of(saved, "pt_005")["properties"]["parent_ids"] == parent_ids
    assert "parent_ids" not in entry_of(saved, "pt_001")["properties"]


def test_null_parent_ids_is_an_ordinary_point_and_is_not_written():
    data = load(_with_crossing(None))

    assert _typed(data, "pt_005", Point).parent_ids is None
    assert "parent_ids" not in entry_of(save(data), "pt_005")["properties"]


@pytest.mark.parametrize(
    "parent_ids",
    [
        ["ln_001", "ln_099"],
        ["ln_001", "pt_001"],
        ["ln_001", "ci_001"],
        ["ln_001"],
        ["ln_001", "ln_001"],
        ["ln_001", "ln_002", "pg_001"],
        [],
        ["ln_001", 2],
        "ln_001",
    ],
    ids=str,
)
def test_load_invalid_parent_ids_is_rejected(parent_ids):
    _assert_rejected(_with_crossing(parent_ids), "'pt_005'")


def test_load_parent_of_unknown_type_is_rejected():
    document = _with_crossing(["ln_001", "ln_099"])
    document["objects"].append(_unknown("ln_099"))

    _assert_rejected(document, "'pt_005'", "does not know")


def test_load_direct_reference_cycle_is_rejected():
    document = _with_crossing(["ln_001", "ln_002"])
    entry_of(document, "ln_001")["properties"]["point_a_id"] = "pt_005"

    _assert_rejected(document, "reference cycle", "ln_001", "pt_005")


def test_reference_cycle_message_points_from_each_object_to_the_one_it_refers_to():
    document = _with_crossing(["ln_001", "pg_001"])
    other = copy.deepcopy(entry_of(document, "pt_005"))
    other["id"] = "pt_006"
    other["properties"]["parent_ids"] = ["ln_002", "pg_001"]
    document["objects"].append(other)
    entry_of(document, "ln_001")["properties"]["point_a_id"] = "pt_006"
    entry_of(document, "ln_002")["properties"]["point_a_id"] = "pt_005"

    _assert_rejected(document, "pt_005 -> ln_001", "ln_001 -> pt_006", "pt_006 -> ln_002")


def _chain_document(length: int, closed: bool) -> dict[str, Any]:
    """Points each crossing the previous Line and a base Line, dependents first."""
    sample = sample_document()
    point, line = entry_of(sample, "pt_001"), entry_of(sample, "ln_001")
    base, anchor, other = length + 1, f"pt_{length + 1}", f"pt_{length + 2}"

    def new_line(number: int, start: str, end: str) -> dict[str, Any]:
        entry: dict[str, Any] = copy.deepcopy(line) | {"id": f"ln_{number}"}
        entry["properties"] |= {"point_a_id": start, "point_b_id": end}
        return entry

    objects = []
    for k in range(length, 0, -1):
        new_point: dict[str, Any] = copy.deepcopy(point) | {"id": f"pt_{k}"}
        if k > 1:
            new_point["properties"]["parent_ids"] = [f"ln_{k - 1}", f"ln_{base}"]
        # Closing the chain makes its first Line depend on its last point.
        end = f"pt_{length}" if closed and k == 1 else anchor
        objects += [new_line(k, f"pt_{k}", end), new_point]
    objects += [new_line(base, anchor, other)]
    objects += [copy.deepcopy(point) | {"id": obj_id} for obj_id in (anchor, other)]
    return sample | {"objects": objects}


def test_load_long_reference_chain_does_not_recurse():
    assert len(load(_chain_document(5000, closed=False)).objects) == 10_003


def test_load_long_reference_cycle_is_rejected_with_a_short_message():
    message = _assert_rejected(_chain_document(5000, closed=True), "reference cycle", "...")

    assert len(message) < 500


# ---------------------------------------------------------------------------
# Unknown content
# ---------------------------------------------------------------------------


def _newer_document() -> dict[str, Any]:
    """The sample with unknown content at every level."""
    document = sample_document() | {"version": "1.4", "layers": [{"n": 1}]}
    document["metadata"]["author"] = {"name": "x"}
    for entry in document["objects"]:
        entry["style"] = {"dash": [1, 2]}
        entry["properties"]["tags"] = ["a", None]
    document["objects"].append(_unknown("to_001", properties={"ref": "pt_001"}, blob=[{}]))
    return document


@pytest.mark.parametrize("type_name", OBJECT_TYPES)
def test_unknown_keys_of_each_type_survive_a_round_trip(type_name):
    obj_id = ID_OF_TYPE[type_name]
    data = load(_newer_document())

    saved = entry_of(save(data), obj_id)

    assert data.unknown_keys[obj_id] == UnknownKeys(
        {"style": {"dash": [1, 2]}}, {"tags": ["a", None]}
    )
    assert saved == entry_of(_newer_document(), obj_id)


def test_unknown_keys_that_other_types_use_survive_a_round_trip():
    document = sample_document()
    entry_of(document, "ln_001")["color"] = "#123456"
    entry_of(document, "ln_001")["properties"]["radius"] = 5
    entry_of(document, "ci_001")["properties"]["circle_id"] = "ci_009"
    expected = copy.deepcopy(document["objects"])

    assert save(load(document))["objects"] == expected


def test_newer_document_round_trips_verbatim():
    expected = _newer_document()
    expected["metadata"]["lastModified"] = STAMP
    data = load(_newer_document())

    assert save(data) == expected
    assert load(save(data)) == data


def test_object_without_unknown_keys_has_no_entry():
    assert not load(sample_document()).unknown_keys


def test_unknown_objects_are_kept_after_the_known_ones_with_a_warning():
    document = sample_document()
    torus = [_unknown("to_001", nested={"a": [1]}), _unknown("to_002")]
    document["objects"] = [torus[0], *document["objects"], torus[1]]

    data = load(document)

    assert data.unknown_objects == torus
    assert list(data.objects) == ALL_IDS
    assert save(data)["objects"][-2:] == torus
    assert len(data.warnings) == 1
    assert "'torus'" in data.warnings[0]
    assert "(2)" in data.warnings[0]


def test_unknown_keys_of_a_deleted_object_are_kept_but_not_written():
    data = load(_newer_document())
    removed = data.objects.pop("tg_001")

    saved = save(data)

    assert removed.id not in [entry["id"] for entry in saved["objects"]]
    assert "tg_001" in data.unknown_keys


def test_unknown_key_never_overrides_a_known_one():
    data = load(sample_document())
    data.unknown_keys["pt_001"] = UnknownKeys({"name": "no", "id": "pt_9"}, {"easting": 0})
    data.unknown_top_level["version"] = "9.9"
    data.unknown_metadata["title"] = "no"

    saved = save(data)

    assert saved["version"] == "1.1"
    assert saved["metadata"]["title"] == "My Geometry Project"
    assert entry_of(saved, "pt_001")["name"] == "name of pt_001"
    assert entry_of(saved, "pt_001")["properties"]["easting"] == 123456.789


def _scribble(document: dict[str, Any]) -> None:
    """Change every unknown container of a ``_newer_document``."""
    document["layers"][0]["n"] = 2
    document["metadata"]["author"]["name"] = "y"
    entry = entry_of(document, "pg_001")
    entry["style"]["dash"].append(3)
    entry["properties"]["tags"].append("b")
    entry["properties"]["point_ids"].append("pt_004")
    entry_of(document, "to_001")["blob"][0]["k"] = 1


def test_record_shares_nothing_with_the_loaded_dict():
    raw = _newer_document()
    data = load(raw)
    before = copy.deepcopy(data)

    _scribble(raw)

    assert data == before


def test_saved_dict_shares_nothing_with_the_record():
    data = load(_newer_document())
    saved = save(data)
    before = copy.deepcopy(data)

    _scribble(saved)

    assert data == before


def _nested(levels: int) -> list[Any]:
    nested: list[Any] = []
    for _ in range(levels - 1):
        nested = [nested]
    return nested


@pytest.mark.parametrize("levels", [100, 100_000])
def test_load_too_deeply_nested_unknown_content_is_rejected(levels):
    _assert_rejected(sample_document() | {"extra": _nested(levels)}, "nested too deeply")


def test_deepest_accepted_unknown_content_survives_a_round_trip():
    extra = _nested(99)

    assert save(load(sample_document() | {"extra": extra}))["extra"] == extra


@pytest.mark.parametrize("number", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize(
    "place",
    [
        lambda document: document,
        lambda document: document["metadata"],
        lambda document: entry_of(document, "pt_001"),
        lambda document: entry_of(document, "pt_001")["properties"],
        lambda document: document["objects"][-1],
    ],
    ids=["document", "metadata", "object", "properties", "unknown-object"],
)
def test_load_non_finite_number_in_unknown_content_is_rejected(place, number):
    document = _newer_document()
    place(document)["future"] = [{"value": number}]

    _assert_rejected(document, "unknown content must be finite")


def test_load_shortens_messages_that_quote_the_file():
    message = _assert_rejected(_with_value("pt_001", "id", "x" * 10_000), "objects[0]")
    assert len(message) == 500

    document = sample_document()
    document["objects"].append(_unknown("to_001") | {"type": "t" * 10_000})
    (warning,) = load(document).warnings
    assert len(warning) == 500

    (warning,) = load(sample_document() | {"version": "1." + "9" * 4000}).warnings
    assert len(warning) == 500


# ---------------------------------------------------------------------------
# Accepted variations
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("obj_id", "key"),
    [("pt_001", "altitude")]
    + [(obj_id, "elevation") for obj_id in ("ln_001", "ry_001", "vc_001", "tg_001")],
)
@pytest.mark.parametrize("absent", [True, False], ids=["absent", "null"])
def test_load_defaults_altitude_and_elevation_to_zero(obj_id, key, absent):
    document = _with_property(obj_id, key, None)
    if absent:
        del entry_of(document, obj_id)["properties"][key]

    data = load(document)

    assert getattr(data.objects[obj_id], key) == pytest.approx(0.0, abs=0.0)
    assert entry_of(save(data), obj_id)["properties"][key] == pytest.approx(0.0, abs=0.0)


def test_load_converts_whole_numbers_to_float():
    data = load(_with_property("pt_001", "easting", 5))

    assert isinstance(_typed(data, "pt_001", Point).easting, float)


def test_load_absent_description_is_empty():
    document = sample_document()
    del document["metadata"]["description"]

    assert load(document).metadata.description == ""


@pytest.mark.parametrize("obj_id", ["ln_001", "cy_001"])
@pytest.mark.parametrize(("mode", "units"), [("AZIMUTH", "Radians"), ("AnGlE", "DEGREES")])
def test_enums_load_case_insensitively_and_save_lowercase(obj_id, mode, units):
    document = _with_property(obj_id, "direction_mode", mode)
    entry_of(document, obj_id)["properties"]["direction_units"] = units

    saved = entry_of(save(load(document)), obj_id)["properties"]

    assert saved["direction_mode"] == mode.lower()
    assert saved["direction_units"] == units.lower()


def test_legacy_circle_id_is_read_as_a_circle_tangent():
    document = sample_document()
    properties = entry_of(document, "tg_001")["properties"]
    properties["circle_id"] = properties.pop("shape_id")
    del properties["shape_type"]

    data = load(document)
    saved = entry_of(save(data), "tg_001")["properties"]

    assert data.objects == load(sample_document()).objects
    assert saved == entry_of(sample_document(), "tg_001")["properties"]
    assert "tg_001" not in data.unknown_keys
    assert "circle_id" in properties, "load must not change its input"


@pytest.mark.parametrize("target", ["ba_001", "ci_099"])
def test_legacy_circle_id_must_name_a_circle(target):
    document = sample_document()
    properties = entry_of(document, "tg_001")["properties"]
    del properties["shape_id"], properties["shape_type"]
    properties["circle_id"] = target

    _assert_rejected(document, "'tg_001'", target)


@pytest.mark.parametrize("value", [None, 5])
def test_legacy_circle_id_of_the_wrong_type_is_named_in_the_error(value):
    document = sample_document()
    properties = entry_of(document, "tg_001")["properties"]
    del properties["shape_id"], properties["shape_type"]
    properties["circle_id"] = value

    _assert_rejected(document, "'tg_001'", "circle_id must be a string")


def test_circle_id_beside_shape_id_is_only_an_unknown_key():
    data = load(_with_property("tg_001", "circle_id", "ci_099"))

    assert data.unknown_keys["tg_001"].properties == {"circle_id": "ci_099"}
    assert _typed(data, "tg_001", Tangent).shape_id == "ci_001"


def test_integers_and_floats_save_identically():
    as_int = _with_property("ci_001", "radius", 50)
    entry_of(as_int, "pt_002")["properties"] |= {"easting": 123500, "northing": 4567950}
    entry_of(as_int, "pt_001")["alpha"] = 1

    assert json.dumps(save(load(as_int))) == json.dumps(save(load(sample_document())))


def test_save_writes_numpy_scalars_as_plain_values():
    data = load(sample_document())
    point = _typed(data, "pt_001", Point)
    point.easting = np.float32(2.5)  # pyright: ignore[reportAttributeAccessIssue]
    point.northing = np.int64(7)  # pyright: ignore[reportAttributeAccessIssue]
    point.visibility = np.bool_(False)  # pyright: ignore[reportAttributeAccessIssue]
    point.alpha = np.float64(0.5)
    _typed(data, "vc_001", Vector).length = np.float64(3.0)

    saved = save(data)
    entry = entry_of(saved, "pt_001")
    numbers = [entry["alpha"], entry["properties"]["easting"], entry["properties"]["northing"]]
    numbers.append(entry_of(saved, "vc_001")["properties"]["length"])

    assert [type(number) for number in numbers] == [float] * 4
    assert numbers == pytest.approx([0.5, 2.5, 7.0, 3.0])
    assert entry["visibility"] is False
    json.dumps(saved, allow_nan=False)


@pytest.mark.parametrize(
    ("obj_id", "attribute", "value", "fragment"),
    [
        ("pt_001", "easting", math.nan, "easting must be finite"),
        ("pt_001", "altitude", -math.inf, "altitude must be finite"),
        ("pt_001", "alpha", math.nan, "alpha must be finite"),
        ("ry_001", "direction", math.inf, "direction must be finite"),
        ("vc_001", "length", np.float64("inf"), "length must be finite"),
        ("tg_001", "elevation", math.nan, "elevation must be finite"),
        ("ci_001", "radius", -1.0, "radius"),
        ("pt_001", "name", None, "name must be a string"),
        ("pt_001", "easting", None, "easting"),
        ("pt_001", "easting", "5", "easting must be a number"),
        ("pt_001", "easting", 10**400, "easting"),
        ("pt_001", "visibility", "false", "visibility must be true or false"),
        ("ci_001", "radius", True, "radius must be a number"),
        ("ln_001", "point_a_id", "pt_099", "not in the file"),
        ("ln_001", "point_a_id", "ci_001", "not a point"),
        ("pg_001", "point_ids", None, "point_ids"),
    ],
)
def test_save_of_a_corrupted_object_raises_and_leaves_record_unchanged(
    obj_id, attribute, value, fragment
):
    data = load(_newer_document())
    setattr(data.objects[obj_id], attribute, value)
    before = repr(data)

    with pytest.raises(ValueError, match=rf"'{obj_id}'.*{fragment}"):
        save(data)

    assert repr(data) == before


def test_save_of_an_object_stored_under_another_id_raises():
    data = load(sample_document())
    data.objects["ry_009"] = data.objects.pop("ry_001")

    with pytest.raises(ValueError, match="'ry_001' is stored under the ID 'ry_009'"):
        save(data)

    assert data.metadata.last_modified == "2026-05-16T10:45:00Z"


def test_save_after_a_referenced_object_was_removed_raises():
    data = load(sample_document())
    del data.objects["pt_002"]

    with pytest.raises(ValueError, match="'pt_002', which is not in the file"):
        save(data)

    assert data.metadata.last_modified == "2026-05-16T10:45:00Z"


@pytest.mark.parametrize("obj_id", ["ln_001", "cy_001"])
def test_save_writes_raw_enum_strings_as_their_canonical_value(obj_id):
    data = load(sample_document())
    # ``vars`` bypasses the declared enum types, as a careless caller would.
    vars(data.objects[obj_id]).update(direction_mode="angle", direction_units="degrees")

    properties = entry_of(save(data), obj_id)["properties"]

    assert (properties["direction_mode"], properties["direction_units"]) == ("angle", "degrees")


@pytest.mark.parametrize(
    ("extra", "missing"),
    [({"shape_id": "ci_001"}, "shape_type"), ({"shape_type": "circle"}, "shape_id")],
)
def test_circle_id_does_not_complete_a_half_new_tangent(extra, missing):
    document = sample_document()
    properties = entry_of(document, "tg_001")["properties"]
    del properties["shape_id"], properties["shape_type"]
    properties |= {"circle_id": "ci_001"} | extra

    _assert_rejected(document, "'tg_001'", f"{missing} is missing")


def test_absent_endpoint_id_loads_as_none_and_is_saved_as_null():
    document = sample_document()
    del entry_of(document, "vc_001")["properties"]["endpoint_id"]

    data = load(document)
    saved = entry_of(save(data), "vc_001")["properties"]

    assert _typed(data, "vc_001", Vector).endpoint_id is None
    assert "endpoint_id" in saved
    assert saved["endpoint_id"] is None


def test_load_trusts_vertex_order_coordinates_and_directions():
    clockwise = ["pt_001", "pt_003", "pt_002"]
    document = _with_property("pg_001", "point_ids", clockwise)
    entry_of(document, "pg_001")["properties"]["is_convex"] = False
    entry_of(document, "ln_001")["properties"]["direction"] = 4.0

    saved = save(load(document))

    assert entry_of(saved, "pg_001")["properties"] == {
        "point_ids": clockwise,
        "is_convex": False,
    }
    assert entry_of(saved, "ln_001")["properties"]["direction"] == pytest.approx(4.0)


@pytest.mark.parametrize(
    ("obj_id", "key"), [("ry_001", "direction"), ("cy_001", "axis_azimuth")], ids=["ray", "cyl"]
)
@pytest.mark.parametrize(
    ("raw", "expected"),
    [(-1e-20, 0.0), (2 * math.pi, 0.0), (-math.pi / 2, 3 * math.pi / 2)],
    ids=["tiny-negative", "full-turn", "negative"],
)
def test_load_normalizes_bearings_into_one_turn(obj_id, key, raw, expected):
    document = _with_property(obj_id, key, raw)
    entry_of(document, "cy_001")["properties"] |= {"axis_mode": "inclined", "axis_elevation": 1.0}

    value = getattr(load(document).objects[obj_id], key)

    assert 0.0 <= value < 2 * math.pi
    assert value == pytest.approx(expected, abs=1e-12)
    assert normalize_bearing(raw) == value


# ---------------------------------------------------------------------------
# Rejections
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("obj_id", "is_property", "key"), ALL_KEYS)
def test_load_missing_key_is_rejected_unless_optional(obj_id, is_property, key):
    document = sample_document()
    entry = entry_of(document, obj_id)
    del (entry["properties"] if is_property else entry)[key]

    if key in OPTIONAL_KEYS:
        assert obj_id in load(document).objects
    else:
        _assert_rejected(document, f"'{obj_id}'", f"{key} is missing")


@pytest.mark.parametrize(("obj_id", "is_property", "key"), ALL_KEYS)
def test_load_wrong_json_type_is_rejected_for_every_key(obj_id, is_property, key):
    document = sample_document()
    entry = entry_of(document, obj_id)
    # No known key takes a JSON object.
    (entry["properties"] if is_property else entry)[key] = {}

    _assert_rejected(document, f"'{obj_id}'", key)


@pytest.mark.parametrize(("obj_id", "is_property", "key"), ALL_KEYS)
def test_load_null_is_rejected_unless_the_key_allows_it(obj_id, is_property, key):
    document = sample_document()
    entry = entry_of(document, obj_id)
    (entry["properties"] if is_property else entry)[key] = None

    if key in OPTIONAL_KEYS:
        assert obj_id in load(document).objects
    else:
        _assert_rejected(document, f"'{obj_id}'", key)


@pytest.mark.parametrize(
    "value",
    ["1.0", True, math.nan, math.inf, -math.inf, 10**400],
    ids=["string", "bool", "nan", "inf", "-inf", "huge-int"],
)
@pytest.mark.parametrize(
    ("obj_id", "key"),
    [("pt_001", "easting"), ("pt_001", "altitude"), ("ci_001", "radius"), ("vc_001", "length")],
)
def test_load_value_that_is_not_a_finite_number_is_rejected(obj_id, key, value):
    _assert_rejected(_with_property(obj_id, key, value), f"'{obj_id}'", key)


@pytest.mark.parametrize(
    ("obj_id", "key", "value"),
    [
        ("pt_001", "alpha", "1"),
        ("pt_001", "alpha", True),
        ("pt_001", "alpha", math.nan),
        ("pt_001", "alpha", 1.5),
        ("pt_001", "alpha", -0.1),
        ("pt_001", "name", 3),
        ("pt_001", "color", 0),
        ("pt_001", "color", "red"),
        ("pt_001", "color", "#F00"),
        ("pt_001", "color", "#FF0000\n"),
        ("ln_001", "line_color", []),
        ("ln_001", "line_color", "red"),
        ("ci_001", "fill_color", "none"),
        ("pt_001", "visibility", 1),
        ("pt_001", "visibility", "true"),
    ],
)
def test_load_invalid_top_level_value_is_rejected(obj_id, key, value):
    _assert_rejected(_with_value(obj_id, key, value), f"'{obj_id}'", key)


@pytest.mark.parametrize("value", ["#abcdef", "#ABCDEF", "#09aF00"])
def test_load_keeps_a_color_in_either_case(value):
    loaded = load(_with_value("pt_001", "color", value)).objects["pt_001"]
    assert isinstance(loaded, Point)
    assert loaded.color == value


@pytest.mark.parametrize(
    ("obj_id", "key", "value"),
    [
        ("pg_001", "is_convex", "true"),
        ("pg_001", "point_ids", ["pt_001", "pt_002"]),
        ("pg_001", "point_ids", ["pt_001", "pt_002", 3]),
        ("so_001", "layers", ["pg_001"]),
        ("so_001", "layers", ["pg_001", "ln_001"]),
        ("so_001", "layers", ["pg_001", "pt_004", "pg_001"]),
        ("ln_001", "direction_mode", "bearing"),
        ("ln_001", "direction_units", "gradians"),
        ("ln_001", "elevation", 2.0),
        ("ci_001", "radius", 0),
        ("ba_001", "radius", -1.0),
        ("cy_001", "height", 0.0),
        ("cy_001", "axis_mode", "tilted"),
        ("cy_001", "axis_elevation", 0.5),
        ("vc_001", "length", 0.0),
        ("tg_001", "shape_type", "square"),
        ("tg_001", "elevation", 0.5),
    ],
)
def test_load_invalid_property_value_is_rejected(obj_id, key, value):
    _assert_rejected(_with_property(obj_id, key, value), f"'{obj_id}'")


def test_load_model_error_is_chained():
    with pytest.raises(ProjectFormatError) as caught:
        load(_with_property("ci_001", "radius", -1.0))

    assert isinstance(caught.value.__cause__, ValueError)


@pytest.mark.parametrize("properties", [None, [], "x", "absent"], ids=str)
def test_load_properties_that_are_not_an_object_are_rejected(properties):
    document = _with_value("ln_001", "properties", properties)
    if properties == "absent":
        del entry_of(document, "ln_001")["properties"]

    _assert_rejected(document, "'ln_001'", "properties")


@pytest.mark.parametrize(
    "bad_id",
    [
        "",
        "pt",
        "pt_",
        "pt1",
        "_1",
        "pt_0",
        "pt_000",
        "pt_-1",
        "pt_1.0",
        "PT_001",
        "pt_001\n",
        " pt_001",
        "pt_١",
        "pt_" + "9" * 5000,
        "pt_" + "9" * 19,
    ],
    ids=ascii,
)
@pytest.mark.parametrize("type_name", ["point", "torus"])
def test_load_malformed_id_names_the_position(bad_id, type_name):
    document = sample_document()
    document["objects"][1] |= {"id": bad_id, "type": type_name}

    _assert_rejected(document, "objects[1]")


@pytest.mark.parametrize(
    ("entry", "fragment"),
    [
        ([], "objects[0]"),
        ("pt_001", "objects[0]"),
        ({"type": "point"}, "objects[0]: id is missing"),
        ({"id": 1, "type": "point"}, "objects[0]: id"),
        ({"id": "pt_050"}, "'pt_050': type is missing"),
        ({"id": "pt_050", "type": 1}, "'pt_050': type"),
        ({"id": "pt_050", "type": "line"}, "must start with 'ln_'"),
        ({"id": "xx_050", "type": "point"}, "must start with 'pt_'"),
    ],
)
def test_load_entry_without_a_usable_identity_is_rejected(entry, fragment):
    document = sample_document()
    document["objects"].insert(0, entry)

    _assert_rejected(document, fragment)


@pytest.mark.parametrize(
    "extra",
    [
        [entry_of(sample_document(), "pt_001")],
        [_unknown("pt_001")],
        [_unknown("to_001"), _unknown("to_001")],
    ],
    ids=["known-known", "known-unknown", "unknown-unknown"],
)
def test_load_duplicate_id_is_rejected(extra):
    document = sample_document()
    document["objects"] += extra

    _assert_rejected(document, f"'{extra[-1]['id']}'", "more than once")


def test_load_known_object_reusing_an_unknown_id_is_rejected():
    document = sample_document()
    document["objects"].insert(0, _unknown("pt_001"))

    _assert_rejected(document, "'pt_001'", "more than once")


@pytest.mark.parametrize("document", [None, [], "x", 1])
def test_load_document_that_is_not_an_object_is_rejected(document):
    _assert_rejected(document, "must be a JSON object")


@pytest.mark.parametrize(
    ("key", "value"),
    [("metadata", None), ("metadata", []), ("objects", None), ("objects", {})],
)
def test_load_invalid_document_section_is_rejected(key, value):
    _assert_rejected(sample_document() | {key: value}, key)


@pytest.mark.parametrize("key", ["metadata", "objects"])
def test_load_missing_document_section_is_rejected(key):
    document = sample_document()
    del document[key]

    _assert_rejected(document, f"{key} is missing")


@pytest.mark.parametrize("key", ["title", "created", "lastModified"])
def test_load_missing_metadata_key_is_rejected(key):
    document = sample_document()
    del document["metadata"][key]

    _assert_rejected(document, f"metadata: {key} is missing")


@pytest.mark.parametrize("key", ["title", "created", "lastModified", "description"])
@pytest.mark.parametrize("value", [None, 1])
def test_load_non_string_metadata_value_is_rejected(key, value):
    document = sample_document()
    document["metadata"][key] = value

    _assert_rejected(document, f"metadata: {key} must be a string")


def test_load_empty_project_is_accepted():
    data = load(sample_document() | {"objects": []})

    assert not data.objects
    assert save(data)["objects"] == []
