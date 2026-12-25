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

"""Fail when a Markdown table row has more cells than its header.

GitHub drops the extra cells when it renders the table, and mdformat deletes
them from the file. The usual cause is a ``|`` inside a cell that is not escaped
as ``\\|``, which splits the cell even inside a code span.

Usage: ``python scripts/check_tables.py FILE...``
"""

import re
import sys
from pathlib import Path

# Installed with mdformat, which uses it to parse the same files.
from markdown_it import MarkdownIt

# Blockquote and list markers that can precede a table row on its line.
_CONTAINER_PREFIX = re.compile(r"^[\s>]*(?:(?:[-*+]|\d+[.)])\s+)?[\s>]*")
_CELL_SEPARATOR = re.compile(r"(?<!\\)\|")


def count_cells(line: str) -> int:
    """Return the number of cells in one line of a Markdown table."""
    row = _CONTAINER_PREFIX.sub("", line).rstrip()
    row = row.removeprefix("|")
    if row.endswith("|") and not row.endswith("\\|"):
        row = row[:-1]
    return len(_CELL_SEPARATOR.split(row))


def find_wide_rows(text: str) -> list[tuple[int, int, int]]:
    """Return ``(line number, cells, header cells)`` for each row that is too wide."""
    lines = text.splitlines()
    wide = []
    header_cells = 0
    for token in MarkdownIt("commonmark").enable("table").parse(text):
        if token.type == "table_open":
            header_cells = 0
        elif token.type == "tr_open" and token.map:
            index = token.map[0]
            cells = count_cells(lines[index])
            if not header_cells:
                header_cells = cells
            elif cells > header_cells:
                wide.append((index + 1, cells, header_cells))
    return wide


def main(paths: list[str]) -> int:
    """Report every row that is too wide; return 1 if there are any, else 0."""
    failed = False
    for path in paths:
        for line, cells, expected in find_wide_rows(Path(path).read_text(encoding="utf-8")):
            failed = True
            print(
                f"{path}:{line}: table row has {cells} cells but the header has {expected}. "
                "Escape any | inside a cell as \\| before running mdformat, "
                "which deletes the extra cells."
            )
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
