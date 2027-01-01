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

"""Tests of reading and writing project files."""

import json
import os
import stat
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from geometry.persistence import serializer
from geometry.persistence.files import read_document, write_document
from geometry.persistence.schema import ProjectFormatError
from tests.project_files import sample_document


@pytest.fixture(name="path")
def fixture_path(tmp_path: Path) -> Path:
    return tmp_path / "site.json"


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _names(folder: Path) -> list[str]:
    return sorted(entry.name for entry in folder.iterdir())


def test_round_trip(path: Path) -> None:
    write_document(path, sample_document())
    assert read_document(path) == sample_document()
    assert _names(path.parent) == ["site.json"]


def test_text_layout(path: Path) -> None:
    write_document(path, {"title": "גבול"})
    assert path.read_bytes() == '{\n  "title": "גבול"\n}\n'.encode()


def test_byte_order_mark_is_accepted(path: Path) -> None:
    path.write_bytes(b"\xef\xbb\xbf" + b'{"a": 1}')
    assert read_document(path) == {"a": 1}


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "not valid JSON"),
        (b'{"a": ', "not valid JSON"),
        (b'{"a": ' + b"9" * 5000 + b"}", "not valid JSON"),
        (b'{"a": "\xff"}', "not UTF-8"),
        ('{"a": 1}'.encode("utf-16"), "not UTF-8"),
        (b"[" * 200_000, "nested too deeply"),
        (b"[1, 2]", "JSON object"),
        (b"null", "JSON object"),
    ],
    ids=["empty", "cut off", "huge number", "bad byte", "utf-16", "nested", "list", "null"],
)
def test_unreadable_content(path: Path, content: bytes, message: str) -> None:
    path.write_bytes(content)
    with pytest.raises(ProjectFormatError, match=message):
        read_document(path)


def test_missing_file_is_an_os_error(path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        read_document(path)


def test_half_a_surrogate_pair_can_be_saved_again(path: Path) -> None:
    path.write_text(r'{"title": "a\ud800b"}', encoding="utf-8")
    document = read_document(path)
    write_document(path, document)
    assert read_document(path) == document == {"title": "a\ud800b"}


@pytest.mark.parametrize(
    ("document", "error"), [({"a": float("nan")}, ValueError), ({"a": object()}, TypeError)]
)
def test_document_that_is_not_json_leaves_the_file(
    path: Path, document: dict[str, Any], error: type[Exception]
) -> None:
    path.write_text("old", encoding="utf-8")
    with pytest.raises(error):
        write_document(path, document)
    assert path.read_text(encoding="utf-8") == "old"
    assert _names(path.parent) == ["site.json"]


@pytest.mark.parametrize("error", [OSError("disk full"), KeyboardInterrupt()])
@pytest.mark.parametrize("step", ["os.fsync", "pathlib.Path.replace"])
def test_interrupted_write_leaves_the_file(path: Path, step: str, error: BaseException) -> None:
    path.write_text("old", encoding="utf-8")
    with mock.patch(step, side_effect=error), pytest.raises(type(error)):
        write_document(path, {"a": 1})
    assert path.read_text(encoding="utf-8") == "old"
    assert _names(path.parent) == ["site.json"]


def test_failed_cleanup_does_not_hide_the_error(path: Path) -> None:
    with (
        mock.patch("pathlib.Path.replace", side_effect=OSError("disk full")),
        mock.patch("pathlib.Path.unlink", side_effect=OSError("cannot delete")),
        pytest.raises(OSError, match="disk full"),
    ):
        write_document(path, {"a": 1})


def test_data_reaches_the_disk_before_the_old_file_is_replaced(path: Path) -> None:
    steps = mock.Mock()
    with (
        mock.patch("os.fsync", steps.fsync),
        mock.patch("pathlib.Path.replace", steps.replace),
    ):
        write_document(path, {"a": 1})
    assert [call[0] for call in steps.mock_calls] == ["fsync", "replace"]


def test_missing_folder(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        write_document(tmp_path / "gone" / "site.json", {})


def test_symlink_is_followed(path: Path, tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    target = tmp_path / "data" / "real.json"
    target.write_text("old", encoding="utf-8")
    path.symlink_to(target)
    write_document(path, {"a": 1})
    assert path.is_symlink()
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}
    assert _names(target.parent) == ["real.json"]


@pytest.mark.parametrize("mode", [0o600, 0o664])
def test_permissions_are_kept(path: Path, mode: int) -> None:
    path.write_text("old", encoding="utf-8")
    path.chmod(mode)
    write_document(path, {})
    assert _mode(path) == mode


def test_new_file_has_the_usual_permissions(path: Path) -> None:
    plain = path.with_name("plain")
    plain.touch()
    write_document(path, {})
    assert _mode(path) == _mode(plain)


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write to any file")
def test_write_protected_file_is_not_replaced(path: Path) -> None:
    path.write_text("old", encoding="utf-8")
    path.chmod(0o444)
    with pytest.raises(PermissionError):
        write_document(path, {})
    assert path.read_text(encoding="utf-8") == "old"


def test_only_regular_files_are_replaced(path: Path) -> None:
    os.mkfifo(path)
    with pytest.raises(OSError, match="not a regular file"):
        write_document(path, {})
    assert path.is_fifo()


def test_written_file_loads(path: Path) -> None:
    data = serializer.load(sample_document())
    write_document(path, serializer.save(data))
    assert serializer.load(read_document(path)) == data
