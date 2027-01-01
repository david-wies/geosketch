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

"""Collapsible side column of the main window."""

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from typing import Literal

COLLAPSED_WIDTH = 40
"""Width of a collapsed panel, in pixels."""

MIN_EXPANDED_WIDTH = 200
"""Smallest width a sash drag leaves an expanded panel, in pixels."""

_BUTTON_SIZE = 32
_CHEVRON_SIZE = 16
_PADDING = (COLLAPSED_WIDTH - _BUTTON_SIZE) // 2


class SidePanel(ttk.Frame):  # pylint: disable=too-many-ancestors
    """Collapsible pane with a header and an empty body.

    The panel adds itself as the next pane of `panes`, so create the panels in
    their left-to-right order. The pane never stretches: a window resize changes
    its width only when the centre pane cannot shrink further.

    Collapsed, the panel is `COLLAPSED_WIDTH` wide and shows only its chevron
    button. Dragging the sash of a collapsed panel outwards expands it at the
    dragged width, but not below `MIN_EXPANDED_WIDTH`.

    Parameters
    ----------
    panes : tk.PanedWindow
        The horizontal paned window that holds the panel.
    title : str
        Text of the header.
    side : {"left", "right"}
        Side of the window, which sets where the chevron sits and points.
    width : int
        Initial width in pixels.

    Fields
    ------
    body : ttk.Frame
        Container for the content of the panel.
    button : ttk.Button
        Chevron button that collapses and expands the panel.
    """

    def __init__(
        self, panes: tk.PanedWindow, title: str, side: Literal["left", "right"], width: int
    ) -> None:
        super().__init__(panes)
        self._panes = panes
        self._expanded_width = width
        self._collapsed = False
        # The chevron sits next to the sash and points the way the edge will move.
        self._chevrons = ("‹", "›") if side == "left" else ("›", "‹")
        button_column, title_column = (1, 0) if side == "left" else (0, 1)

        self.columnconfigure(title_column, weight=1)
        self.rowconfigure(1, weight=1)

        self._title = ttk.Label(self, text=title)
        self._title.grid(row=0, column=title_column, sticky="w", padx=8)

        # The button has a fixed size in pixels, but the normal padding and font grow with
        # the screen density and would cut the chevron off. Tk drops a font without a reference.
        self._chevron_font = tkfont.nametofont("TkDefaultFont", root=self).copy()
        self._chevron_font.configure(size=-_CHEVRON_SIZE)
        ttk.Style(self).configure("Chevron.TButton", padding=0, font=self._chevron_font)
        # ttk sizes buttons in characters; the box fixes the hit area in pixels.
        box = ttk.Frame(self, width=_BUTTON_SIZE, height=_BUTTON_SIZE)
        box.grid(row=0, column=button_column, padx=_PADDING, pady=_PADDING)
        box.pack_propagate(False)
        self.button = ttk.Button(
            box,
            text=self._chevrons[0],
            command=self.toggle,
            style="Chevron.TButton",
            width=1,
            takefocus=True,
        )
        self.button.pack(fill="both", expand=True)
        for sequence in ("<Return>", "<KP_Enter>"):
            self.button.bind(sequence, lambda _event: self.button.invoke())

        self.body = ttk.Frame(self)
        self.body.grid(row=1, column=0, columnspan=2, sticky="nsew")

        panes.add(self, width=width, minsize=MIN_EXPANDED_WIDTH, stretch="never")
        # A left panel has its own sash on its right, and a right panel on its left.
        pane = len(panes.panes()) - 1
        self._sash = pane if side == "left" else pane - 1
        self._pressed_width: int | None = None
        self._last_x: int | None = None
        self._is_unsettled = False
        # Tk also drags the sash with the middle button.
        for button in (1, 2):
            panes.bind(f"<ButtonPress-{button}>", self._on_sash_press, add="+")
            panes.bind(f"<B{button}-Motion>", self._on_sash_motion, add="+")
            panes.bind(f"<ButtonRelease-{button}>", self._on_sash_release, add="+")

    @property
    def collapsed(self) -> bool:
        """True while only the chevron is shown."""
        return self._collapsed

    def toggle(self) -> None:
        """Collapse an expanded panel, or expand a collapsed one."""
        if self._collapsed:
            self.expand()
        else:
            self.collapse()

    def collapse(self) -> None:
        """Shrink the panel to its chevron."""
        if self._collapsed:
            return
        self._collapsed = True
        self._title.grid_remove()
        self.body.grid_remove()
        self.button.configure(text=self._chevrons[1])
        self._panes.paneconfigure(self, width=COLLAPSED_WIDTH, minsize=COLLAPSED_WIDTH)

    def expand(self) -> None:
        """Restore the width that the panel started with or was last dragged to."""
        if self._collapsed:
            self._show(self._expanded_width)

    def _show(self, width: int) -> None:
        self._expanded_width = width
        self._collapsed = False
        self._title.grid()
        self.body.grid()
        self.button.configure(text=self._chevrons[0])
        self._panes.paneconfigure(self, width=width, minsize=MIN_EXPANDED_WIDTH)

    def _on_sash_press(self, event: tk.Event[tk.Misc]) -> None:
        # Once the canvas cannot shrink, a drag of the other sash squeezes this panel.
        is_own_sash = self._panes.identify(event.x, event.y)[:1] == (self._sash,)
        self._pressed_width = self.winfo_width() if is_own_sash else None
        self._last_x, self._is_unsettled = event.x, True

    def _on_sash_motion(self, event: tk.Event[tk.Misc]) -> None:
        # Tk lays the panes out only when idle. A press or a move of zero pixels leaves
        # wrong widths until then, and the next move would keep them. Other moves do not
        # wait, because that also draws the canvas and the sash would trail the pointer.
        if self._is_unsettled:
            self._panes.update_idletasks()
        self._last_x, self._is_unsettled = event.x, event.x == self._last_x

    def _on_sash_release(self, _event: tk.Event[tk.Misc]) -> None:
        # Tk applies the last step of a drag only when idle.
        self._panes.update_idletasks()
        # Only a drag sets the width that is remembered, and a click changes nothing.
        # Tk does not update the -width option of the pane.
        width = self.winfo_width()
        if self._pressed_width not in (None, width):
            self._show(max(width, MIN_EXPANDED_WIDTH))
