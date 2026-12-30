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

import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

try:
    from packaging.requirements import InvalidRequirement, Requirement
except ImportError:
    # Without an explanation, an empty virtualenv would only show a traceback.
    sys.exit(
        "The virtualenv does not match the lock file: packaging is not installed.\n"
        "Install the lock file as described in CLAUDE.md."
    )

INSTALL = ".venv/bin/python -m pip install -r"


def _parse_pin(entry: str) -> tuple[Requirement, str] | None:
    """Return the requirement and its exact version, or None if it has none."""
    try:
        requirement = Requirement(entry)
    except InvalidRequirement:
        return None
    specifiers = list(requirement.specifier)
    if len(specifiers) != 1 or specifiers[0].operator != "==":
        return None
    locked = specifiers[0].version
    return None if locked.endswith("*") else (requirement, locked)


def read_pins(text: str) -> dict[str, str]:
    """Return the version pinned for each package in a lock file.

    Pins whose environment marker excludes this platform are left out, because
    pip does not install them either.

    Raises ``ValueError`` for a line that is not an exact pin, and for a file
    with no pins, so that a file this parser cannot read never passes.
    """
    pins = {}
    for number, line in enumerate(text.splitlines(), start=1):
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        pin = _parse_pin(entry)
        if pin is None:
            raise ValueError(f"line {number} is not an exact pin: {entry}")
        requirement, locked = pin
        if requirement.marker is None or requirement.marker.evaluate():
            pins[requirement.name] = locked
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


def fix_command(path: str) -> str:
    """Return the advice for bringing the virtualenv in line with the lock file.

    A symlinked ``.venv`` belongs to another checkout, so installing through it
    would change the packages of every session that shares it.
    """
    if Path(".venv").is_symlink():
        return (
            ".venv is a link to a shared virtualenv, so do not install into it. "
            "To give this worktree its own, run:\n"
            f"  rm .venv && python3 -m venv .venv && {INSTALL} {path}"
        )
    return f"To fix it, run: {INSTALL} {path}"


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
    print(fix_command(path), file=sys.stderr)
    return 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python scripts/check_venv.py LOCK_FILE")
    sys.exit(main(sys.argv[1]))
