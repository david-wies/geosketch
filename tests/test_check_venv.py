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

"""Tests for ``scripts/check_venv.py``, run as the gate runs it."""

import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "check_venv.py"
NUMPY = version("numpy")


def _check(tmp_path: Path, lock: str) -> tuple[int, str]:
    """Return the exit status and error output for a lock file holding ``lock``."""
    path = tmp_path / "lock.txt"
    path.write_text(lock, encoding="utf-8")
    command = [sys.executable, str(SCRIPT), str(path)]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    return result.returncode, result.stderr


@pytest.mark.parametrize(
    "lock",
    [
        pytest.param(f"# header\n\nnumpy=={NUMPY}\n    # via scipy\n", id="comments"),
        pytest.param(f"NumPy=={NUMPY}\n", id="name-case"),
        pytest.param(f"numpy[extra]=={NUMPY}\n", id="extra"),
        pytest.param(f'numpy=={NUMPY} ; python_version >= "3.14"\n', id="marker"),
        pytest.param(f"pytest_cov=={version('pytest-cov')}\n", id="underscore"),
    ],
)
def test_matching_packages_pass(tmp_path: Path, lock: str) -> None:
    """Packages at their locked versions pass without output."""
    assert _check(tmp_path, lock) == (0, "")


def test_every_mismatch_is_reported(tmp_path: Path) -> None:
    """Wrong and missing packages are all listed, with the command that fixes them."""
    lock = f"numpy==0.0.1\nno-such-package==1.0\npytest=={version('pytest')}\n"
    status, errors = _check(tmp_path, lock)
    assert status == 1
    assert f"numpy: installed {NUMPY}, locked at 0.0.1" in errors
    assert "no-such-package: not installed, locked at 1.0" in errors
    assert "pytest:" not in errors
    assert "pip install -r" in errors


@pytest.mark.parametrize(
    ("lock", "message"),
    [
        pytest.param(f"numpy=={NUMPY}\nscipy>=1.13\n", "line 2 is not an exact pin", id="range"),
        pytest.param("-r requirements.txt\n", "line 1 is not an exact pin", id="include"),
        pytest.param("# only a comment\n", "no pinned packages found", id="empty"),
    ],
)
def test_unreadable_lock_fails(tmp_path: Path, lock: str, message: str) -> None:
    """A lock file that is not made of exact pins fails instead of passing."""
    status, errors = _check(tmp_path, lock)
    assert status == 1
    assert message in errors
