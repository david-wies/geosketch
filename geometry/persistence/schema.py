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

"""Version check, unknown-key split and load errors for project files."""

import re
from collections.abc import Collection, Mapping
from typing import Any, Literal

CURRENT_VERSION = "1.1"

_VERSION_RE = re.compile(r"([0-9]+)\.([0-9]+)")
_MAX_MESSAGE_LENGTH = 500


def shorten(message: str) -> str:
    """Cut a message for the user to 500 characters.

    Messages quote the project file, whose names and IDs can have any length.
    """
    if len(message) <= _MAX_MESSAGE_LENGTH:
        return message
    return message[: _MAX_MESSAGE_LENGTH - 3] + "..."


class ProjectFormatError(ValueError):
    """A project file cannot be loaded.

    Every rejection by :func:`geometry.persistence.serializer.load` is of this
    type, so a caller needs to catch nothing else. Long messages are shortened.
    """

    def __init__(self, message: str) -> None:
        super().__init__(shorten(message))


class VersionError(ProjectFormatError):
    """The file's version is missing, malformed or incompatible."""


def _parse_version(version: str) -> tuple[int, int]:
    """Split ``"<major>.<minor>"`` into two integers.

    Raises
    ------
    VersionError
        If ``version`` does not have that form.
    """
    match = _VERSION_RE.fullmatch(version)
    if match is None:
        raise VersionError(f"version must have the form '<major>.<minor>'; got {version!r}")
    try:
        return int(match[1]), int(match[2])
    except ValueError as exc:  # Python refuses to convert thousands of digits.
        raise VersionError("version number is too long") from exc


def check_version(data: Mapping[str, Any]) -> Literal["ok", "warn"]:
    """Decide whether this application can load a project document.

    Parameters
    ----------
    data : Mapping[str, Any]
        The whole document, not just its version.

    Returns
    -------
    {"ok", "warn"}
        ``"ok"`` for the current or an older minor version. ``"warn"`` for a newer
        minor version, which loads but may hold content this version ignores.

    Raises
    ------
    VersionError
        If the version is missing, is not a ``"<major>.<minor>"`` string, or has a
        different major number.
    """
    if "version" not in data:
        raise VersionError("the project file has no version")
    version = data["version"]
    if not isinstance(version, str):
        raise VersionError(f"version must be a string; got {type(version).__name__}")
    major, minor = _parse_version(version)
    current_major, current_minor = _parse_version(CURRENT_VERSION)
    if major != current_major:
        raise VersionError(
            f"incompatible major version: the file has version {version}, "
            f"this application reads {current_major}.x"
        )
    return "warn" if minor > current_minor else "ok"


def extract_unknown_keys(
    raw_obj: Mapping[str, Any],
    known_top_level: Collection[str],
    known_properties: Collection[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Collect the keys of a raw object that this version does not know.

    Parameters
    ----------
    raw_obj : Mapping[str, Any]
        One entry of the document's ``objects`` list.
    known_top_level : Collection[str]
        Known keys of the object itself. ``"properties"`` always counts as known.
    known_properties : Collection[str]
        Known keys of its ``properties`` block.

    Returns
    -------
    tuple[dict[str, Any], dict[str, Any]]
        Unknown top-level keys and unknown ``properties`` keys. The dicts are new,
        but their values are shared with ``raw_obj``.

    Raises
    ------
    ProjectFormatError
        If ``properties`` is present but is not a JSON object.
    """
    properties = raw_obj.get("properties", {})
    if not isinstance(properties, Mapping):
        raise ProjectFormatError(
            f"properties must be a JSON object; got {type(properties).__name__}"
        )
    top_level = {
        key: value
        for key, value in raw_obj.items()
        if key != "properties" and key not in known_top_level
    }
    unknown_properties = {
        key: value for key, value in properties.items() if key not in known_properties
    }
    return top_level, unknown_properties


__all__ = [
    "CURRENT_VERSION",
    "ProjectFormatError",
    "VersionError",
    "check_version",
    "extract_unknown_keys",
    "shorten",
]
