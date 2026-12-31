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

"""Tests that Tk windows can be opened, and of the `tk_root` fixture's helpers."""

import tkinter

import pytest

from tests.conftest import create_tk_root, destroy_tk_root, handle_tk_error, open_tk_root

NO_DISPLAY_ERRORS = [
    "no display name and no $DISPLAY environment variable",
    'couldn\'t connect to display ":99"',
]
# Caught together, because an uncaught skip would skip the test instead of failing it.
SKIP_OR_FAIL = (pytest.skip.Exception, pytest.fail.Exception)


def test_tk_root_opens_and_destroys() -> None:
    root = create_tk_root()
    root.update()
    assert root.winfo_exists()

    root.destroy()

    with pytest.raises(tkinter.TclError, match="application has been destroyed"):
        root.winfo_exists()


def test_fixture_yields_a_withdrawn_root(tk_root: tkinter.Tk) -> None:
    assert tk_root.state() == "withdrawn"


def test_window_is_destroyed_on_exit() -> None:
    with open_tk_root() as root:
        assert root.winfo_exists()

    with pytest.raises(tkinter.TclError, match="application has been destroyed"):
        root.winfo_exists()


def test_errors_in_callbacks_are_raised_on_exit() -> None:
    first, second = ValueError("first"), KeyError("second")

    def fail(error: Exception) -> None:
        raise error

    with pytest.raises(ExceptionGroup, match="Tk callbacks") as raised, open_tk_root() as root:
        root.after_idle(fail, first)
        root.after_idle(fail, second)
        root.update()

    assert raised.value.exceptions == (first, second)


def test_fixture_tolerates_a_destroyed_root(tk_root: tkinter.Tk) -> None:
    # The assertion is the fixture teardown, which must not raise.
    tk_root.destroy()


@pytest.mark.parametrize("message", NO_DISPLAY_ERRORS)
@pytest.mark.parametrize("environ", [{}, {"CI": ""}])
def test_no_display_skips_outside_ci(message: str, environ: dict[str, str]) -> None:
    with pytest.raises(pytest.skip.Exception, match="Tk cannot open a display"):
        handle_tk_error(tkinter.TclError(message), environ)


@pytest.mark.parametrize("message", NO_DISPLAY_ERRORS)
@pytest.mark.parametrize("ci", ["true", "1"])
def test_no_display_fails_in_ci(message: str, ci: str) -> None:
    with pytest.raises(SKIP_OR_FAIL, match="Tk cannot open a display") as raised:
        handle_tk_error(tkinter.TclError(message), {"CI": ci})

    assert raised.type is pytest.fail.Exception


def test_create_tk_root_reads_the_real_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_display() -> None:
        raise tkinter.TclError(NO_DISPLAY_ERRORS[0])

    monkeypatch.setattr(tkinter, "Tk", no_display)
    monkeypatch.setenv("CI", "true")
    with pytest.raises(SKIP_OR_FAIL, match="Tk cannot open a display") as raised:
        create_tk_root()

    assert raised.type is pytest.fail.Exception


@pytest.mark.parametrize("environ", [{}, {"CI": "true"}])
def test_other_tk_errors_propagate(environ: dict[str, str]) -> None:
    error = tkinter.TclError("unknown option")

    with pytest.raises((tkinter.TclError, *SKIP_OR_FAIL)) as raised:
        handle_tk_error(error, environ)

    assert raised.value is error


def test_destroy_propagates_other_errors(
    tk_root: tkinter.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_destroy() -> None:
        raise tkinter.TclError("boom")

    with monkeypatch.context() as patch:
        patch.setattr(tk_root, "destroy", broken_destroy)
        with pytest.raises(tkinter.TclError, match="boom"):
            destroy_tk_root(tk_root)
