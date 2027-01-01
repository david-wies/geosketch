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

"""Tests of the dialog for unhandled errors."""

import logging
import sys
import tkinter
from typing import Any
from unittest import mock

import pytest

from geometry.ui.error_report import show_unhandled_errors


def _report(root: Any, error: Exception) -> None:
    try:
        raise error
    except type(error):
        root.report_callback_exception(*sys.exc_info())


def test_an_error_is_logged_and_shown(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    show = mock.Mock()
    monkeypatch.setattr("tkinter.messagebox.showerror", show)
    root = mock.Mock(spec=tkinter.Tk)
    show_unhandled_errors(root)
    with caplog.at_level(logging.ERROR):
        _report(root, ValueError("Axis limits cannot be NaN or Inf"))
        _report(root, KeyError())
    assert "Axis limits cannot be NaN or Inf" in show.call_args_list[0].args[1]
    assert "KeyError" in show.call_args_list[1].args[1]
    assert [record.exc_info is not None for record in caplog.records] == [True, True]


def test_an_error_behind_an_open_dialog_is_only_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    root = mock.Mock(spec=tkinter.Tk)
    show = mock.Mock(side_effect=lambda *_args, **_kwargs: _report(root, ValueError("second")))
    monkeypatch.setattr("tkinter.messagebox.showerror", show)
    show_unhandled_errors(root)
    _report(root, ValueError("first"))
    show.assert_called_once()
    assert len(caplog.records) == 2
