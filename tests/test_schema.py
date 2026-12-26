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

"""Tests for the version check and the unknown-key split."""

import pytest

from geometry.persistence.schema import (
    CURRENT_VERSION,
    ProjectFormatError,
    VersionError,
    check_version,
    extract_unknown_keys,
)
from geometry.persistence.serializer import load, save
from tests.project_files import sample_document


def _document(version: object) -> dict:
    return sample_document() | {"version": version}


def test_current_version_is_1_1():
    assert CURRENT_VERSION == "1.1"


@pytest.mark.parametrize("version", ["1.1", "1.0", "1.01"])
def test_check_version_same_or_lower_minor_is_ok(version):
    assert check_version(_document(version)) == "ok"


@pytest.mark.parametrize("version", ["1.2", "1.10", "1.999"])
def test_check_version_higher_minor_warns(version):
    assert check_version(_document(version)) == "warn"


@pytest.mark.parametrize("version", ["2.0", "0.9", "2.1", "11.1"])
def test_check_version_different_major_is_rejected(version):
    with pytest.raises(VersionError, match="incompatible major version"):
        check_version(_document(version))


@pytest.mark.parametrize(
    "version",
    [
        "",
        "1",
        "1.",
        ".1",
        "1.1.1",
        "v1.1",
        "1.x",
        " 1.1",
        "1.1\n",
        "-1.1",
        "١.١",
        "1." + "9" * 5000,
    ],
    ids=ascii,
)
def test_check_version_malformed_string_is_rejected(version):
    with pytest.raises(VersionError):
        check_version(_document(version))


@pytest.mark.parametrize("version", [1.1, 11, None, True, ["1.1"], {}])
def test_check_version_non_string_is_rejected(version):
    with pytest.raises(VersionError, match="must be a string"):
        check_version(_document(version))


@pytest.mark.parametrize("check", [check_version, load])
def test_missing_version_is_rejected(check):
    document = sample_document()
    del document["version"]
    with pytest.raises(VersionError, match="no version"):
        check(document)


def test_version_error_is_a_project_format_error():
    with pytest.raises(ProjectFormatError):
        load(_document("2.0"))
    assert issubclass(ProjectFormatError, ValueError)


@pytest.mark.parametrize(
    ("version", "written", "warning_count"),
    [("1.0", "1.1", 0), ("1.1", "1.1", 0), ("1.7", "1.7", 1)],
    ids=["older", "current", "newer"],
)
def test_save_writes_version_according_to_the_loaded_one(version, written, warning_count):
    data = load(_document(version))

    assert len(data.warnings) == warning_count
    assert all(version in warning for warning in data.warnings)
    assert save(data)["version"] == written


def test_extract_unknown_keys_splits_both_levels():
    raw = {"id": "pt_001", "extra": [1], "properties": {"easting": 1, "more": 2}}

    top_level, properties = extract_unknown_keys(raw, {"id"}, {"easting"})

    assert top_level == {"extra": [1]}
    assert properties == {"more": 2}


def test_extract_unknown_keys_without_properties_is_empty():
    assert extract_unknown_keys({"id": "pt_001"}, {"id"}, set()) == ({}, {})


@pytest.mark.parametrize("properties", [None, [], "x", 1])
def test_extract_unknown_keys_non_object_properties_is_rejected(properties):
    with pytest.raises(ProjectFormatError, match="properties must be a JSON object"):
        extract_unknown_keys({"properties": properties}, set(), set())
