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

"""Fixtures shared by the test suite."""

import os
import tkinter
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import NoReturn

import pytest

# The starts of the messages Tk raises when it has no display to open.
_NO_DISPLAY_MESSAGES = (
    "no display name and no $DISPLAY environment variable",
    "couldn't connect to display",
)


def handle_tk_error(error: tkinter.TclError, environ: Mapping[str, str]) -> NoReturn:
    """Skip or fail the current test when Tk could not open a display.

    A developer machine without a display skips. CI fails instead, so that it
    can never pass with the UI tests silently left out.

    Parameters
    ----------
    error : tkinter.TclError
        The error raised while creating the root window.
    environ : Mapping[str, str]
        Environment variables; a non-empty ``CI`` marks a CI run.

    Raises
    ------
    tkinter.TclError
        `error` itself, if it is about anything other than a missing display.
    """
    message = str(error)
    if not message.startswith(_NO_DISPLAY_MESSAGES):
        raise error
    reason = f"Tk cannot open a display: {message}"
    if environ.get("CI"):
        pytest.fail(reason, pytrace=False)
    pytest.skip(reason)


def create_tk_root() -> tkinter.Tk:
    """Create a Tk root window, skipping or failing the test without a display."""
    try:
        return tkinter.Tk()
    except tkinter.TclError as error:
        handle_tk_error(error, os.environ)


def destroy_tk_root(root: tkinter.Tk) -> None:
    """Destroy `root`, doing nothing if it is already destroyed."""
    try:
        root.destroy()
    except tkinter.TclError as error:
        if "application has been destroyed" not in str(error):
            raise


@contextmanager
def open_tk_root() -> Iterator[tkinter.Tk]:
    """Open a withdrawn Tk root window and destroy it on exit.

    Raises
    ------
    BaseExceptionGroup
        On exit, if event handlers or `after` callbacks raised anything but
        SystemExit, which tkinter handles itself. Tk only
        prints such errors, so a test would pass in spite of them.
    """
    root = create_tk_root()
    errors: list[BaseException] = []
    root.report_callback_exception = lambda _type, error, _traceback: errors.append(error)
    try:
        root.withdraw()
        yield root
    finally:
        destroy_tk_root(root)
    if errors:
        raise BaseExceptionGroup("errors in Tk callbacks", errors)


@pytest.fixture
def tk_root() -> Iterator[tkinter.Tk]:
    """Yield the window of `open_tk_root` for the duration of the test."""
    with open_tk_root() as root:
        yield root
