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

"""Command-line entry point of GeoSketch."""

import argparse
import tkinter as tk
from collections.abc import Sequence
from importlib.metadata import PackageNotFoundError, version

from geometry.ui.main_window import MainWindow

try:
    _VERSION = version("geosketch")
except PackageNotFoundError:
    _VERSION = "unknown"


def main(argv: Sequence[str] | None = None) -> None:
    """Run GeoSketch.

    Parameters
    ----------
    argv : Sequence[str], optional
        Arguments without the program name. Defaults to ``sys.argv[1:]``.

    Raises
    ------
    SystemExit
        After ``--version`` or ``--help``, on unknown arguments, and if Tk
        cannot open a window.
    """
    parser = argparse.ArgumentParser(prog="geosketch", description="2D/3D UTM geometry sketcher.")
    parser.add_argument("--version", action="version", version=f"GeoSketch v{_VERSION}")
    parser.parse_args(argv)

    try:
        root = tk.Tk()
    except tk.TclError as error:
        raise SystemExit(f"geosketch: cannot open a window: {error}") from error
    MainWindow(root)
    root.mainloop()


if __name__ == "__main__":
    main()
