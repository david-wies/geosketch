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

"""Tests for ``scripts/check_tables.py``, run the way the CI gate runs it."""

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "check_tables.py"
HEADER = "| a | b |\n| -- | -- |\n"


def _run(tmp_path: Path, text: str) -> subprocess.CompletedProcess[str]:
    """Run the script on a file holding ``text``."""
    doc = tmp_path / "doc.md"
    doc.write_text(text, encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(doc)], capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize(
    ("text", "line"),
    [
        pytest.param(HEADER + "| x | `|v| < E` rejects |\n", 3, id="pipe-in-code-span"),
        pytest.param(HEADER + "| x | y |\n| x | y | z |\n", 4, id="extra-cell"),
        pytest.param("a | b\n-- | --\nx | y | z\n", 3, id="no-outer-pipes"),
        pytest.param("- | a | b |\n  | -- | -- |\n  | x | y | z |\n", 3, id="table-in-list"),
        pytest.param("> | a | b |\n> | -- | -- |\n> | x | y | z |\n", 3, id="table-in-quote"),
    ],
)
def test_wide_row_is_reported_with_its_line(tmp_path: Path, text: str, line: int) -> None:
    """A row with more cells than the header fails and names its line."""
    result = _run(tmp_path, text)
    assert result.returncode == 1
    assert f"doc.md:{line}: table row has" in result.stdout


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(HEADER + "| x | `\\|v\\| < E` rejects |\n", id="escaped-pipes"),
        pytest.param(HEADER + "| x |\n", id="short-row"),
        pytest.param(HEADER + "| x | ends with \\|\n", id="escaped-pipe-at-end"),
        pytest.param("```text\n" + HEADER + "| x | y | z |\n```\n", id="code-fence"),
        pytest.param("Text with a | b | c.\n", id="not-a-table"),
    ],
)
def test_valid_text_passes(tmp_path: Path, text: str) -> None:
    """Text without a row that is too wide passes silently."""
    result = _run(tmp_path, text)
    assert result.returncode == 0
    assert not result.stdout
