# GeoSketch

A Python desktop application for creating, visualizing, and analyzing 2D and 3D geometric objects in UTM coordinates.

## What it does

GeoSketch is designed to build geometric scenes from ten object types: **Points, Lines, Rays, Vectors, Circles, Polygons, Tangents, Balls, Cylinders, and Solids**. It computes directions, distances, intersections, convexity, areas, volumes, and more. Points carry an altitude, so a scene can be viewed as a flat 2D map, in 3D, or as a slice through a cutting plane. Objects are created by clicking on the canvas, filling in a form, or importing from a file. Projects are saved as JSON.

## Status

In development, with no release and no user interface yet. Running the app prints a placeholder message.

- **Working and tested:** the ten object models, the geometry and validation services, the dependency graph (cascading delete), the undoable commands, and project save and load as JSON.
- **Not built yet:** the canvas and the UI.

See [ROADMAP.md](ROADMAP.md) for the order of work.

## Requirements

- Python 3.14+
- See `requirements.txt` for runtime dependencies (NumPy, matplotlib, shapely, scipy)

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

## Running

```bash
python main.py
# or
python -m geometry
```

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
