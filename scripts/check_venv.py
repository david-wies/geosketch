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

"""Fail when the running Python's packages differ from the lock file.

CI installs ``requirements-dev.txt`` from scratch on every run, but a virtualenv
keeps the versions it was created with. Without this check the local gate could
pass on package versions that CI does not use.

Packages that are installed but not locked are ignored.

Usage: ``python scripts/check_venv.py LOCK_FILE``
"""

import re
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

_PIN = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==([^\s;\\]+)")


def read_pins(text: str) -> dict[str, str]:
    """Return the version pinned for each package in a lock file.

    Raises ``ValueError`` for a line that is not an exact pin, and for a file
    with no pins, so that a file this parser cannot read never passes.
    """
    pins = {}
    for number, line in enumerate(text.splitlines(), start=1):
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        match = _PIN.match(entry)
        if match is None:
            raise ValueError(f"line {number} is not an exact pin: {entry}")
        pins[match[1]] = match[2]
    if not pins:
        raise ValueError("no pinned packages found")
    return pins


def find_mismatches(pins: dict[str, str]) -> list[str]:
    """Return one message for each package that is missing or has another version."""
    messages = []
    for name, locked in pins.items():
        try:
            installed = version(name)
        except PackageNotFoundError:
            messages.append(f"{name}: not installed, locked at {locked}")
            continue
        if installed != locked:
            messages.append(f"{name}: installed {installed}, locked at {locked}")
    return messages


def main(path: str) -> int:
    """Print every mismatch and return the exit status."""
    try:
        pins = read_pins(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"{path}: {exc}", file=sys.stderr)
        return 1
    mismatches = find_mismatches(pins)
    if not mismatches:
        return 0
    print(f"The virtualenv does not match {path}:", file=sys.stderr)
    for message in mismatches:
        print(f"  {message}", file=sys.stderr)
    print(f"To fix it, run: .venv/bin/python -m pip install -r {path}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python scripts/check_venv.py LOCK_FILE")
    sys.exit(main(sys.argv[1]))
