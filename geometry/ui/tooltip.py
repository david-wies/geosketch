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

"""A small delayed tooltip for hover and keyboard focus."""

import tkinter as tk
from tkinter import ttk

DELAY_MS = 500
"""Time the pointer or the focus stays on a widget before its tooltip shows."""

_GAP = 4
_WRAP_PIXELS = 320


class Tooltip:
    """Text shown next to a widget while it is hovered or has the keyboard focus.

    It hides when the pointer or the focus leaves, on a button press, on Escape anywhere
    in the window and when the widget is destroyed. Existing bindings are kept.

    Parameters
    ----------
    widget : tk.Widget
        The widget to describe.
    text : str
        Text of the tooltip. Nothing shows while it is empty.

    Fields
    ------
    text : str
        The text shown the next time; may be changed at any time.
    popup : tk.Toplevel | None
        The window on screen, or None while the tooltip is hidden.
    """

    def __init__(self, widget: tk.Widget, text: str) -> None:
        self.text = text
        self.popup: tk.Toplevel | None = None
        self._widget = widget
        self._job: str | None = None
        self._escape_binding: str | None = None
        for sequence in ("<Enter>", "<FocusIn>"):
            widget.bind(sequence, self._schedule, add="+")
        for sequence in ("<Leave>", "<FocusOut>", "<ButtonPress>", "<Destroy>"):
            widget.bind(sequence, self._on_hide, add="+")

    @property
    def is_visible(self) -> bool:
        """Whether the tooltip is on screen."""
        return self.popup is not None

    def hide(self) -> None:
        """Remove the tooltip and cancel a pending one."""
        if self._job is not None:
            self._widget.after_cancel(self._job)
            self._job = None
        if self._escape_binding is not None:
            self._widget.winfo_toplevel().unbind("<Escape>", self._escape_binding)
            self._escape_binding = None
        if self.popup is not None:
            self.popup.destroy()
            self.popup = None

    def _schedule(self, _event: tk.Event[tk.Misc]) -> None:
        self.hide()
        # Bound already now, so that Escape also stops a tooltip that is still pending.
        self._escape_binding = self._widget.winfo_toplevel().bind("<Escape>", self._on_hide, "+")
        self._job = self._widget.after(DELAY_MS, self._show)

    def _on_hide(self, _event: tk.Event[tk.Misc]) -> None:
        self.hide()

    def _show(self) -> None:
        self._job = None
        if not self.text:
            return
        widget = self._widget
        popup = self.popup = tk.Toplevel(widget)
        popup.withdraw()
        popup.overrideredirect(True)
        ttk.Label(
            popup,
            text=self.text,
            background="#ffffff",
            foreground="#222222",
            relief="solid",
            borderwidth=1,
            padding=(6, 3),
            wraplength=_WRAP_PIXELS * widget.winfo_fpixels("1i") / 96,
        ).pack()
        popup.update_idletasks()
        width, height = popup.winfo_reqwidth(), popup.winfo_reqheight()
        x = min(widget.winfo_rootx(), widget.winfo_screenwidth() - width)
        y = widget.winfo_rooty() + widget.winfo_height() + _GAP
        if y + height > widget.winfo_screenheight():
            # No room below, as for the status bar: show it above.
            y = widget.winfo_rooty() - height - _GAP
        popup.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        popup.deiconify()
