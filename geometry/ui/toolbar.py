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

"""The icon toolbar above the three columns of the main window."""

import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import ttk
from typing import Literal

from geometry.ui.icons import DISABLED_COLOR, icon_png, icon_size
from geometry.ui.tooltip import Tooltip
from geometry.utils.events import HISTORY_CHANGED, EventBus

_PULSE_INTERVAL_MS = 700
_PULSE_COLOR = "#ffd9a0"
_PRESSED_COLOR = "#c3c3c3"
_HOVER_COLOR = "#ececec"
# Smallest hit area in pixels at 96 per inch, and the room around the icon in it.
_HIT_SIZE = 32
_ICON_MARGIN = 12

_STYLE = "Toolbar.Toolbutton"
_PULSE_STYLE = "Pulse.Toolbar.Toolbutton"


@dataclass(frozen=True)
class ToolbarCommands:
    """What the buttons of :class:`AppToolbar` run.

    Fields
    ------
    open, save, undo, redo, refresh : Callable[[], object]
        The actions of the buttons of the same name.
    toggle_pan, toggle_zoom_tool : Callable[[], object]
        Switch the canvas tool. The owner reports the result with
        :meth:`AppToolbar.show_tool`.
    options : Callable[[], object] | None
        Opens the Options dialog. None disables the button.
    """

    open: Callable[[], object]
    save: Callable[[], object]
    undo: Callable[[], object]
    redo: Callable[[], object]
    refresh: Callable[[], object]
    toggle_pan: Callable[[], object]
    toggle_zoom_tool: Callable[[], object]
    options: Callable[[], object] | None


class AppToolbar(ttk.Frame):  # pylint: disable=too-many-ancestors
    """Open, Save, Undo, Redo, Refresh, Pan, Zoom and Options as icon buttons.

    Undo and Redo start disabled and follow ``HISTORY_CHANGED``. The keyboard shortcuts
    named in the tooltips are bound by the owner, not here.

    Parameters
    ----------
    parent : tk.Misc
        Parent widget.
    bus : EventBus
        Bus on which the history announces its changes.
    commands : ToolbarCommands
        What the buttons run.

    Fields
    ------
    buttons : dict[str, ttk.Button | ttk.Checkbutton]
        The buttons from left to right, under the keys ``open``, ``save``, ``undo``,
        ``redo``, ``refresh``, ``pan``, ``zoom`` and ``options``. Pan and Zoom are
        check buttons. Each ``text`` is the name of the button, which is not drawn.
    tooltips : dict[str, Tooltip]
        The tooltips, under the same keys.
    """

    def __init__(self, parent: tk.Misc, bus: EventBus, commands: ToolbarCommands) -> None:
        super().__init__(parent, padding=2)
        self._bus = bus
        self._pulse_job: str | None = None
        self.buttons: dict[str, ttk.Button | ttk.Checkbutton] = {}
        self.tooltips: dict[str, Tooltip] = {}

        style = ttk.Style(self)
        style.configure(_STYLE, padding=0, anchor="center")
        style.map(
            _STYLE,
            background=[
                ("selected", _PRESSED_COLOR),
                ("pressed", _PRESSED_COLOR),
                ("active", _HOVER_COLOR),
            ],
        )
        # Listed states win over the plain setting, so hover and press are repeated.
        style.map(_PULSE_STYLE, background=[("pressed", _PRESSED_COLOR)])
        style.configure(_PULSE_STYLE, background=_PULSE_COLOR)

        density = self.winfo_fpixels("1i")
        self._icon_size = icon_size(density)
        self._box_size = max(
            round(_HIT_SIZE * max(density / 96, 1)), self._icon_size + _ICON_MARGIN
        )
        self._images: dict[tuple[str, str | None], tk.PhotoImage] = {}
        self._tool_vars = {name: tk.BooleanVar(self) for name in ("pan", "zoom")}
        self._tool: Literal["pan", "zoom"] | None = None

        self._add("open", "Open", "Open (Ctrl+O)", commands.open)
        self._add("save", "Save", "Save (Ctrl+S)", commands.save)
        self._separate()
        self._add("undo", "Undo", "Undo (Ctrl+Z)", commands.undo)
        self._add("redo", "Redo", "Redo (Ctrl+Y)", commands.redo)
        self._separate()
        self._add("refresh", "Refresh canvas", "Refresh canvas (F5)", commands.refresh)
        self._add_tool("pan", "Pan", "Pan", commands.toggle_pan)
        self._add_tool("zoom", "Zoom to rectangle", "Zoom to rectangle", commands.toggle_zoom_tool)
        self._separate()
        if commands.options is None:
            self._add("options", "Options", "Options (not available yet)", None)
        else:
            self._add("options", "Options", "Options", commands.options)
        for name in ("undo", "redo"):
            self.buttons[name].state(["disabled"])
        bus.subscribe(HISTORY_CHANGED, self._on_history_changed)

    def show_stale(self, stale: bool) -> None:
        """Make the Refresh button pulse with a badge while the canvas is out of date."""
        if stale == (self._pulse_job is not None):
            return
        button = self.buttons["refresh"]
        if stale:
            button["image"] = self._states("refresh_stale")
            self._pulse(lit=True)
        else:
            self._stop_pulse()
            button["image"] = self._states("refresh")
            button.configure(style=_STYLE)

    def show_tool(self, tool: Literal["pan", "zoom"] | None) -> None:
        """Show Pan or Zoom as pressed, or neither. Runs no command."""
        self._tool = tool
        for name, variable in self._tool_vars.items():
            variable.set(name == tool)

    def destroy(self) -> None:
        """Unsubscribe and cancel the pulse, then destroy the widget."""
        self._bus.unsubscribe(HISTORY_CHANGED, self._on_history_changed)
        self._stop_pulse()
        super().destroy()

    def _image(self, icon: str, color: str | None = None) -> tk.PhotoImage:
        """The image of `icon`, kept referenced because Tk does not keep it."""
        key = (icon, color)
        if key not in self._images:
            data = (
                icon_png(icon, self._icon_size)
                if color is None
                else icon_png(icon, self._icon_size, color)
            )
            self._images[key] = tk.PhotoImage(master=self, data=data)
        return self._images[key]

    def _states(self, icon: str) -> tuple[tk.PhotoImage, str, tk.PhotoImage]:
        """The value of the ``image`` option for `icon`, with its greyed variant."""
        return (self._image(icon), "disabled", self._image(icon, DISABLED_COLOR))

    def _box(self) -> ttk.Frame:
        # ttk sizes buttons in characters; the box fixes the hit area in pixels.
        box = ttk.Frame(self, width=self._box_size, height=self._box_size)
        box.pack(side="left")
        box.pack_propagate(False)
        return box

    def _add(self, name: str, label: str, tip: str, command: Callable[[], object] | None) -> None:
        button = ttk.Button(self._box(), style=_STYLE)
        if command is None:
            button.state(["disabled"])
        else:
            button.configure(command=command)
        self._finish(button, name, label, tip)

    def _add_tool(
        self, name: Literal["pan", "zoom"], label: str, tip: str, command: Callable[[], object]
    ) -> None:
        def run() -> None:
            # A click has already flipped the variable; only show_tool may change it.
            self.show_tool(self._tool)
            command()

        button = ttk.Checkbutton(
            self._box(), style=_STYLE, variable=self._tool_vars[name], command=run
        )
        self._finish(button, name, label, tip)

    def _finish(
        self, button: ttk.Button | ttk.Checkbutton, name: str, label: str, tip: str
    ) -> None:
        button.configure(text=label, compound="image")
        button["image"] = self._states(name)
        button.pack(fill="both", expand=True)
        for sequence in ("<Return>", "<KP_Enter>"):
            button.bind(sequence, lambda _event: button.invoke())
        self.buttons[name] = button
        self.tooltips[name] = Tooltip(button, tip)

    def _separate(self) -> None:
        ttk.Separator(self, orient="vertical").pack(side="left", fill="y", padx=4, pady=4)

    def _pulse(self, *, lit: bool) -> None:
        self.buttons["refresh"].configure(style=_PULSE_STYLE if lit else _STYLE)
        self._pulse_job = self.after(_PULSE_INTERVAL_MS, lambda: self._pulse(lit=not lit))

    def _stop_pulse(self) -> None:
        if self._pulse_job is not None:
            self.after_cancel(self._pulse_job)
            self._pulse_job = None

    def _on_history_changed(self, *, can_undo: bool, can_redo: bool) -> None:
        for name, enabled in (("undo", can_undo), ("redo", can_redo)):
            self.buttons[name].state(["!disabled" if enabled else "disabled"])
