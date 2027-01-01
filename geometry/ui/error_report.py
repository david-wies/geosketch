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

"""Shows errors that no one handled, which Tk only prints."""

import logging
import tkinter as tk
from tkinter import messagebox
from types import TracebackType

from geometry.persistence.schema import shorten

__all__ = ["show_unhandled_errors"]

_LOGGER = logging.getLogger(__name__)


def show_unhandled_errors(root: tk.Tk) -> None:
    """Log and show every error that leaves an event handler of ``root``.

    An error that arrives while another one is shown is only logged, so that a failing
    redraw cannot pile up dialogs.
    """
    is_showing = False

    def report(
        kind: type[BaseException], error: BaseException, traceback: TracebackType | None
    ) -> None:
        nonlocal is_showing
        _LOGGER.error("Unhandled error", exc_info=(kind, error, traceback))
        if is_showing:
            return
        is_showing = True
        try:
            reason = shorten(str(error)) or kind.__name__
            messagebox.showerror(
                "Unexpected error",
                f"The last action did not finish:\n\n{reason}\n\n"
                "If the project looks wrong, save it under a new name.",
                parent=root,
            )
        finally:
            is_showing = False

    root.report_callback_exception = report
