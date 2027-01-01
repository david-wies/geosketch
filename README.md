# GeoSketch

A Python desktop application for creating, visualizing, and analyzing 2D and 3D geometric objects in UTM coordinates.

## What it does

GeoSketch is designed to build geometric scenes from ten object types: **Points, Lines, Rays, Vectors, Circles, Polygons, Tangents, Balls, Cylinders, and Solids**. It computes directions, distances, intersections, convexity, areas, volumes, and more. Points carry an altitude, so a scene can be viewed as a flat 2D map, in 3D, or as a slice through a cutting plane. Objects are created by clicking on the canvas, filling in a form, or importing from a file. Projects are saved as JSON.

## Status

In development, with no release. Running the app opens the main window with a menubar, a toolbar, a 2D canvas and a status bar. You can open a saved project, view it and save it. You cannot yet create or select objects in the window.

- **Working and tested:** the ten object models, the geometry and validation services, the dependency graph (cascading delete), the undoable commands, project save and load as JSON, the 2D canvas and the main window with its menus, shortcuts, toolbar, status bar and collapsible side panels.
- **Not built yet:** object forms and dialogs, the Options dialog, clicking on the canvas, and the 3D and Slice tabs.

See [ROADMAP.md](ROADMAP.md) for the order of work.

## Requirements

- Python 3.14+ with Tk support
- A graphical display, to open the window
- See `requirements.txt` for runtime dependencies (NumPy, matplotlib, shapely, scipy)

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

## Running

```sh
python main.py
# or
python -m geometry
```

The side panels are empty for now. Their chevron buttons collapse and expand them. To open a project, use **File → Open…**. These shortcuts work in the window:

| Shortcut | Action |
| -- | -- |
| `Ctrl+N` | New project |
| `Ctrl+O` | Open a project |
| `Ctrl+S` | Save |
| `Ctrl+Shift+S` | Save as |
| `Ctrl+Z` | Undo |
| `Ctrl+Y` or `Ctrl+Shift+Z` | Redo |
| `Del` | Delete the selected object |
| `Esc` | Deselect |
| `F5` | Refresh the canvas |
| `Ctrl++` or `Ctrl+=` | Zoom in |
| `Ctrl+-` | Zoom out |
| `Ctrl+0` | Fit the view to the scene |

Undo, redo and delete have nothing to act on until the window can select and edit objects.

To print the version without opening a window, install the package and run `geosketch`:

```sh
pip install .
geosketch --version
```

Without installing the package, `python -m geometry --version` prints `GeoSketch vunknown`.

The window icon is read from `GeoSketch.png` in the repository root. The wheel does not include it, so an installed copy logs a warning and runs without the icon.

If the app stops with `geosketch: cannot open a window`, Tk found no display. Run it in a desktop session.

## Development

```bash
# All CI checks: lint, format, pylint, YAML, Markdown, pyright, tests with coverage
./scripts/check.sh

# One stage only
./scripts/check.sh lint
./scripts/check.sh test

# Tests only
.venv/bin/pytest

# Regenerate the UI wireframe (after editing spec/design/_generate_drawio.py)
.venv/bin/python spec/design/_generate_drawio.py
```

## Project layout

```text
geometry/       main package (models, services, canvas, ui, persistence, utils)
spec/           product spec (MVP.md) and UI/UX wireframes
docs/           architecture and design notes
tests/          pytest suite
main.py         convenience shim for python main.py during development
```

## License

Apache License 2.0 — see [LICENSE](LICENSE).
