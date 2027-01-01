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

"""The 2D canvas: a matplotlib figure in a Tk frame, redrawn only on demand.

:class:`CanvasView` draws the instructions of :mod:`geometry.services.render`. It
has two drawing paths. A full redraw rebuilds the scene and saves its pixels. A
selection change restores those pixels, draws only the highlight and copies only
the changed area to the screen. That takes the same time however many objects there
are, but longer for a highlight that spans the canvas than for a small one.

Nothing here imports from ``geometry.ui``, and the view does not listen to the
event bus: its owner calls it.
"""

from __future__ import annotations

import math
import tkinter as tk
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from matplotlib.axes import Axes
from matplotlib.backend_bases import LocationEvent, MouseEvent, ResizeEvent
from matplotlib.backends._backend_tk import NavigationToolbar2Tk
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Circle, FancyArrowPatch, Patch, Polygon
from matplotlib.ticker import MaxNLocator
from matplotlib.transforms import Bbox, BboxBase

from geometry.canvas.viewport import (
    EMPTY_SCENE_EXTENT,
    Extent,
    clip_to_extent,
    expand_to_aspect,
    fit_extent,
    limit_spans,
    scene_extent,
    zoom_extent,
)
from geometry.models import GeoObject
from geometry.models.point import Point
from geometry.project import Project
from geometry.services.render import (
    RenderInstruction,
    build_2d_highlight,
    build_2d_instructions,
)

__all__ = ["CanvasView"]

_ZOOM_STEP = 1.25
# The toolbar's names for its modes; any other mode means no tool.
_TOOL_OF_MODE: dict[str, Literal["pan", "zoom"]] = {"pan/zoom": "pan", "zoom rect": "zoom"}
_REDRAW_DELAY_MS = 150
_PULSE_INTERVAL_MS = 700

_REFRESH_TEXT = "↻ Refresh"
_STALE_TEXT = "● Refresh"
_PULSE_COLOR = "#ffd9a0"
# Makes the smallest toolbar button 32 pixels wide and high.
_BUTTON_PADDING = 2
# Pixels; the UI spec asks for 2, and Tk draws 1.
_FOCUS_OUTLINE = 2

# Space around the axes for the tick labels, axis labels and cursor read-out, in
# inches: left, bottom, right, top.
_MARGINS = (0.95, 0.6, 0.2, 0.15)
_MIN_AXES_FRACTION = 0.1
_TICK_LABEL_SIZE = 8.0
_TICK_SPACING_INCHES = 0.9
_MAX_TICK_INTERVALS = 9

# How far beyond the axes a line is drawn, as a fraction of the view. The axes cut
# it off, so its end caps are never seen.
_CLIP_OVERLAP = 0.05

# How far a stroke can reach from its path, in line widths. It is half of one along
# the path and a little more at a square end cap. This does not hold for mitered
# corners, which have no limit, so the render styles must round them.
_STROKE_REACH = 1.0
# Extra pixels for antialiasing and for snapping to whole pixels.
_PIXEL_MARGIN = 2.0
# Tk blends an area into the picture but copies a whole figure, which is faster
# per pixel. Above this fraction of the figure, copying it all takes less time.
_MAX_AREA_FRACTION = 0.8
# Each copy has a fixed cost. Two areas are copied one by one only if the box around
# both would add more than this fraction of the figure.
_MAX_WASTED_FRACTION = 0.1

# Limits whose span changes by less than this fraction were moved, not zoomed. It is
# above the rounding error of a pan at the deepest zoom, and less than a pixel.
_SAME_SPAN = 1e-4


@dataclass(frozen=True, eq=False)
class _Drawn:
    """An instruction and the artist that draws it."""

    instruction: RenderInstruction
    artist: Line2D | Patch

    def clip(self, extent: Extent) -> None:
        """Extend an infinite line or ray to the edge of ``extent``.

        Does nothing for the other kinds.
        """
        kind = self.instruction.kind
        if kind not in ("line", "ray") or not isinstance(self.artist, Line2D):
            return
        ends = clip_to_extent(self.instruction.coords, kind, extent)
        east, north = ([], []) if ends is None else ends.T
        self.artist.set(xdata=east, ydata=north)

    def extent(self, dpi: float) -> Bbox | None:
        """Return a box around all pixels of the artist, which must have been drawn.

        The box is in pixels from the lower left corner of the figure, and is not cut
        off at the axes. Returns None for a line or ray that misses the view.
        """
        artist = self.artist
        stroke = artist.get_linewidth()
        if isinstance(artist, Line2D):
            if np.size(artist.get_xydata()) == 0:
                return None
            stroke = max(stroke, artist.get_markeredgewidth())
        reach = _STROKE_REACH * stroke * dpi / 72.0
        return artist.get_window_extent().padded(reach + _PIXEL_MARGIN)


def _create_all(instructions: Iterable[RenderInstruction]) -> list[_Drawn]:
    return [_Drawn(instruction, _create_artist(instruction)) for instruction in instructions]


def _create_artist(instruction: RenderInstruction) -> Line2D | Patch:
    """Create the artist for ``instruction``, not yet on any axes."""
    coords, style = instruction.coords, instruction.style
    match instruction.kind:
        case "point" | "line" | "ray" | "segment":
            return Line2D(coords[:, 0], coords[:, 1], **style)
        case "arrow":
            return FancyArrowPatch(tuple(coords[0]), tuple(coords[1]), **style)
        case "polygon":
            return Polygon(coords, closed=True, **style)
        case "arc":
            return Circle(tuple(coords[0]), **style)


def _size(box: BboxBase) -> float:
    """Return the area of ``box`` in square pixels."""
    return box.width * box.height


def _axes_range(before: float, after: float, size: float) -> tuple[float, float]:
    """Return where the axes start and end, as fractions of a figure ``size`` inches long.

    Keeps the margins in inches, unless the window is so small that they would
    leave no room for the axes.
    """
    start, end = before / size, 1.0 - after / size
    if end - start >= _MIN_AXES_FRACTION:
        return start, end
    return (1.0 - _MIN_AXES_FRACTION) / 2, (1.0 + _MIN_AXES_FRACTION) / 2


def _follow(
    view: tuple[float, float], old: tuple[float, float], new: tuple[float, float]
) -> tuple[float, float]:
    """Return ``view`` in one direction after its limits went from ``old`` to ``new``.

    A pan moves the view and keeps its size, because the limits may be wider than the
    view. Anything else asks for the new limits.
    """
    low, high = sorted(map(float, new))
    if math.isclose(high - low, old[1] - old[0], rel_tol=_SAME_SPAN):
        offset = low - old[0]
        return view[0] + offset, view[1] + offset
    return low, high


def _press(event: tk.Event[tk.Misc]) -> str:
    """Press the toolbar button that has the focus, in place of what Tk does."""
    assert isinstance(event.widget, tk.Button | tk.Checkbutton)
    event.widget.invoke()
    return "break"


class _MapAxes(Axes):  # pylint: disable=too-many-ancestors
    """Axes whose position and limits are set by ``arrange`` instead of matplotlib.

    Matplotlib calls :meth:`apply_aspect` at the start of every draw, including
    those that :class:`CanvasView` does not start: TkAgg draws after a resize and
    the toolbar after each step of a drag. Its own version keeps circles round by
    changing the limits it finds, so the view would drift with every resize.

    The toolbar history holds views instead of limits for the same reason: limits fit
    only the window shape they were made for.

    Parameters
    ----------
    fig : matplotlib.figure.Figure
        The figure to belong to.
    arrange : Callable[[], None]
        Sets the position and the limits of these axes.
    get_view : Callable[[], Extent]
        Returns the view to record in the history.
    set_view : Callable[[Extent], None]
        Moves to a view from the history.
    """

    def __init__(
        self,
        fig: Figure,
        arrange: Callable[[], None],
        get_view: Callable[[], Extent],
        set_view: Callable[[Extent], None],
    ) -> None:
        super().__init__(fig, (0.0, 0.0, 1.0, 1.0))
        self._arrange = arrange
        # These two replace methods of Axes, which the toolbar history calls.
        self._get_view = get_view
        self._set_view = set_view

    def apply_aspect(self, position: Bbox | None = None) -> None:
        """Make the axes fit the window, with one scale for both directions."""
        self._arrange()

    def drag_pan(self, button: Any, key: str | None, x: float, y: float) -> None:
        """Pan or zoom during a drag, and report both new limits together.

        Matplotlib reports each direction as soon as it is set. ``arrange`` would then
        change the other one before matplotlib sets it.
        """
        with self.callbacks.blocked():
            super().drag_pan(button, key, x, y)
        self.callbacks.process("xlim_changed", self)

    def _set_view_from_bbox(
        self,
        bbox: Any,
        direction: str = "in",
        mode: str | None = None,
        twinx: bool = False,
        twiny: bool = False,
    ) -> None:
        """Zoom to a rectangle drawn on everything that is visible.

        A rectangle across the whole axes does not change the limits in that direction,
        so the view must hold them already. While the x or y key is held, only that
        direction zooms, and the other one keeps its view.
        """
        visible, view = Extent(*map(float, self.viewLim.extents)), self._get_view()
        east = view if mode == "y" else visible
        north = view if mode == "x" else visible
        self._set_view(Extent(east.east_min, north.north_min, east.east_max, north.north_max))
        # Both new limits are reported together, as in drag_pan.
        with self.callbacks.blocked():
            super()._set_view_from_bbox(bbox, direction, mode, twinx, twiny)  # pyright: ignore[reportAttributeAccessIssue]
        self.callbacks.process("xlim_changed", self)


class _Canvas(FigureCanvasTkAgg):
    """A canvas whose pending draw can be cancelled.

    A pending ``draw_idle`` outlives the widget and then fails in the event loop.
    """

    is_closed = False

    def draw_idle(self) -> None:
        """Request a draw when Tk is idle, unless the canvas is closed."""
        if not self.is_closed:
            super().draw_idle()

    def close(self) -> None:
        """Cancel the pending draw and accept no new one."""
        self.is_closed = True
        if self._idle_draw_id:
            self.get_tk_widget().after_cancel(self._idle_draw_id)
            self._idle_draw_id = None


class _Toolbar(NavigationToolbar2Tk):  # pylint: disable=too-many-ancestors
    """The matplotlib toolbar without the subplot tool, and with a Refresh button.

    The button pulses while the picture is stale, and its symbol changes too, so
    that the state does not depend on seeing the colour. ``on_tool_change`` runs
    after the Pan or Zoom tool was switched on or off.

    Fields
    ------
    refresh_button : tk.Button
        Runs the ``on_refresh`` callback.
    is_stale : bool
        Whether the button shows that the picture is out of date. Read-only.
    """

    toolitems = tuple(
        item
        for item in NavigationToolbar2Tk.toolitems
        if item[0] in (None, "Home", "Back", "Forward", "Pan", "Zoom", "Save")
    )

    def __init__(
        self,
        canvas: FigureCanvasTkAgg,
        parent: tk.Misc,
        on_refresh: Callable[[], None],
        on_tool_change: Callable[[], None],
    ) -> None:
        super().__init__(canvas, parent, pack_toolbar=False)
        self._on_tool_change = on_tool_change
        self.refresh_button = tk.Button(
            self,
            text=_REFRESH_TEXT,
            command=on_refresh,
            relief="flat",
            overrelief="groove",
            borderwidth=1,
        )
        for button in self._buttons.values():
            button.pack_configure(ipadx=_BUTTON_PADDING, ipady=_BUTTON_PADDING)
        self.refresh_button.pack(side=tk.LEFT, padx=6, ipady=_BUTTON_PADDING)
        for button in (*self._buttons.values(), self.refresh_button):
            button.configure(highlightthickness=_FOCUS_OUTLINE)
            for sequence in ("<Return>", "<KP_Enter>"):
                button.bind(sequence, _press)
        # The two symbols of the Refresh button differ in width in some fonts.
        self._refresh_width = 0
        for text in (_STALE_TEXT, _REFRESH_TEXT):
            self.refresh_button.configure(text=text)
            self._refresh_width = max(self._refresh_width, self.refresh_button.winfo_reqwidth())
        # Matplotlib fixes the height at 50, which cuts the buttons off on a dense screen.
        border = self.winfo_pixels(self.cget("borderwidth"))
        button_height = max(
            button.winfo_reqheight() for button in (self.refresh_button, *self._buttons.values())
        )
        self.configure(height=max(50, button_height + 2 * (_BUTTON_PADDING + border)))
        self._normal_background = str(self.refresh_button.cget("background"))
        self._pulse_job: str | None = None

    @property
    def min_width(self) -> int:
        """The width in pixels below which the last button is cut off.

        The requested width of the frame does not tell, because matplotlib fixes it.
        """
        width = 2 * self.winfo_pixels(self.cget("borderwidth"))
        for child in self.pack_slaves():
            info = child.pack_info()
            # Tk gives a pair only for different left and right padding.
            padding = int(str(info["padx"])) + int(str(info["ipadx"]))
            width += child.winfo_reqwidth() + 2 * padding
        return width + self._refresh_width - self.refresh_button.winfo_reqwidth()

    @property
    def is_stale(self) -> bool:
        """Whether the button shows that the picture is out of date."""
        return self._pulse_job is not None

    def show_stale(self) -> None:
        """Start the pulse, unless it is already running."""
        if self._pulse_job is None:
            self.refresh_button.configure(text=_STALE_TEXT)
            self._pulse(lit=True)

    def show_fresh(self) -> None:
        """Stop the pulse and show the normal button."""
        self.stop_pulse()
        self.refresh_button.configure(text=_REFRESH_TEXT, background=self._normal_background)

    def stop_pulse(self) -> None:
        """Cancel the pending pulse step without touching the button."""
        if self._pulse_job is not None:
            self.after_cancel(self._pulse_job)
            self._pulse_job = None

    def _pulse(self, *, lit: bool) -> None:
        color = _PULSE_COLOR if lit else self._normal_background
        self.refresh_button.configure(background=color)
        self._pulse_job = self.after(_PULSE_INTERVAL_MS, lambda: self._pulse(lit=not lit))

    def pan(self, *args: Any) -> None:
        """Switch the Pan tool on or off."""
        mode = self.mode
        super().pan(*args)
        if self.mode != mode:
            self._on_tool_change()

    def zoom(self, *args: Any) -> None:
        """Switch the Zoom tool on or off."""
        mode = self.mode
        super().zoom(*args)
        if self.mode != mode:
            self._on_tool_change()

    def set_message(self, s: str) -> None:
        """Ignore messages: the view has its own cursor read-out."""

    def push_first_view(self) -> None:
        """Record the current view if there is no history yet, so Home returns to it."""
        if self._nav_stack() is None:  # pyright: ignore[reportAttributeAccessIssue]
            self.push_current()


class _CursorReadout:
    """Shows the map position of the pointer in the corner of the canvas and passes it on."""

    def __init__(
        self,
        parent: tk.Misc,
        canvas_widget: tk.Widget,
        axes: Axes,
        on_move: Callable[[tuple[float, float] | None], None] | None,
    ) -> None:
        self.label = tk.Label(parent, background="white", font=("TkDefaultFont", 9))
        self.label.place(in_=canvas_widget, relx=0.0, rely=1.0, anchor=tk.SW)
        self._axes = axes
        self._on_move = on_move
        self._pixel: tuple[float, float] | None = None

    def follow(self, pixel: tuple[float, float] | None) -> None:
        """Show the position at ``pixel`` of the canvas, or none if it is None."""
        self._pixel = pixel
        self.update()

    def update(self) -> None:
        """Show the position again, which changes when the view moves under the pointer."""
        if self._pixel is not None:
            east, north = map(float, self._axes.transData.inverted().transform(self._pixel))
            self.label.configure(text=f"E {east:.2f}, N {north:.2f}")
            if self._on_move is not None:
                self._on_move((east, north))
        elif self.label.cget("text"):
            self.label.configure(text="")
            if self._on_move is not None:
                self._on_move(None)


@dataclass(frozen=True, eq=False)
class _Picture:
    """What the last full redraw drew, without the highlight.

    Fields
    ------
    objects : dict[str, GeoObject]
        The object store at that time. A command replaces an entry of the store
        and never changes the object itself, so a copy of the dict is enough.
    points : dict[str, Point]
        The Points among ``objects``.
    scene : list[_Drawn]
        The instructions of the visible objects and their artists.
    """

    objects: dict[str, GeoObject]
    points: dict[str, Point]
    scene: list[_Drawn]

    @classmethod
    def of(cls, project: Project) -> _Picture:
        """Create the artists for ``project``, not yet on any axes."""
        objects = dict(project.objects)
        points = {obj_id: obj for obj_id, obj in objects.items() if isinstance(obj, Point)}
        return cls(objects, points, _create_all(build_2d_instructions(objects, points)))

    def highlight(self, obj_id: str | None) -> list[_Drawn]:
        """Create the artists that highlight ``obj_id`` in this picture."""
        return _create_all(build_2d_highlight(self.objects, self.points, obj_id))


@dataclass(frozen=True, eq=False)
class _Highlight:
    """The highlight on the screen.

    Fields
    ------
    items : list[_Drawn]
        Its instructions and artists. Empty if nothing is highlighted.
    area : BboxBase | None
        A box around its pixels when it was drawn, or None if it has none in view.
    """

    items: list[_Drawn]
    area: BboxBase | None


class CanvasView:  # pylint: disable=too-many-instance-attributes
    """A 2D map of the project with a navigation toolbar and a cursor read-out.

    The picture shows the project as it was at the last full redraw. A later
    change to the project only marks the view stale, which makes the Refresh
    button pulse. A full redraw happens on Refresh, fit, pan, zoom, window resize
    and project load, and when the owner calls :meth:`redraw_if_stale`. After a pan,
    zoom or resize it waits until the view has been still for a moment; until then
    the old scene is shown at the new position.

    The view keeps the rectangle that was asked for (by a fit, pan or zoom) apart
    from the axis limits, which are that rectangle widened to the shape of the
    window. The limits are always computed from the rectangle, so resizing the
    window back and forth returns to the same view, also after a pan or Home.

    Parameters
    ----------
    parent : tk.Misc
        The widget to fill. Destroying it also calls :meth:`teardown`.
    project : Project
        The project to draw. It is only read.
    on_cursor_move : Callable[[tuple[float, float] | None], None] | None, optional
        Called with the ``(easting, northing)`` under the pointer when the pointer
        moves over the axes and after every view change and redraw, and with None
        when the pointer leaves the axes or the window is resized.
    on_stale_change : Callable[[bool], None] | None, optional
        Called with the new value of :attr:`is_stale` when it changes. A redraw
        reports only its outcome: nothing if the view was fresh and stays fresh.
    on_tool_change : Callable[[Literal["pan", "zoom"] | None], None] | None, optional
        Called with the new :attr:`active_tool` when it changes, whether by a
        toolbar button or by :meth:`toggle_pan` or :meth:`toggle_zoom_tool`.

    Fields
    ------
    fig : matplotlib.figure.Figure
        The figure that fills the canvas.
    ax : matplotlib.axes.Axes
        The only axes, with easting to the right and northing up.
    canvas : FigureCanvasTkAgg
        The canvas embedded in ``parent``.
    toolbar : NavigationToolbar2Tk
        Home, Back, Forward, Pan, Zoom, Save and Refresh.
    is_stale : bool
        True if the project has changed since the last full redraw, or if that
        redraw failed. Read-only.
    active_tool : Literal["pan", "zoom"] | None
        The navigation tool that the pointer drives. Read-only.
    grid_visible : bool
        Whether the grid is drawn. Change it with :meth:`set_grid_visible`.
    """

    def __init__(
        self,
        parent: tk.Misc,
        project: Project,
        on_cursor_move: Callable[[tuple[float, float] | None], None] | None = None,
        *,
        on_stale_change: Callable[[bool], None] | None = None,
        on_tool_change: Callable[[Literal["pan", "zoom"] | None], None] | None = None,
    ) -> None:
        self._project = project
        self._on_stale_change = on_stale_change
        # The value of is_stale that on_stale_change knows.
        self._reported_stale = False
        self._on_tool_change = on_tool_change
        self._grid_visible = True
        self._fit_on_redraw = True
        self._redraw_job: str | None = None

        self._picture = _Picture({}, {}, [])
        self._highlight = _Highlight([], None)
        # Pixels of the scene without the highlight. None if they no longer match
        # the axis limits or the window size.
        self._background: Any = None

        self._view = EMPTY_SCENE_EXTENT
        self._limits = EMPTY_SCENE_EXTENT

        self._frame = tk.Frame(parent)
        self.fig = Figure()
        self.ax = self.fig.add_axes(
            _MapAxes(self.fig, self._arrange, lambda: self._view, self._set_view)
        )
        self.canvas = _Canvas(self.fig, master=self._frame)
        self.toolbar = _Toolbar(
            self.canvas,
            self._frame,
            on_refresh=self.full_redraw,
            on_tool_change=self._report_tool,
        )
        self.toolbar.pack(side=tk.TOP, fill=tk.X)
        widget = self.canvas.get_tk_widget()
        # No key works only on the canvas, and the focus would be invisible there.
        widget.configure(takefocus=False)
        widget.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self._readout = _CursorReadout(self._frame, widget, self.ax, on_cursor_move)
        self._frame.pack(fill=tk.BOTH, expand=True)
        self._style_axes()

        self._canvas_callbacks = [
            self.canvas.mpl_connect("resize_event", self._on_resize),
            self.canvas.mpl_connect("motion_notify_event", self._on_pointer),
            self.canvas.mpl_connect("figure_leave_event", self._on_pointer_left),
        ]
        for event in ("xlim_changed", "ylim_changed"):
            self.ax.callbacks.connect(event, self._on_limits_changed)
        self._frame.bind("<Destroy>", self._on_destroy)
        self.full_redraw()

    @property
    def is_stale(self) -> bool:
        """Whether the picture is out of date."""
        return self.toolbar.is_stale

    @property
    def active_tool(self) -> Literal["pan", "zoom"] | None:
        """The navigation tool that the pointer drives, or None."""
        return _TOOL_OF_MODE.get(self.toolbar.mode)

    @property
    def grid_visible(self) -> bool:
        """Whether the grid is drawn."""
        return self._grid_visible

    @property
    def min_width(self) -> int:
        """The width in pixels that the view needs to show every toolbar button."""
        return self.toolbar.min_width

    def mark_stale(self) -> None:
        """Show that the picture is out of date. Does not redraw."""
        if not self.canvas.is_closed:
            self.toolbar.show_stale()
            self._report_stale()

    def redraw_if_stale(self) -> None:
        """Do a full redraw if the picture is out of date."""
        if self.is_stale:
            self.full_redraw()

    def full_redraw(self) -> None:
        """Draw the project as it is now, with its selection highlighted.

        The view stays where it is, unless a new project was opened or the
        previous picture was empty; then it is fitted to the scene.

        Raises
        ------
        KeyError, TypeError, ValueError
            If an object cannot be drawn. The old picture stays, and the view is
            stale. See :func:`~geometry.services.render.build_2d_instructions`.
        """
        self._redraw(self._project.selection)

    def blit_selection(self, obj_id: str | None) -> None:
        """Highlight ``obj_id``, or nothing if it is None, without a full redraw.

        The highlight fits the picture: an object that has moved since the last
        full redraw is highlighted where it is drawn, and one that is not in the
        picture is not highlighted. If the view has just changed, this first draws
        the same picture in the new view. The pending full redraw still follows.
        """
        if self.canvas.is_closed:
            return
        highlight = self._picture.highlight(obj_id)
        if self._background is None:
            self._draw_picture(highlight)
        else:
            self.canvas.restore_region(self._background)
            self._show_highlight(highlight)

    def show_new_project(self) -> None:
        """Draw a project that has replaced the previous one, fitted to the view."""
        if self.canvas.is_closed:
            return
        self._fit_on_redraw = True
        # Should the redraw fail, the stale mark shows it, and nothing of the old
        # project can be highlighted: another project may use the same IDs.
        # Not reported yet: the redraw reports the outcome.
        self.toolbar.show_stale()
        self._replace_scene(_Picture({}, {}, []))
        try:
            self.full_redraw()
        except Exception:
            # Take the old project off the screen too.
            self.canvas.draw_idle()
            raise

    def toggle_pan(self) -> None:
        """Switch the Pan tool on or off, as its toolbar button does."""
        if not self.canvas.is_closed:
            self.toolbar.pan()

    def toggle_zoom_tool(self) -> None:
        """Switch the Zoom tool on or off, as its toolbar button does."""
        if not self.canvas.is_closed:
            self.toolbar.zoom()

    def set_grid_visible(self, visible: bool) -> None:
        """Show or hide the grid, and repaint the current picture at once.

        The picture, its highlight, the view, the stale mark and any pending redraw
        stay as they are.
        """
        if self.canvas.is_closed or visible == self._grid_visible:
            return
        self._grid_visible = visible
        # The line style given in _style_axes is kept while the grid is hidden.
        self.ax.grid(visible=visible)
        self._draw_picture(_create_all(drawn.instruction for drawn in self._highlight.items))

    def zoom_in(self) -> None:
        """Magnify the view about its centre."""
        self._zoom(1.0 / _ZOOM_STEP)

    def zoom_out(self) -> None:
        """Show a larger area around the centre of the view."""
        self._zoom(_ZOOM_STEP)

    def fit_to_scene(self) -> None:
        """Redraw with every visible object in view.

        Raises
        ------
        KeyError, TypeError, ValueError
            As for :meth:`full_redraw`.
        """
        if self.canvas.is_closed:
            return
        self.toolbar.push_first_view()
        self._redraw(self._project.selection, fit=True)
        self.toolbar.push_current()

    def teardown(self) -> None:
        """Cancel every pending job and stop reacting to events.

        The view does nothing after this. The widgets are left for the owner of
        ``parent`` to destroy. Calling it again has no effect.
        """
        if self.canvas.is_closed:
            return
        self._cancel_redraw()
        self.toolbar.stop_pulse()
        self.canvas.close()
        for callback in self._canvas_callbacks:
            self.canvas.mpl_disconnect(callback)

    # -- Construction ---------------------------------------------------------

    def _style_axes(self) -> None:
        # For the toolbar, which zooms both directions alike on a right-button drag.
        self.ax.set_aspect("equal", adjustable="datalim")
        self.ax.set_autoscale_on(False)
        self.ax.set_xlabel("Easting (m)")
        self.ax.set_ylabel("Northing (m)")
        self.ax.set_axisbelow(True)
        self.ax.grid(visible=True, linewidth=0.5, alpha=0.6)
        self.ax.tick_params(labelsize=_TICK_LABEL_SIZE)
        self.ax.ticklabel_format(style="plain", useOffset=False)

    # -- Drawing --------------------------------------------------------------

    def _redraw(self, selected_id: str | None, *, fit: bool = False) -> None:
        """Rebuild the scene and its saved pixels, then draw the highlight."""
        if self.canvas.is_closed:
            return
        self._cancel_redraw()
        # Marked before anything can fail and cleared only on success. Listeners
        # hear the outcome, not this step.
        self.toolbar.show_stale()
        try:
            # All that can fail because of the project comes first, while the old
            # picture is still untouched.
            picture = _Picture.of(self._project)
            highlight = picture.highlight(selected_id)

            is_first_picture = self._fit_on_redraw or (
                bool(picture.scene) and not self._picture.scene
            )
            self._replace_scene(picture)
            if fit or is_first_picture:
                self._view = fit_extent(scene_extent(drawn.instruction for drawn in picture.scene))
            if is_first_picture:
                # The old positions belong to another scene.
                self.toolbar.update()
            self._fit_on_redraw = False
            self._draw_picture(highlight)
            self.toolbar.show_fresh()
            self._readout.update()
        finally:
            self._report_stale()

    def _report_stale(self) -> None:
        """Tell ``on_stale_change`` if ``is_stale`` is not what it last heard."""
        stale = self.is_stale
        if self.canvas.is_closed or stale == self._reported_stale:
            return
        # Recorded first, in case the callback fails or changes the state again.
        self._reported_stale = stale
        if self._on_stale_change is not None:
            self._on_stale_change(stale)

    def _report_tool(self) -> None:
        if self._on_tool_change is not None and not self.canvas.is_closed:
            self._on_tool_change(self.active_tool)

    def _replace_scene(self, picture: _Picture) -> None:
        self._remove_highlight()
        for drawn in self._picture.scene:
            drawn.artist.remove()
        self._picture = picture
        self._background = None
        for drawn in picture.scene:
            self.ax.add_artist(drawn.artist)

    def _remove_highlight(self) -> None:
        for drawn in self._highlight.items:
            drawn.artist.remove()
        self._highlight = _Highlight([], None)

    def _draw_picture(self, highlight: list[_Drawn]) -> None:
        """Draw the scene in the current view and save its pixels, then the highlight."""
        self._remove_highlight()
        self._arrange()
        self._clip(self._picture.scene)
        # Also copies the whole figure to the screen.
        self.canvas.draw()
        self._background = self.canvas.copy_from_bbox(self.fig.bbox)
        self._show_highlight(highlight)

    def _show_highlight(self, highlight: list[_Drawn]) -> None:
        """Draw ``highlight`` over the saved scene, in place of the previous one.

        The buffer must hold the scene without a highlight. The screen may differ
        from it only where it shows the previous highlight.

        The artists stay on the axes and are not ``animated``, because TkAgg draws
        the whole figure again after a resize, which must include them.
        """
        previous_area = self._highlight.area
        self._remove_highlight()
        # Should anything here fail, TkAgg may still show the new artists on its next
        # draw. The next call then removes them and copies the whole figure.
        self._highlight = _Highlight(highlight, self.fig.bbox)
        for drawn in highlight:
            self.ax.add_artist(drawn.artist)
        self._clip(highlight)
        for drawn in highlight:
            self.ax.draw_artist(drawn.artist)
        area = self._area_of(highlight)
        self._show_areas(previous_area, area)
        self._highlight = _Highlight(highlight, area)

    def _area_of(self, items: Iterable[_Drawn]) -> Bbox | None:
        """Return a box around the visible pixels of ``items``, or None if there are none."""
        # The axes cut the artists off, at a whole pixel.
        axes = self.ax.bbox.padded(1.0)
        extents = [drawn.extent(self.fig.dpi) for drawn in items]
        cut = [Bbox.intersection(extent, axes) for extent in extents if extent is not None]
        visible = [box for box in cut if box is not None]
        return Bbox.union(visible) if visible else None

    def _show_areas(self, *areas: BboxBase | None) -> None:
        """Copy ``areas``, leaving out None, from the buffer to the screen."""
        boxes = [area for area in areas if area is not None]
        if not boxes:
            return
        figure = _size(self.fig.bbox)
        union = Bbox.union(boxes)
        if _size(union) - sum(map(_size, boxes)) <= _MAX_WASTED_FRACTION * figure:
            boxes = [union]
        for box in boxes:
            if _size(box) > _MAX_AREA_FRACTION * figure:
                self.canvas.blit()
            else:
                # Rounds outwards to whole pixels and stays within the figure.
                self.canvas.blit(box)

    def _clip(self, items: Iterable[_Drawn]) -> None:
        """Cut infinite lines and rays off just outside the axes."""
        extent = zoom_extent(self._limits, 1.0 + 2.0 * _CLIP_OVERLAP)
        for drawn in items:
            drawn.clip(extent)

    # -- View -----------------------------------------------------------------

    def _arrange(self) -> None:
        """Derive the axes position and limits from the window size and the view.

        Runs at the start of every draw. Back and Forward restore the axes position
        from before a resize too, which this corrects.
        """
        width, height = self.fig.get_size_inches()
        left, right = _axes_range(_MARGINS[0], _MARGINS[2], width)
        bottom, top = _axes_range(_MARGINS[1], _MARGINS[3], height)
        self.ax.set_position((left, bottom, right - left, top - bottom))
        axes_width, axes_height = (right - left) * width, (top - bottom) * height
        limits = expand_to_aspect(self._view, axes_height / axes_width)
        self._limits = limits
        self.ax.set_xlim(limits.east_min, limits.east_max, emit=False)
        self.ax.set_ylim(limits.north_min, limits.north_max, emit=False)
        for axis, length in ((self.ax.xaxis, axes_width), (self.ax.yaxis, axes_height)):
            intervals = int(length / _TICK_SPACING_INCHES)
            locator = axis.get_major_locator()
            if isinstance(locator, MaxNLocator):
                locator.set_params(nbins=min(max(intervals, 1), _MAX_TICK_INTERVALS))

    def _set_view(self, view: Extent) -> None:
        """Move to ``view`` at once, and do a full redraw when it stays there."""
        if self.canvas.is_closed:
            return
        self._view = limit_spans(view)
        self._on_view_changed()
        self._readout.update()

    def _on_view_changed(self) -> None:
        self._background = None
        self._arrange()
        self._clip((*self._picture.scene, *self._highlight.items))
        self._cancel_redraw()
        self._redraw_job = self._frame.after(_REDRAW_DELAY_MS, self._finish_redraw)

    def _finish_redraw(self) -> None:
        self._redraw_job = None
        self.full_redraw()

    def _cancel_redraw(self) -> None:
        if self._redraw_job is not None:
            self._frame.after_cancel(self._redraw_job)
            self._redraw_job = None

    def _zoom(self, scale: float) -> None:
        if self.canvas.is_closed:
            return
        self.toolbar.push_first_view()
        self._set_view(zoom_extent(self._view, scale))
        self.toolbar.push_current()
        self.canvas.draw_idle()

    def _on_limits_changed(self, _axes: object) -> None:
        """Take over limits set by the toolbar.

        A direction whose limits did not change keeps its view, because the limits may
        be wider than the view.
        """
        view, old = self._view, self._limits
        east_min, east_max = _follow(
            (view.east_min, view.east_max), (old.east_min, old.east_max), self.ax.get_xlim()
        )
        north_min, north_max = _follow(
            (view.north_min, view.north_max), (old.north_min, old.north_max), self.ax.get_ylim()
        )
        self._set_view(Extent(east_min, north_min, east_max, north_max))

    def _on_resize(self, _event: ResizeEvent) -> None:
        self._on_view_changed()
        # Where the pointer is now in the resized canvas is not known.
        self._readout.follow(None)

    # -- Pointer --------------------------------------------------------------

    def _on_pointer(self, event: MouseEvent) -> None:
        self._readout.follow((event.x, event.y) if event.inaxes is self.ax else None)

    def _on_pointer_left(self, _event: LocationEvent) -> None:
        self._readout.follow(None)

    def _on_destroy(self, event: tk.Event[tk.Misc]) -> None:
        if event.widget is self._frame:
            self.teardown()
