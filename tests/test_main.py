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

"""Tests of the command-line entry point."""

import os
import subprocess
import sys
import tkinter
from unittest import mock

import pytest

from geometry.__main__ import main


def _run_without_display(*args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    return subprocess.run(
        [sys.executable, "-m", "geometry", *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_version_needs_no_display() -> None:
    result = _run_without_display("--version")
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("GeoSketch v")


def test_no_display_exits_with_one_line() -> None:
    result = _run_without_display()
    assert result.returncode == 1
    lines = result.stderr.strip().splitlines()
    assert len(lines) == 1, result.stderr
    assert lines[0].startswith("geosketch: cannot open a window:")


def test_version_in_process(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("geometry.__main__.APP_VERSION", "9.8.7")
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == "GeoSketch v9.8.7\n"


def test_usage_names_the_command(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["--help"])
    assert capsys.readouterr().out.startswith("usage: geosketch ")


def test_tcl_error_becomes_exit_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tkinter, "Tk", mock.Mock(side_effect=tkinter.TclError("no display")))
    with pytest.raises(SystemExit) as exit_info:
        main([])
    assert exit_info.value.code == "geosketch: cannot open a window: no display"


def test_no_arguments_opens_window_and_runs_mainloop(monkeypatch: pytest.MonkeyPatch) -> None:
    root = mock.Mock()
    window = mock.Mock()
    monkeypatch.setattr(tkinter, "Tk", mock.Mock(return_value=root))
    monkeypatch.setattr("geometry.__main__.MainWindow", window)
    main([])
    window.assert_called_once_with(root)
    assert not isinstance(root.report_callback_exception, mock.Mock)
    root.mainloop.assert_called_once_with()
