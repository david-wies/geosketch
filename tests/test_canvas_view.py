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

"""Tests for ``geometry.canvas.canvas_view``.

Pictures are compared as pixels of the canvas buffer. The delay before the redraw
that follows a pan, zoom or resize is set to zero, so ``update()`` finishes it.
"""

from __future__ import annotations

import math
import time
import tkinter as tk
from collections.abc import Callable
from typing import Any
from unittest.mock import Mock

import numpy as np
import pytest
from matplotlib.backend_bases import LocationEvent, MouseButton, MouseEvent
from matplotlib.colors import to_rgb
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

from geometry.canvas import canvas_view
from geometry.canvas.canvas_view import CanvasView
from geometry.models import GeoObject, Vector
from geometry.project import Project
from geometry.services.commands import (
    CascadeDeleteCommand,
    CreateObjectCommand,
    ModifyObjectCommand,
    MovePointCommand,
)
from geometry.services.dep_graph import DependencyGraph
from geometry.services.render import HIGHLIGHT_COLOR
from geometry.utils.events import EventBus
from tests.builders import elevated_kwargs, poly, pt
from tests.builders import line as line_through
from tests.project_files import ID_OF_TYPE, sample_document

MakeView = Callable[..., CanvasView]


@pytest.fixture(name="make_view")
def fixture_make_view(tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch) -> MakeView:
    """Return a function that opens a view, 700 x 500 pixels unless told otherwise."""
    monkeypatch.setattr(canvas_view, "_REDRAW_DELAY_MS", 0)

    def make(project: Project, size: tuple[int, int] | None = (700, 500), **kwargs) -> CanvasView:
        view = CanvasView(tk_root, project, **kwargs)
        tk_root.update()
        if size is not None:
            resize(view, *size)
            tk_root.update()
            assert view.fig.bbox.size == pytest.approx(size)
        return view

    return make


@pytest.fixture(name="project")
def fixture_project() -> Project:
    """A project holding all ten object types."""
    project = Project(EventBus())
    project.load(sample_document())
    return project


def project_of(*objects: GeoObject) -> Project:
    """A project that holds ``objects``."""
    project = Project(EventBus())
    project.objects.update({obj.id: obj for obj in objects})
    return project


def context(project: Project) -> tuple[dict[str, GeoObject], DependencyGraph, EventBus]:
    """The first arguments of every command."""
    return project.objects, project.dep_graph, project.bus


def add_point(project: Project, obj_id: str, easting: float, northing: float) -> None:
    point = pt(obj_id, easting, northing)
    project.execute(CreateObjectCommand(*context(project), point))


def move_point(project: Project, obj_id: str, easting: float, northing: float) -> None:
    project.execute(
        MovePointCommand(
            *context(project),
            obj_id,
            easting=easting,
            northing=northing,
        )
    )


def resize(view: CanvasView, width: int, height: int) -> None:
    """Tell the canvas its size, as Tk does when the window changes.

    Calls the handler, because Tk drops a generated ``<Configure>`` while the window
    is withdrawn.
    """
    event: tk.Event[tk.Misc] = tk.Event()
    event.width, event.height = width, height
    view.canvas.resize(event)


def pixels(view: CanvasView) -> np.ndarray:
    return np.asarray(view.canvas.buffer_rgba()).copy()


def screen(view: CanvasView) -> np.ndarray:
    """The RGB pixels of the image that Tk shows, which is a copy of the buffer."""
    widget = view.canvas.get_tk_widget()
    assert isinstance(widget, tk.Canvas)
    image = widget.itemcget(widget.find_all()[0], "image")
    width, height = view.canvas.get_width_height(physical=True)
    ppm = widget.tk.call(image, "data", "-format", "ppm")
    return np.frombuffer(ppm[-height * width * 3 :], np.uint8).reshape(height, width, 3)


def assert_screen_is_current(view: CanvasView, message: object = None) -> None:
    assert np.array_equal(screen(view), pixels(view)[..., :3]), message


def record_blits(view: CanvasView, monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Record the calls that copy the buffer to the screen."""
    blit = Mock(wraps=view.canvas.blit)
    monkeypatch.setattr(view.canvas, "blit", blit)
    return blit


def limits(view: CanvasView) -> tuple[float, float, float, float]:
    return (*view.ax.get_xlim(), *view.ax.get_ylim())


def ends(line: Line2D) -> np.ndarray:
    """The ``(easting, northing)`` rows of ``line``, none if it is out of view."""
    return np.asarray(line.get_xydata())


def artists(view: CanvasView) -> list[Line2D | Patch]:
    """The artists of the objects and the highlight, in drawing order."""
    return [*view.ax.lines, *view.ax.patches]


def pending_jobs(root: tk.Tk) -> tuple[str, ...]:
    return root.tk.splitlist(root.tk.call("after", "info"))


def mouse(view: CanvasView, name: str, x: float, y: float, **kwargs: Any) -> None:
    # The stubs say int, but transforming a position to pixels gives floats.
    event = MouseEvent(name, view.canvas, x, y, **kwargs)  # pyright: ignore[reportArgumentType]
    view.canvas.callbacks.process(name, event)


def drag(view: CanvasView, start: tuple[float, float], end: tuple[float, float]) -> None:
    """Press the left button at ``start`` and move to ``end`` without releasing."""
    mouse(view, "button_press_event", *start, button=MouseButton.LEFT)
    mouse(view, "motion_notify_event", *end, buttons={MouseButton.LEFT})


def assert_round_circles(view: CanvasView) -> None:
    x_scale = view.ax.bbox.width / np.ptp(view.ax.get_xlim())
    y_scale = view.ax.bbox.height / np.ptp(view.ax.get_ylim())
    assert x_scale == pytest.approx(y_scale)


class TestScene:
    def test_every_type_changes_the_picture(self, make_view: MakeView, project: Project) -> None:
        # Points stay visible, so each picture is compared with one that lacks
        # only the object itself.
        view = make_view(project)
        for type_name, obj_id in ID_OF_TYPE.items():
            with_object = pixels(view)
            _set_visibility(project, obj_id, visible=False)
            view.full_redraw()
            assert not np.array_equal(pixels(view), with_object), type_name
            _set_visibility(project, obj_id, visible=True)
            view.full_redraw()
            assert np.array_equal(pixels(view), with_object), type_name

    def test_hidden_objects_have_no_artist(self, make_view: MakeView) -> None:
        document = sample_document()
        for entry in document["objects"]:
            entry["visibility"] = entry["id"] == "pt_002"
        project = Project(EventBus())
        project.load(document)
        assert len(artists(make_view(project))) == 1

    def test_a_scene_of_only_hidden_objects_is_empty(self, make_view: MakeView) -> None:
        document = sample_document()
        for entry in document["objects"]:
            entry["visibility"] = False
        project = Project(EventBus())
        project.load(document)
        view = make_view(project)
        assert not artists(view)
        view.blit_selection("ci_001")
        assert not artists(view)

    def test_redraw_replaces_the_old_artists(self, make_view: MakeView, project: Project) -> None:
        view = make_view(project)
        before = artists(view)
        view.full_redraw()
        after = artists(view)
        assert len(after) == len(before)
        assert not set(after) & set(before)

    def test_lines_and_rays_reach_the_edge(self, make_view: MakeView, project: Project) -> None:
        view = make_view(project)
        east_min, east_max, north_min, north_max = limits(view)
        # The ray points due east from pt_001 and leaves through the right edge.
        ray = next(line for line in view.ax.lines if _is_horizontal(line))
        assert ends(ray)[0, 0] == pytest.approx(123456.789)
        assert ends(ray)[1, 0] >= east_max
        lines = [line for line in view.ax.lines if len(ends(line)) == 2 and line is not ray]
        assert len(lines) == 2
        for line in lines:
            east, north = np.sort(ends(line), axis=0).T
            assert east[0] <= east_min or north[0] <= north_min
            assert east[1] >= east_max or north[1] >= north_max

    def test_axes_are_labelled_in_plain_metres(self, make_view: MakeView, project: Project) -> None:
        view = make_view(project)
        assert view.ax.get_xlabel() == "Easting (m)"
        assert view.ax.get_ylabel() == "Northing (m)"
        for axis in (view.ax.xaxis, view.ax.yaxis):
            assert axis.get_offset_text().get_text() == ""
        north = [float(label.get_text()) for label in view.ax.get_yticklabels()]
        assert all(4567000 < value < 4569000 for value in north)
        assert any(line.get_visible() for line in view.ax.get_xgridlines())

    def test_a_failed_redraw_keeps_picture_and_stale_mark(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        before, artists_before = pixels(view), artists(view)
        # Not possible through a command: a dangling reference.
        del project.objects["pt_002"]
        view.mark_stale()
        with pytest.raises(KeyError):
            view.full_redraw()
        assert view.is_stale
        assert artists(view) == artists_before
        assert np.array_equal(pixels(view), before)

    def test_a_failed_project_switch_drops_the_old_scene(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        assert artists(view)
        view.blit_selection("ci_001")
        before = screen(view)
        del project.objects["pt_002"]
        with pytest.raises(KeyError):
            view.show_new_project()
        assert view.is_stale
        assert not artists(view)
        view.canvas.get_tk_widget().update()
        assert not np.array_equal(screen(view), before)
        assert_screen_is_current(view)

    def test_a_redraw_that_fails_while_drawing_leaves_the_stale_mark(
        self, make_view: MakeView, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        view = make_view(project)
        with monkeypatch.context() as patch:
            patch.setattr(view.canvas, "draw", Mock(side_effect=OverflowError))
            with pytest.raises(OverflowError):
                view.full_redraw()
        assert view.is_stale
        view.redraw_if_stale()
        assert not view.is_stale


class TestSelection:
    def test_blit_does_not_redraw(
        self, make_view: MakeView, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        view = make_view(project)
        draw = Mock(wraps=view.canvas.draw)
        monkeypatch.setattr(view.canvas, "draw", draw)
        build = Mock(wraps=canvas_view.build_2d_instructions)
        monkeypatch.setattr(canvas_view, "build_2d_instructions", build)
        for obj_id in (*ID_OF_TYPE.values(), None):
            view.blit_selection(obj_id)
        view.canvas.get_tk_widget().update()
        draw.assert_not_called()
        build.assert_not_called()
        view.full_redraw()
        draw.assert_called_once()

    @pytest.mark.parametrize("obj_id", ID_OF_TYPE.values())
    def test_blit_matches_a_full_redraw_and_can_be_undone(
        self, make_view: MakeView, project: Project, obj_id: str
    ) -> None:
        view = make_view(project)
        scene = pixels(view)
        view.blit_selection(obj_id)
        blitted = pixels(view)
        assert not np.array_equal(blitted, scene)
        view.blit_selection(None)
        assert np.array_equal(pixels(view), scene)

        project.select(obj_id)
        view.full_redraw()
        assert np.array_equal(pixels(view), blitted)
        view.blit_selection(None)
        assert np.array_equal(pixels(view), scene)

    def test_changing_the_selection_leaves_no_trace(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        view.blit_selection("ci_001")
        expected = pixels(view)
        view.blit_selection("ln_001")
        view.blit_selection("ci_001")
        assert np.array_equal(pixels(view), expected)

    def test_the_highlight_reaches_the_screen(self, make_view: MakeView, project: Project) -> None:
        view = make_view(project)
        view.blit_selection("ry_001")
        x, y = view.ax.transData.transform((123470.0, 4567890.123))
        color = screen(view)[int(view.fig.bbox.height - y), int(x)]
        assert color.tolist() == [round(255 * c) for c in to_rgb(HIGHLIGHT_COLOR)]

    def test_the_highlight_survives_a_draw_by_tkagg(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        view.blit_selection("ci_001")
        highlighted = pixels(view)
        view.canvas.draw()
        assert np.array_equal(pixels(view), highlighted)
        assert not any(artist.get_animated() for artist in artists(view))

    def test_an_unknown_object_is_not_highlighted(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        scene = pixels(view)
        view.blit_selection("pt_999")
        assert np.array_equal(pixels(view), scene)

    def test_a_stale_picture_highlights_the_drawn_position(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        view.blit_selection("ci_001")
        expected = pixels(view)
        view.blit_selection(None)
        move_point(project, "pt_001", 123400.0, 4567800.0)
        view.mark_stale()
        view.blit_selection("ci_001")
        assert np.array_equal(pixels(view), expected)
        assert view.is_stale

    def test_a_deleted_object_can_still_be_highlighted_while_stale(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        view.blit_selection("tg_001")
        expected = pixels(view)
        project.execute(CascadeDeleteCommand(*context(project), "tg_001"))
        view.blit_selection("tg_001")
        assert np.array_equal(pixels(view), expected)

    def test_a_selection_just_after_a_pan_is_drawn_in_the_new_view(
        self, make_view: MakeView, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        view = make_view(project)
        monkeypatch.setattr(canvas_view, "_REDRAW_DELAY_MS", 60_000)
        view.toolbar.pan()
        drag(view, (300, 250), (380, 210))
        view.blit_selection("ci_001")
        blitted = pixels(view)
        project.select("ci_001")
        view.full_redraw()
        assert np.array_equal(pixels(view), blitted)

    def test_a_selection_just_after_a_zoom_keeps_the_picture_and_the_pending_redraw(
        self, make_view: MakeView, project: Project, tk_root: tk.Tk
    ) -> None:
        view = make_view(project)
        move_point(project, "pt_002", 123520.0, 4567950.0)
        view.mark_stale()
        view.zoom_in()
        scene = artists(view)
        view.blit_selection("ci_001")
        assert view.is_stale
        assert artists(view)[: len(view.ax.lines)] == scene[: len(view.ax.lines)]
        assert_screen_is_current(view)
        for _ in range(3):
            tk_root.update()
        assert not view.is_stale

    def test_deselecting_just_after_a_zoom_leaves_no_highlight(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        view.blit_selection("ci_001")
        view.zoom_in()
        view.blit_selection(None)
        deselected = pixels(view)
        view.full_redraw()
        assert np.array_equal(pixels(view), deselected)

    def test_a_selection_after_saving_at_another_dpi(
        self, make_view: MakeView, project: Project, tmp_path
    ) -> None:
        view = make_view(project)
        view.blit_selection("ci_001")
        expected = pixels(view)
        view.fig.savefig(tmp_path / "scene.png", dpi=2 * view.fig.dpi)
        view.blit_selection("ci_001")
        assert np.array_equal(pixels(view), expected)
        assert_screen_is_current(view)


def _sharp_scene() -> Project:
    """Polygons with sharp corners and arrows in many directions."""
    objects: list[GeoObject] = [pt("pt_hub", 500.0, 500.0)]
    for index, degrees in enumerate((6, 20, 28, 29, 30, 45, 60)):
        # The sharp corner points east, north, west or south.
        half, turn = math.radians(degrees / 2), index * math.pi / 2
        tip = (150.0 * (index + 1), 300.0 + 100.0 * (index % 4))
        corners = [
            pt(
                f"pt_{degrees}_{side}",
                tip[0] - 120.0 * abs(side) * math.cos(turn + side * half),
                tip[1] - 120.0 * abs(side) * math.sin(turn + side * half),
            )
            for side in (0, -1, 1)
        ]
        objects += [*corners, poly(f"pg_{degrees}", [corner.id for corner in corners])]
    for index in range(8):
        direction = elevated_kwargs(0.1 + index * math.pi / 4)
        objects.append(
            Vector(
                id=f"vc_{index}",
                name="",
                origin_id="pt_hub",
                endpoint_id=None,
                length=150.0,
                **direction,
            )
        )
    return project_of(*objects)


class TestBlittedArea:
    """Only the area around the old and the new highlight is copied to the screen."""

    @pytest.mark.parametrize(("dpi", "zoom_steps"), [(100, 0), (300, 0), (100, 6)])
    @pytest.mark.parametrize("scene", ["all types", "sharp"])
    def test_the_screen_always_matches_the_buffer(
        self,
        make_view: MakeView,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
        scene: str,
        dpi: int,
        zoom_steps: int,
    ) -> None:
        # Copying the whole figure would hide an area that is too small.
        monkeypatch.setattr(canvas_view, "_MAX_AREA_FRACTION", math.inf)
        if scene == "sharp":
            project = _sharp_scene()
        view = make_view(project)
        view.fig.dpi = dpi
        resize(view, 700, 500)
        for _ in range(zoom_steps):
            view.zoom_in()
        view.canvas.get_tk_widget().update()
        view.full_redraw()
        blit = record_blits(view, monkeypatch)
        ids = [obj_id for obj_id in project.objects if scene != "sharp" or obj_id[:2] != "pt"]
        alone = [step for obj_id in ids for step in (obj_id, None)]
        for obj_id in (*alone, *ids, None):
            view.blit_selection(obj_id)
            assert_screen_is_current(view, obj_id)
        assert blit.call_count > len(ids) / 2
        assert all(call.args for call in blit.call_args_list)

    def test_it_is_small_for_small_highlights(
        self, make_view: MakeView, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        view = make_view(project)
        blit = record_blits(view, monkeypatch)
        view.blit_selection("pt_003")
        view.blit_selection("pt_004")
        first, both = (call.args[0] for call in blit.call_args_list)
        place = view.ax.transData.transform([(123450.0, 4567920.0), (123460.0, 4567930.0)])
        assert max(first.size) < 50
        assert first.contains(*place[0]) and not first.contains(*place[1])
        assert both.contains(*place[0]) and both.contains(*place[1])
        assert max(both.size) < 50 + np.ptp(place, axis=0).max()

    def test_distant_highlights_are_copied_separately(
        self, make_view: MakeView, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        view = make_view(project_of(pt("pt_a", 0.0, 0.0), pt("pt_b", 580.0, 420.0)))
        view.blit_selection("pt_a")
        blit = record_blits(view, monkeypatch)
        view.blit_selection("pt_b")
        assert blit.call_count == 2
        assert all(max(call.args[0].size) < 50 for call in blit.call_args_list)
        assert_screen_is_current(view)

    @pytest.mark.parametrize("step", ["ax.draw_artist", "canvas.blit"])
    def test_a_highlight_shown_after_a_failed_selection_is_erased(
        self, make_view: MakeView, project: Project, monkeypatch: pytest.MonkeyPatch, step: str
    ) -> None:
        view = make_view(project)
        view.blit_selection("pt_003")
        owner, method = step.split(".")
        with monkeypatch.context() as patch:
            patch.setattr(getattr(view, owner), method, Mock(side_effect=ValueError))
            with pytest.raises(ValueError):
                view.blit_selection("pt_001")
        if step == "ax.draw_artist":
            view.canvas.draw_idle()
            view.canvas.get_tk_widget().update()
        view.blit_selection(None)
        assert_screen_is_current(view)

    def test_the_highlight_of_a_full_redraw_is_erased(
        self, make_view: MakeView, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        view = make_view(project)
        project.select("pt_003")
        view.full_redraw()
        assert_screen_is_current(view)
        blit = record_blits(view, monkeypatch)
        view.blit_selection(None)
        blit.assert_called_once()
        assert max(blit.call_args.args[0].size) < 50
        assert_screen_is_current(view)

    def test_nothing_is_copied_if_nothing_changes(
        self, make_view: MakeView, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        view = make_view(project)
        view.ax.set_ylim(4568900.0, 4569000.0)
        view.full_redraw()
        blit = record_blits(view, monkeypatch)
        # No highlight, and a point, a ray and a circle that are out of view.
        for obj_id in (None, "pt_001", "ry_001", "ci_001", None):
            view.blit_selection(obj_id)
        blit.assert_not_called()

    def test_a_large_area_is_copied_as_a_whole_figure(
        self, make_view: MakeView, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The line runs from corner to corner of the axes, which are well over half of
        # the figure even in this small window.
        monkeypatch.setattr(canvas_view, "_MAX_AREA_FRACTION", 0.5)
        view = make_view(
            project_of(
                pt("pt_a", 0.0, 0.0),
                pt("pt_b", 580.0, 420.0),
                line_through("ln_001", "pt_a", "pt_b"),
            )
        )
        blit = record_blits(view, monkeypatch)
        for obj_id in ("ln_001", None):
            view.blit_selection(obj_id)
            blit.assert_called_once_with()
            blit.reset_mock()
            assert_screen_is_current(view)


class TestStale:
    def test_marking_shows_it_without_drawing(self, make_view: MakeView, project: Project) -> None:
        view = make_view(project)
        button = view.toolbar.refresh_button
        text, background = button.cget("text"), str(button.cget("background"))
        before = pixels(view)
        move_point(project, "pt_002", 123520.0, 4567950.0)
        assert not view.is_stale
        view.mark_stale()
        view.mark_stale()
        view.canvas.get_tk_widget().update()
        assert view.is_stale
        assert np.array_equal(pixels(view), before)
        assert button.cget("text") != text
        assert str(button.cget("background")) != background

    def test_refresh_draws_the_change(
        self, make_view: MakeView, project: Project, tk_root: tk.Tk
    ) -> None:
        view = make_view(project)
        button = view.toolbar.refresh_button
        look = button.cget("text"), str(button.cget("background"))
        before = pixels(view)
        move_point(project, "pt_002", 123520.0, 4567950.0)
        view.mark_stale()
        button.invoke()
        assert not view.is_stale
        assert not np.array_equal(pixels(view), before)
        assert (button.cget("text"), str(button.cget("background"))) == look
        assert not pending_jobs(tk_root)

    @pytest.mark.parametrize("sequence", ["<Return>", "<KP_Enter>"])
    def test_the_toolbar_works_from_the_keyboard(
        self, make_view: MakeView, project: Project, tk_root: tk.Tk, sequence: str
    ) -> None:
        view = make_view(project)
        tk_root.deiconify()
        tk_root.update()
        buttons = {
            child.cget("text"): child
            for child in view.toolbar.pack_slaves()
            if isinstance(child, tk.Button | tk.Checkbutton)
        }

        def press(name: str) -> None:
            buttons[name].focus_force()
            tk_root.update()
            buttons[name].event_generate(sequence)
            tk_root.update()

        assert all(int(button.cget("highlightthickness")) == 2 for button in buttons.values())
        fitted = limits(view)
        view.zoom_in()
        press("Home")
        assert limits(view) == pytest.approx(fitted)
        press("Pan")
        assert view.toolbar.mode == "pan/zoom"
        view.mark_stale()
        press("↻ Refresh")
        assert not view.is_stale

    def test_the_button_pulses(
        self,
        make_view: MakeView,
        project: Project,
        tk_root: tk.Tk,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(canvas_view, "_PULSE_INTERVAL_MS", 1)
        view = make_view(project)
        button = view.toolbar.refresh_button
        normal = str(button.cget("background"))
        view.mark_stale()
        lit = str(button.cget("background"))
        # A limit, so that a pulse that stops fails the test instead of hanging it.
        deadline = time.monotonic() + 10
        for color in (normal, lit):
            while str(button.cget("background")) != color:
                assert time.monotonic() < deadline
                tk_root.tk.dooneevent()
        view.full_redraw()
        assert not pending_jobs(tk_root)

    def test_redraw_if_stale(
        self, make_view: MakeView, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        view = make_view(project)
        draw = Mock(wraps=view.canvas.draw)
        monkeypatch.setattr(view.canvas, "draw", draw)
        view.redraw_if_stale()
        draw.assert_not_called()
        view.mark_stale()
        view.redraw_if_stale()
        draw.assert_called_once()
        assert not view.is_stale


class TestFit:
    def test_the_first_fit_uses_the_real_size(self, make_view: MakeView, project: Project) -> None:
        view = make_view(project, size=None)
        resize(view, 1, 1)
        view.canvas.get_tk_widget().update()
        resize(view, 700, 500)
        view.canvas.get_tk_widget().update()
        expected = limits(view)
        view.fit_to_scene()
        assert limits(view) == pytest.approx(expected)
        assert_round_circles(view)

    def test_a_real_window_is_filled(
        self, make_view: MakeView, project: Project, tk_root: tk.Tk
    ) -> None:
        view = make_view(project, size=None)
        tk_root.geometry("520x610")
        tk_root.deiconify()
        for _ in range(3):
            tk_root.update()
        widget = view.canvas.get_tk_widget()
        mouse(view, "motion_notify_event", 300, 250)
        tk_root.update()
        siblings = widget.master.winfo_children()
        readout = next(child for child in siblings if isinstance(child, tk.Label))
        for shown in (widget, view.toolbar.refresh_button, readout):
            assert shown.winfo_ismapped()
            assert shown.winfo_width() > 1
        assert view.fig.bbox.size == pytest.approx((widget.winfo_width(), widget.winfo_height()))
        fitted = limits(view)
        view.fit_to_scene()
        assert limits(view) == pytest.approx(fitted)
        assert not pending_jobs(tk_root)

    def test_a_project_loaded_into_a_tiny_window_is_fitted_later(self, make_view: MakeView) -> None:
        project = Project(EventBus())
        view = make_view(project, size=(1, 1))
        project.load(sample_document())
        view.show_new_project()
        resize(view, 700, 500)
        view.canvas.get_tk_widget().update()
        expected = limits(view)
        view.fit_to_scene()
        assert limits(view) == pytest.approx(expected)

    def test_everything_is_in_view(self, make_view: MakeView, project: Project) -> None:
        east_min, east_max, north_min, north_max = limits(make_view(project))
        # The circles around pt_001 and pt_002 reach furthest.
        assert east_min < 123456.789 - 50 and east_max > 123525
        assert north_min < 4567890.123 - 50 and north_max > 4567975

    def test_an_empty_project_has_a_usable_view(self, make_view: MakeView) -> None:
        view = make_view(Project(EventBus()))
        assert not artists(view)
        assert np.ptp(view.ax.get_xlim()) >= 1000

    def test_a_single_point_is_centred(self, make_view: MakeView) -> None:
        project = Project(EventBus())
        add_point(project, "pt_001", 448251.0, 4649776.0)
        view = make_view(project)
        assert np.mean(view.ax.get_xlim()) == pytest.approx(448251.0)
        assert np.mean(view.ax.get_ylim()) == pytest.approx(4649776.0)

    def test_the_first_object_is_fitted_and_later_ones_are_not(self, make_view: MakeView) -> None:
        project = Project(EventBus())
        view = make_view(project)
        add_point(project, "pt_001", 448251.0, 4649776.0)
        view.full_redraw()
        first = limits(view)
        assert first[0] < 448251.0 < first[1]
        add_point(project, "pt_002", 500000.0, 4600000.0)
        view.full_redraw()
        assert limits(view) == first

    def test_an_empty_scene_keeps_the_view_it_was_moved_to(self, make_view: MakeView) -> None:
        view = make_view(Project(EventBus()))
        view.zoom_in()
        zoomed = limits(view)
        view.full_redraw()
        assert limits(view) == zoomed

    def test_a_new_project_is_fitted_and_clears_the_history(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        fitted = limits(view)
        view.zoom_in()
        view.zoom_in()
        project.load(sample_document())
        view.show_new_project()
        assert limits(view) == pytest.approx(fitted)
        for go in (view.toolbar.back, view.toolbar.home):
            go()
            assert limits(view) == pytest.approx(fitted)
        assert not view.is_stale

    def test_an_empty_new_project_is_fitted_too(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        project.new()
        view.show_new_project()
        assert limits(view) == pytest.approx(limits(make_view(Project(EventBus()))))


class TestNavigation:
    def test_zoom_is_about_the_centre_and_in_the_history(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        start = limits(view)
        view.zoom_in()
        zoomed = limits(view)
        assert np.ptp(zoomed[:2]) < np.ptp(start[:2])
        assert np.mean(zoomed[:2]) == pytest.approx(np.mean(start[:2]))
        assert np.mean(zoomed[2:]) == pytest.approx(np.mean(start[2:]))
        view.toolbar.back()
        assert limits(view) == pytest.approx(start)
        view.toolbar.forward()
        assert limits(view) == pytest.approx(zoomed)
        view.zoom_out()
        assert limits(view) == pytest.approx(start)
        view.zoom_out()
        view.toolbar.home()
        assert limits(view) == pytest.approx(start)

    def test_fit_can_be_undone(self, make_view: MakeView, project: Project) -> None:
        view = make_view(project)
        fitted = limits(view)
        view.zoom_in()
        zoomed = limits(view)
        view.fit_to_scene()
        assert limits(view) == pytest.approx(fitted)
        view.toolbar.back()
        assert limits(view) == pytest.approx(zoomed)

    @pytest.mark.parametrize("direction", ["zoom_in", "zoom_out"])
    def test_zoom_has_a_limit_and_every_picture_can_be_drawn(
        self, make_view: MakeView, project: Project, direction: str
    ) -> None:
        view = make_view(project)
        for _ in range(120):
            getattr(view, direction)()
        view.full_redraw()
        view.blit_selection("ci_001")
        end = limits(view)
        getattr(view, direction)()
        assert limits(view) == pytest.approx(end)
        assert_round_circles(view)

    def test_a_pan_moves_the_view_and_redraws_once(
        self, make_view: MakeView, project: Project, tk_root: tk.Tk, monkeypatch
    ) -> None:
        view = make_view(project)
        start = limits(view)
        build = Mock(wraps=canvas_view.build_2d_instructions)
        monkeypatch.setattr(canvas_view, "build_2d_instructions", build)
        view.toolbar.pan()
        drag(view, (300, 250), (350, 250))
        mouse(view, "motion_notify_event", 400, 270, buttons={MouseButton.LEFT})
        mouse(view, "button_release_event", 400, 270, button=MouseButton.LEFT)
        build.assert_not_called()
        moved = limits(view)
        assert np.ptp(moved[:2]) == pytest.approx(np.ptp(start[:2]))
        assert moved[0] < start[0] and moved[2] < start[2]

        for _ in range(3):
            tk_root.update()
        build.assert_called_once()
        assert limits(view) == pytest.approx(moved)
        assert not pending_jobs(tk_root)

    def test_lines_are_clipped_again_during_a_drag(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        view.blit_selection("ry_001")
        rays = [line for line in view.ax.lines if _is_horizontal(line)]
        # The ray and its highlight.
        assert len(rays) == 2
        view.toolbar.pan()
        drag(view, (600, 250), (100, 250))
        for ray in rays:
            assert ray in view.ax.lines
            assert ends(ray)[1, 0] >= view.ax.get_xlim()[1]

    def test_the_redraw_waits_until_the_view_is_still(
        self, make_view: MakeView, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        view = make_view(project)
        monkeypatch.undo()
        frame = view.toolbar.master
        after = Mock(wraps=frame.after)
        monkeypatch.setattr(frame, "after", after)
        build = Mock(wraps=canvas_view.build_2d_instructions)
        monkeypatch.setattr(canvas_view, "build_2d_instructions", build)
        view.zoom_in()
        view.canvas.get_tk_widget().update_idletasks()
        assert [call.args[0] for call in after.call_args_list] == [150]
        build.assert_not_called()

    def test_a_zoom_shows_the_old_scene_at_once(
        self, make_view: MakeView, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        view = make_view(project)
        monkeypatch.setattr(canvas_view, "_REDRAW_DELAY_MS", 60_000)
        before = screen(view)
        view.zoom_in()
        view.canvas.get_tk_widget().update()
        assert not np.array_equal(screen(view), before)
        assert_screen_is_current(view)

    def test_a_ray_outside_the_view_comes_back(self, make_view: MakeView, project: Project) -> None:
        view = make_view(project)
        ray = next(line for line in view.ax.lines if _is_horizontal(line))
        start = limits(view)
        view.ax.set_ylim(start[2] + 1000, start[3] + 1000)
        assert len(ends(ray)) == 0
        view.ax.set_ylim(start[2], start[3])
        assert len(ends(ray)) == 2

    def test_a_zoom_rectangle_stays_in_view(self, make_view: MakeView, project: Project) -> None:
        view = make_view(project)
        corners = view.ax.transData.inverted().transform([(300, 200), (320, 400)])
        view.toolbar.zoom()
        drag(view, (300, 200), (320, 400))
        mouse(view, "button_release_event", 320, 400, button=MouseButton.LEFT)
        view.canvas.get_tk_widget().update()
        east_min, east_max, north_min, north_max = limits(view)
        assert (north_min, north_max) == pytest.approx((corners[0, 1], corners[1, 1]))
        assert east_min < corners[0, 0] and east_max > corners[1, 0]
        assert_round_circles(view)

    @pytest.mark.parametrize("with_key", [False, True])
    @pytest.mark.parametrize(("size", "across"), [((1200, 400), 0), ((400, 1200), 1)])
    def test_a_zoom_rectangle_across_the_axes_stays_in_view(
        self,
        make_view: MakeView,
        project: Project,
        size: tuple[int, int],
        across: int,
        with_key: bool,
    ) -> None:
        # The window is wider or higher than the picture, so more is visible than was asked for.
        view = make_view(project, size=size)
        selected = np.reshape(limits(view), (2, 2))[across]
        low, high = np.round(view.ax.bbox.get_points())
        start, end = low + (high - low) / 4, high - (high - low) / 4
        start[across], end[across] = low[across], high[across] + 30
        view.toolbar.zoom()
        drag(view, tuple(start), tuple(end))
        key = "xy"[across] if with_key else None
        mouse(view, "button_release_event", *end, button=MouseButton.LEFT, key=key)
        for shape in (size, size[::-1]):
            resize(view, *shape)
            visible = np.reshape(limits(view), (2, 2))[across]
            assert visible[0] <= selected[0] + 1e-6
            assert visible[1] >= selected[1] - 1e-6

    @pytest.mark.parametrize(("size", "key"), [((400, 1200), "x"), ((1200, 400), "y")])
    def test_a_zoom_with_a_key_keeps_the_view_of_the_other_direction(
        self, make_view: MakeView, project: Project, size: tuple[int, int], key: str
    ) -> None:
        view = make_view(project, size=size)
        low, high = view.ax.bbox.get_points()
        view.toolbar.zoom()
        drag(view, tuple(low + 5), tuple(high - 5))
        mouse(view, "button_release_event", *(high - 5), button=MouseButton.LEFT, key=key)
        resize(view, *size[::-1])
        kept = 1 if key == "x" else 0
        zoomed = np.reshape(limits(view), (2, 2))[kept]
        view.fit_to_scene()
        assert zoomed == pytest.approx(np.reshape(limits(view), (2, 2))[kept], rel=1e-9)

    def test_a_right_zoom_rectangle_shaped_like_the_axes_zooms_out_both_directions(
        self, make_view: MakeView, project: Project
    ) -> None:
        # The axes are 485 x 325 pixels.
        view = make_view(project, size=(600, 400))
        before = np.ptp(np.reshape(limits(view), (2, 2)), axis=1)
        left, bottom = np.round(view.ax.bbox.min)
        start, end = (left + 97, bottom + 65), (left + 388, bottom + 260)
        view.toolbar.zoom()
        mouse(view, "button_press_event", *start, button=MouseButton.RIGHT)
        mouse(view, "motion_notify_event", *end, buttons={MouseButton.RIGHT})
        mouse(view, "button_release_event", *end, button=MouseButton.RIGHT)
        for shape in ((600, 400), (1200, 400), (600, 1200)):
            resize(view, *shape)
            after = np.ptp(np.reshape(limits(view), (2, 2)), axis=1)
            assert np.all(after > before * 1.6)

    def test_resizing_back_and_forth_does_not_drift(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        view.zoom_in()
        start = limits(view)
        for size in [(300, 900), (1200, 200), (1, 1), (400, 400)] * 3:
            resize(view, *size)
            view.canvas.get_tk_widget().update()
            assert_round_circles(view)
        resize(view, 700, 500)
        view.canvas.get_tk_widget().update()
        assert limits(view) == pytest.approx(start, rel=1e-15)

    def test_panning_between_resizes_does_not_zoom_out(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        start = np.ptp(limits(view)[:2])
        view.toolbar.pan()
        for size in [(400, 700), (700, 500)] * 4:
            resize(view, *size)
            drag(view, (200, 250), (205, 248))
            mouse(view, "button_release_event", 205, 248, button=MouseButton.LEFT)
            view.canvas.get_tk_widget().update()
        assert np.ptp(limits(view)[:2]) == pytest.approx(start)

    def test_a_right_drag_makes_all_that_is_visible_the_view(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project, size=(1200, 600))
        view.toolbar.pan()
        mouse(view, "button_press_event", 600, 300, button=MouseButton.RIGHT)
        mouse(view, "motion_notify_event", 540, 240, buttons={MouseButton.RIGHT})
        mouse(view, "button_release_event", 540, 240, button=MouseButton.RIGHT)
        visible = np.ptp(limits(view)[2:])
        resize(view, 1200, 400)
        assert np.ptp(limits(view)[2:]) == pytest.approx(visible)

    @pytest.mark.parametrize("sizes", [[(300, 700)], [(1200, 300), (300, 700)]])
    def test_home_returns_to_the_view_and_not_to_its_old_shape(
        self, make_view: MakeView, project: Project, sizes: list[tuple[int, int]]
    ) -> None:
        view = make_view(project)
        view.zoom_in()
        view.toolbar.home()
        for size in sizes:
            resize(view, *size)
        returned = limits(view)
        view.fit_to_scene()
        assert returned == pytest.approx(limits(view), rel=1e-12)

    def test_a_resize_redraws_and_keeps_the_selection(
        self, make_view: MakeView, project: Project, tk_root: tk.Tk
    ) -> None:
        view = make_view(project)
        project.select("ci_001")
        view.blit_selection("ci_001")
        view.mark_stale()
        resize(view, 640, 480)
        for _ in range(3):
            tk_root.update()
        assert not view.is_stale
        assert not pending_jobs(tk_root)
        highlighted = pixels(view)
        assert highlighted.shape[:2] == (480, 640)
        view.full_redraw()
        assert np.array_equal(pixels(view), highlighted)

    def test_going_back_after_a_resize_keeps_axes_position_and_view(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        start = limits(view)
        view.zoom_in()
        resize(view, 400, 700)
        view.canvas.get_tk_widget().update()
        position = view.ax.get_position().bounds
        view.toolbar.back()
        # The draw that the toolbar asks for, before the full redraw.
        view.canvas.draw()
        assert view.ax.get_position().bounds == position
        assert_round_circles(view)
        resize(view, 700, 500)
        assert limits(view) == pytest.approx(start, rel=1e-12)

    def test_the_toolbar_has_no_subplot_tool(self, make_view: MakeView, project: Project) -> None:
        names = [item[0] for item in make_view(project).toolbar.toolitems if item[0]]
        assert names == ["Home", "Back", "Forward", "Pan", "Zoom", "Save"]


class TestCursor:
    def test_position_is_shown_and_forwarded(self, make_view: MakeView, project: Project) -> None:
        moves = Mock()
        view = make_view(project, on_cursor_move=moves)
        draw = Mock(wraps=view.canvas.draw)
        view.canvas.draw = draw
        mouse(view, "motion_notify_event", 300, 250)
        east, north = view.ax.transData.inverted().transform((300, 250))
        assert 123400 < east < 123550 and 4567800 < north < 4568000
        assert _labels(view)[-1] == f"E {east:.2f}, N {north:.2f}"
        assert moves.call_args.args[0] == pytest.approx((east, north))

        mouse(view, "motion_notify_event", 1, 1)
        mouse(view, "motion_notify_event", 2, 1)
        assert _labels(view)[-1] == ""
        assert [call.args[0] for call in moves.call_args_list].count(None) == 1
        view.canvas.get_tk_widget().update()
        draw.assert_not_called()

    def test_the_position_follows_a_view_that_moves_under_the_pointer(
        self, make_view: MakeView, project: Project
    ) -> None:
        moves = Mock()
        view = make_view(project, on_cursor_move=moves)

        def position() -> tuple[float, float]:
            return moves.call_args.args[0]

        mouse(view, "motion_notify_event", 300, 250)
        for move in (view.zoom_in, view.fit_to_scene, view.toolbar.back):
            before = position()
            move()
            assert position() != pytest.approx(before, rel=1e-12)
            assert view.ax.transData.transform(position()) == pytest.approx((300, 250))

        # A pan keeps the same place under the pointer.
        grabbed = position()
        view.toolbar.pan()
        drag(view, (300, 250), (350, 300))
        assert position() == pytest.approx(grabbed, rel=1e-12)
        resize(view, 400, 400)
        moves.assert_called_with(None)
        assert _labels(view)[-1] == ""

    def test_a_callback_that_fails_does_not_stop_the_view(
        self, make_view: MakeView, project: Project
    ) -> None:
        moves = Mock()
        view = make_view(project, on_cursor_move=moves)
        mouse(view, "motion_notify_event", 300, 250)
        moves.side_effect = RuntimeError
        view.mark_stale()
        with pytest.raises(RuntimeError):
            view.full_redraw()
        assert not view.is_stale
        with pytest.raises(RuntimeError):
            view.zoom_in()
        zoomed = limits(view)
        moves.side_effect = None
        view.canvas.get_tk_widget().update()
        assert limits(view) == zoomed
        assert_screen_is_current(view)

    def test_toolbar_messages_are_not_shown(self, make_view: MakeView, project: Project) -> None:
        view = make_view(project)
        mouse(view, "motion_notify_event", 300, 250)
        assert view.toolbar.message.get() == ""

    def test_leaving_the_window_clears_the_position(
        self, make_view: MakeView, project: Project
    ) -> None:
        moves = Mock()
        view = make_view(project, on_cursor_move=moves)
        mouse(view, "motion_notify_event", 300, 250)
        leave = LocationEvent("figure_leave_event", view.canvas, 300, 250)
        view.canvas.callbacks.process("figure_leave_event", leave)
        assert _labels(view)[-1] == ""
        moves.assert_called_with(None)

    def test_the_callback_is_optional(self, make_view: MakeView, project: Project) -> None:
        view = make_view(project)
        mouse(view, "motion_notify_event", 300, 250)
        mouse(view, "motion_notify_event", 1, 1)


class TestStaleCallback:
    def test_marking_reports_true_once(self, make_view: MakeView, project: Project) -> None:
        changes = Mock()
        view = make_view(project, on_stale_change=changes)
        changes.assert_not_called()
        view.mark_stale()
        view.mark_stale()
        changes.assert_called_once_with(True)

    def test_the_callback_sees_the_reported_state(
        self, make_view: MakeView, project: Project
    ) -> None:
        seen: list[tuple[bool, bool]] = []
        view = make_view(project, on_stale_change=lambda stale: seen.append((stale, view.is_stale)))
        view.mark_stale()
        view.full_redraw()
        assert seen == [(True, True), (False, False)]

    @pytest.mark.parametrize(
        "action", ["full_redraw", "redraw_if_stale", "fit_to_scene", "show_new_project"]
    )
    def test_redrawing_a_fresh_view_reports_nothing(
        self, make_view: MakeView, project: Project, action: str
    ) -> None:
        changes = Mock()
        view = make_view(project, on_stale_change=changes)
        getattr(view, action)()
        changes.assert_not_called()

    @pytest.mark.parametrize(
        "action", ["full_redraw", "redraw_if_stale", "fit_to_scene", "show_new_project"]
    )
    def test_redrawing_a_stale_view_reports_false_once(
        self, make_view: MakeView, project: Project, action: str
    ) -> None:
        changes = Mock()
        view = make_view(project, on_stale_change=changes)
        view.mark_stale()
        changes.reset_mock()
        getattr(view, action)()
        changes.assert_called_once_with(False)

    @pytest.mark.parametrize("action", ["full_redraw", "fit_to_scene", "show_new_project"])
    def test_an_object_that_cannot_be_drawn_reports_true(
        self, make_view: MakeView, project: Project, action: str
    ) -> None:
        changes = Mock()
        view = make_view(project, on_stale_change=changes)
        del project.objects["pt_002"]
        for _ in range(2):
            with pytest.raises(KeyError):
                getattr(view, action)()
        assert view.is_stale
        changes.assert_called_once_with(True)

    def test_a_failed_drawing_reports_true(
        self, make_view: MakeView, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        changes = Mock()
        view = make_view(project, on_stale_change=changes)
        with monkeypatch.context() as patch:
            patch.setattr(view.canvas, "draw", Mock(side_effect=OverflowError))
            with pytest.raises(OverflowError):
                view.full_redraw()
        changes.assert_called_once_with(True)
        view.redraw_if_stale()
        assert changes.call_args_list == [((True,),), ((False,),)]

    def test_a_delayed_redraw_that_fails_reports_true(
        self, make_view: MakeView, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        changes = Mock()
        view = make_view(project, on_stale_change=changes)
        monkeypatch.setattr(view.canvas, "draw", Mock(side_effect=OverflowError))
        with pytest.raises(OverflowError):
            view._finish_redraw()  # pylint: disable=protected-access
        changes.assert_called_once_with(True)

    def test_a_callback_that_fails_is_not_repeated(
        self, make_view: MakeView, project: Project
    ) -> None:
        changes = Mock(side_effect=RuntimeError)
        view = make_view(project, on_stale_change=changes)
        with pytest.raises(RuntimeError):
            view.mark_stale()
        view.mark_stale()
        changes.assert_called_once_with(True)

    def test_nothing_is_reported_after_teardown(
        self, make_view: MakeView, project: Project
    ) -> None:
        changes = Mock()
        view = make_view(project, on_stale_change=changes)
        view.mark_stale()
        changes.reset_mock()
        view.teardown()
        view.mark_stale()
        view.full_redraw()
        view.show_new_project()
        changes.assert_not_called()


class TestTools:
    def test_the_methods_toggle_the_tools_and_their_buttons(
        self, make_view: MakeView, project: Project
    ) -> None:
        changes = Mock()
        view = make_view(project, on_tool_change=changes)
        assert view.active_tool is None
        for toggle, tool, checked in [
            (view.toggle_pan, "pan", (1, 0)),
            (view.toggle_zoom_tool, "zoom", (0, 1)),
            (view.toggle_zoom_tool, None, (0, 0)),
            (view.toggle_zoom_tool, "zoom", (0, 1)),
            (view.toggle_pan, "pan", (1, 0)),
            (view.toggle_pan, None, (0, 0)),
        ]:
            changes.reset_mock()
            toggle()
            assert view.active_tool == tool
            changes.assert_called_once_with(tool)
            assert (_checked(view, "Pan"), _checked(view, "Zoom")) == checked

    def test_the_buttons_report_the_tool(self, make_view: MakeView, project: Project) -> None:
        changes = Mock()
        view = make_view(project, on_tool_change=changes)
        for name, tool in [("Pan", "pan"), ("Zoom", "zoom"), ("Zoom", None)]:
            changes.reset_mock()
            _button(view, name).invoke()
            assert view.active_tool == tool
            changes.assert_called_once_with(tool)
            assert _checked(view, name) == (tool is not None)

    def test_a_tool_that_is_unavailable_reports_nothing(
        self, make_view: MakeView, project: Project
    ) -> None:
        changes = Mock()
        view = make_view(project, on_tool_change=changes)
        view.canvas.widgetlock(object())
        view.toggle_pan()
        view.toggle_zoom_tool()
        assert view.active_tool is None
        changes.assert_not_called()

    def test_nothing_happens_after_teardown(self, make_view: MakeView, project: Project) -> None:
        changes = Mock()
        view = make_view(project, on_tool_change=changes)
        view.teardown()
        view.toggle_pan()
        view.toggle_zoom_tool()
        assert view.active_tool is None
        _button(view, "Pan").invoke()
        changes.assert_not_called()


class TestGrid:
    def test_hiding_and_showing_repaints_at_once(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        assert view.grid_visible
        shown = pixels(view)
        view.set_grid_visible(False)
        assert not view.grid_visible
        assert not any(line.get_visible() for line in view.ax.get_xgridlines())
        assert not any(line.get_visible() for line in view.ax.get_ygridlines())
        assert not np.array_equal(pixels(view), shown)
        assert_screen_is_current(view)
        hidden = pixels(view)
        view.full_redraw()
        assert np.array_equal(pixels(view), hidden)
        view.set_grid_visible(True)
        assert view.grid_visible
        assert np.array_equal(pixels(view), shown)
        assert_screen_is_current(view)

    def test_the_same_value_does_nothing(
        self, make_view: MakeView, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        view = make_view(project)
        draw = Mock(wraps=view.canvas.draw)
        monkeypatch.setattr(view.canvas, "draw", draw)
        view.set_grid_visible(True)
        draw.assert_not_called()
        view.set_grid_visible(False)
        view.set_grid_visible(False)
        draw.assert_called_once()

    @pytest.mark.parametrize("visible", [False, True])
    def test_blitting_afterwards_keeps_the_new_grid(
        self, make_view: MakeView, project: Project, visible: bool
    ) -> None:
        view = make_view(project)
        view.set_grid_visible(False)
        view.set_grid_visible(visible)
        scene = pixels(view)
        view.blit_selection("ci_001")
        highlighted = pixels(view)
        view.set_grid_visible(not visible)
        view.set_grid_visible(visible)
        assert np.array_equal(pixels(view), highlighted)
        view.blit_selection(None)
        assert np.array_equal(pixels(view), scene)
        assert_screen_is_current(view)

    def test_the_highlight_stays_and_can_be_removed(
        self, make_view: MakeView, project: Project
    ) -> None:
        view = make_view(project)
        view.set_grid_visible(False)
        scene = pixels(view)
        view.blit_selection("ry_001")
        highlighted = pixels(view)
        view.set_grid_visible(True)
        project.select("ln_001")
        view.set_grid_visible(False)
        assert np.array_equal(pixels(view), highlighted)
        view.blit_selection(None)
        assert np.array_equal(pixels(view), scene)
        assert_screen_is_current(view)

    def test_project_changes_and_the_stale_mark_are_left_alone(
        self, make_view: MakeView, project: Project
    ) -> None:
        changes = Mock()
        view = make_view(project, on_stale_change=changes)
        view.set_grid_visible(False)
        expected = pixels(view)
        view.set_grid_visible(True)
        move_point(project, "pt_002", 123520.0, 4567950.0)
        view.set_grid_visible(False)
        assert not view.is_stale
        assert np.array_equal(pixels(view), expected)
        changes.assert_not_called()
        view.mark_stale()
        changes.reset_mock()
        view.set_grid_visible(True)
        view.set_grid_visible(False)
        assert view.is_stale
        assert np.array_equal(pixels(view), expected)
        changes.assert_not_called()

    def test_the_view_and_the_pending_redraw_are_kept(
        self, make_view: MakeView, project: Project, tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        view = make_view(project)
        monkeypatch.setattr(canvas_view, "_REDRAW_DELAY_MS", 60_000)
        view.zoom_in()
        zoomed, jobs = limits(view), pending_jobs(tk_root)
        view.set_grid_visible(False)
        assert limits(view) == zoomed
        assert set(jobs) <= set(pending_jobs(tk_root))
        assert_screen_is_current(view)
        hidden = pixels(view)
        view.full_redraw()
        assert np.array_equal(pixels(view), hidden)

    def test_nothing_happens_after_teardown(self, make_view: MakeView, project: Project) -> None:
        view = make_view(project)
        view.teardown()
        before = pixels(view)
        view.set_grid_visible(False)
        assert view.grid_visible
        assert np.array_equal(pixels(view), before)


class TestTeardown:
    def _busy_view(self, make_view: MakeView, project: Project) -> CanvasView:
        """A view with a pulse, a delayed redraw and an idle draw pending."""
        view = make_view(project)
        view.mark_stale()
        view.zoom_in()
        return view

    def test_it_cancels_every_job(
        self, make_view: MakeView, project: Project, tk_root: tk.Tk
    ) -> None:
        view = self._busy_view(make_view, project)
        assert pending_jobs(tk_root)
        view.teardown()
        view.teardown()
        assert not pending_jobs(tk_root)

    def test_nothing_happens_afterwards(
        self, make_view: MakeView, project: Project, tk_root: tk.Tk
    ) -> None:
        moves = Mock()
        view = make_view(project, on_cursor_move=moves)
        view.teardown()
        before = pixels(view)
        view.mark_stale()
        view.full_redraw()
        view.redraw_if_stale()
        view.blit_selection("ci_001")
        view.show_new_project()
        view.zoom_in()
        view.fit_to_scene()
        view.ax.set_xlim(0, 1)
        mouse(view, "motion_notify_event", 300, 250)
        resize(view, 300, 300)
        assert not pending_jobs(tk_root)
        assert np.array_equal(pixels(view), before)
        moves.assert_not_called()

    @pytest.mark.parametrize("destroy", ["parent", "root"])
    def test_destroying_the_widgets_is_enough(
        self, make_view: MakeView, project: Project, tk_root: tk.Tk, destroy: str
    ) -> None:
        view = self._busy_view(make_view, project)
        if destroy == "root":
            tk_root.destroy()
        else:
            view.toolbar.master.destroy()
            assert not pending_jobs(tk_root)
            tk_root.update()
        view.teardown()


def _button(view: CanvasView, name: str) -> tk.Button | tk.Checkbutton:
    """The toolbar button labelled ``name``."""
    return next(
        child
        for child in view.toolbar.pack_slaves()
        if isinstance(child, tk.Button | tk.Checkbutton) and child.cget("text") == name
    )


def _checked(view: CanvasView, name: str) -> int:
    return int(view.toolbar.getvar(str(_button(view, name).cget("variable"))))


def _set_visibility(project: Project, obj_id: str, *, visible: bool) -> None:
    project.execute(ModifyObjectCommand(*context(project), obj_id, {"visibility": visible}))


def _is_horizontal(line: Line2D) -> bool:
    rows = ends(line)
    return len(rows) == 2 and rows[0, 1] == pytest.approx(rows[1, 1], abs=0.01)


def _labels(view: CanvasView) -> list[str]:
    """The texts of the labels next to the canvas."""
    siblings = view.canvas.get_tk_widget().master.winfo_children()
    return [str(child.cget("text")) for child in siblings if isinstance(child, tk.Label)]
