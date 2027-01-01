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

"""Tests of the shared tooltip."""

import tkinter
from collections.abc import Iterator
from tkinter import ttk

import pytest

from geometry.ui.tooltip import DELAY_MS, Tooltip


@pytest.fixture(name="button")
def fixture_button(tk_root: tkinter.Tk) -> Iterator[ttk.Button]:
    tk_root.deiconify()
    button = ttk.Button(tk_root, text="x")
    button.pack()
    tk_root.update()
    yield button


def _wait(root: tkinter.Tk) -> None:
    done = tkinter.BooleanVar(root)
    root.after(DELAY_MS + 100, done.set, True)
    root.wait_variable(done)


def _pending(root: tkinter.Tk) -> int:
    return len(root.tk.call("after", "info"))


@pytest.mark.parametrize("show", ["<Enter>", "<FocusIn>"])
@pytest.mark.parametrize("hide", ["<Leave>", "<FocusOut>", "<ButtonPress-1>"])
def test_shows_after_delay_and_hides(
    tk_root: tkinter.Tk, button: ttk.Button, show: str, hide: str
) -> None:
    tooltip = Tooltip(button, "Open (Ctrl+O)")
    button.event_generate(show)
    assert not tooltip.is_visible
    _wait(tk_root)
    assert tooltip.is_visible
    button.event_generate(hide)
    assert not tooltip.is_visible


def test_leaving_before_the_delay_shows_nothing(tk_root: tkinter.Tk, button: ttk.Button) -> None:
    tooltip = Tooltip(button, "Save")
    before = _pending(tk_root)
    button.event_generate("<Enter>")
    button.event_generate("<Leave>")
    assert _pending(tk_root) == before
    assert not tooltip.is_visible


def test_escape_anywhere_in_the_window_hides(tk_root: tkinter.Tk, button: ttk.Button) -> None:
    other = ttk.Entry(tk_root)
    other.pack()
    tooltip = Tooltip(button, "Save")
    button.event_generate("<Enter>")
    _wait(tk_root)
    other.focus_force()
    tk_root.update()
    other.event_generate("<Escape>")
    assert not tooltip.is_visible
    assert not tk_root.bind("<Escape>")


def test_keeps_existing_bindings(tk_root: tkinter.Tk, button: ttk.Button) -> None:
    calls: list[str] = []
    button.bind("<Enter>", lambda _event: calls.append("widget"))
    tk_root.bind("<Escape>", lambda _event: calls.append("window"))
    tooltip = Tooltip(button, "Save")
    button.event_generate("<Enter>")
    _wait(tk_root)
    button.focus_force()
    tk_root.update()
    button.event_generate("<Escape>")
    assert calls == ["widget", "window"]
    assert not tooltip.is_visible


def test_stays_on_the_screen(tk_root: tkinter.Tk, button: ttk.Button) -> None:
    tooltip = Tooltip(button, "A rather long tooltip text")
    tk_root.geometry(f"+{tk_root.winfo_screenwidth() - 20}+{tk_root.winfo_screenheight() - 20}")
    tk_root.update()
    button.event_generate("<Enter>")
    _wait(tk_root)
    tk_root.update()
    popup = tooltip.popup
    assert popup is not None
    assert popup.winfo_rootx() + popup.winfo_width() <= tk_root.winfo_screenwidth()
    assert popup.winfo_rooty() + popup.winfo_height() <= tk_root.winfo_screenheight()


def test_empty_text_shows_nothing(tk_root: tkinter.Tk, button: ttk.Button) -> None:
    tooltip = Tooltip(button, "")
    button.event_generate("<Enter>")
    _wait(tk_root)
    assert not tooltip.is_visible


@pytest.mark.parametrize("visible", [False, True])
def test_destroying_the_widget_cancels_the_job(
    tk_root: tkinter.Tk, button: ttk.Button, visible: bool
) -> None:
    before = _pending(tk_root)
    tooltip = Tooltip(button, "Save")
    button.event_generate("<Enter>")
    if visible:
        _wait(tk_root)
    button.destroy()
    assert _pending(tk_root) == before
    assert not tooltip.is_visible
    assert not tk_root.bind("<Escape>")
