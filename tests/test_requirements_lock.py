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

"""Tests that ``requirements-dev.txt`` is a current, readable lock file.

pip-compile notes below each pin which input files ask for it, as in
``# via -r requirements.txt``. Comparing those notes with the input files shows a
forgotten recompile without needing the network.
"""

import re
import runpy
from collections import defaultdict
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).parent.parent
LOCK = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
INPUTS = ["requirements.txt", "requirements-dev.in"]
RECOMPILE = "requirements-dev.txt is out of date; regenerate it as requirements-dev.in describes"


def _requirements(name: str) -> list[Requirement]:
    """Return the requirements that an input file lists itself."""
    lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
    return [Requirement(line) for line in lines if line and not line.startswith(("#", "-r "))]


def _locked_versions() -> dict[str, str]:
    """Return the pins as ``check_venv.py`` reads them."""
    read_pins = runpy.run_path(str(ROOT / "scripts" / "check_venv.py"))["read_pins"]
    return {canonicalize_name(name): locked for name, locked in read_pins(LOCK).items()}


def _locked_for() -> dict[str, set[str]]:
    """Return the packages that the lock file attributes to each input file."""
    packages = defaultdict(set)
    package = ""
    for line in LOCK.splitlines():
        if line and not line.startswith(("#", " ")):
            package = canonicalize_name(line.partition("==")[0])
        elif source := re.fullmatch(r" +#(?: via)? +-r (\S+)", line):
            packages[source[1]].add(package)
    return packages


@pytest.mark.parametrize("name", INPUTS)
def test_lock_has_exactly_the_direct_dependencies(name: str) -> None:
    """Adding or removing a dependency without recompiling fails."""
    expected = {canonicalize_name(requirement.name) for requirement in _requirements(name)}
    assert _locked_for()[name] == expected, RECOMPILE


@pytest.mark.parametrize("name", INPUTS)
def test_locked_versions_satisfy_the_ranges(name: str) -> None:
    """Changing a version range so that it excludes the locked version fails."""
    locked = _locked_versions()
    outside = [
        str(requirement)
        for requirement in _requirements(name)
        if locked[canonicalize_name(requirement.name)] not in requirement.specifier
    ]
    assert not outside, RECOMPILE
