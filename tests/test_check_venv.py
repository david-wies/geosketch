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


def _run(cwd: Path, *options: str) -> tuple[int, str]:
    """Check ``lock.txt`` in ``cwd`` and return the exit status and error output."""
    command = [sys.executable, *options, str(SCRIPT), "lock.txt"]
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)
    return result.returncode, result.stderr


def _check(tmp_path: Path, lock: str) -> tuple[int, str]:
    """Return the exit status and error output for a lock file holding ``lock``."""
    (tmp_path / "lock.txt").write_text(lock, encoding="utf-8")
    return _run(tmp_path)


@pytest.mark.parametrize(
    "lock",
    [
        pytest.param(f"# header\n\nnumpy=={NUMPY}\n    # via scipy\n", id="comments"),
        pytest.param(f"NumPy=={NUMPY}\n", id="name-case"),
        pytest.param(f"numpy[extra]=={NUMPY}\n", id="extra"),
        pytest.param(f'numpy=={NUMPY} ; python_version >= "3.14"\n', id="marker"),
        pytest.param(
            f'numpy=={NUMPY}\nno-such-package==1.0 ; sys_platform == "no-such-os"\n',
            id="other-platform",
        ),
        pytest.param(f"pytest_cov=={version('pytest-cov')}\n", id="underscore"),
    ],
)
def test_matching_packages_pass(tmp_path: Path, lock: str) -> None:
    """Packages at their locked versions pass without output."""
    assert _check(tmp_path, lock) == (0, "")


def test_every_mismatch_is_reported(tmp_path: Path) -> None:
    """Wrong and missing packages are all listed, with the command that fixes them."""
    lock = f"no-such-package==1.0\nnumpy==0.0.1\npytest=={version('pytest')}\n"
    status, errors = _check(tmp_path, lock)
    assert status == 1
    assert f"numpy: installed {NUMPY}, locked at 0.0.1" in errors
    assert "no-such-package: not installed, locked at 1.0" in errors
    assert "pytest:" not in errors
    assert ".venv/bin/python -m pip install -r lock.txt" in errors


@pytest.mark.parametrize(
    "locked",
    [
        pytest.param("0.0.1", id="older"),
        pytest.param(f"{NUMPY}.1", id="slightly-newer"),
        pytest.param(NUMPY.rpartition(".")[0], id="truncated"),
    ],
)
def test_any_other_version_fails(tmp_path: Path, locked: str) -> None:
    """Only the exact locked version passes, however close the installed one is."""
    status, errors = _check(tmp_path, f"numpy=={locked}\n")
    assert status == 1
    assert f"numpy: installed {NUMPY}, locked at {locked}\n" in errors


def test_own_virtualenv_is_installed_into(tmp_path: Path) -> None:
    """With a real ``.venv`` directory the fix is a plain install."""
    (tmp_path / ".venv").mkdir()
    status, errors = _check(tmp_path, "numpy==0.0.1\n")
    assert status == 1
    assert "To fix it, run: .venv/bin/python -m pip install -r lock.txt\n" in errors
    assert "rm .venv" not in errors


def test_shared_virtualenv_is_not_offered_for_install(tmp_path: Path) -> None:
    """With a symlinked ``.venv`` the fix replaces the link before installing."""
    (tmp_path / "shared").mkdir()
    (tmp_path / ".venv").symlink_to("shared")
    status, errors = _check(tmp_path, "numpy==0.0.1\n")
    assert status == 1
    install = ".venv/bin/python -m pip install -r lock.txt"
    assert f"rm .venv && python3 -m venv .venv && {install}\n" in errors


def test_virtualenv_without_packages_fails(tmp_path: Path) -> None:
    """An empty virtualenv gets an explanation instead of a traceback."""
    (tmp_path / "lock.txt").write_text(f"numpy=={NUMPY}\n", encoding="utf-8")
    status, errors = _run(tmp_path, "-S")  # -S hides the installed packages
    assert status == 1
    assert "packaging is not installed" in errors
    assert "Traceback" not in errors


@pytest.mark.parametrize(
    ("lock", "message"),
    [
        pytest.param(f"numpy=={NUMPY}\nscipy>=1.13\n", "line 2 is not an exact pin", id="range"),
        pytest.param("numpy==2.*\n", "line 1 is not an exact pin", id="wildcard"),
        pytest.param("-r requirements.txt\n", "line 1 is not an exact pin", id="include"),
        pytest.param("# only a comment\n", "no pinned packages found", id="empty"),
    ],
)
def test_unreadable_lock_fails(tmp_path: Path, lock: str, message: str) -> None:
    """A lock file that is not made of exact pins fails instead of passing."""
    status, errors = _check(tmp_path, lock)
    assert status == 1
    assert message in errors


def test_missing_lock_fails(tmp_path: Path) -> None:
    """A lock file that does not exist is reported by name."""
    status, errors = _run(tmp_path)
    assert status == 1
    assert errors.startswith("lock.txt: ")
    assert "Traceback" not in errors
