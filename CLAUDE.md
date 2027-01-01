# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Communication style

**Use caveman mode by default** for all conversational responses (the `caveman` plugin, `full` level). Drop articles, filler, pleasantries, and hedging; fragments are fine; keep all technical substance and exact terms. **Exceptions — write normal prose for:** code, commit messages, PR/issue bodies and comments, security warnings, and irreversible-action confirmations. The user can override per-session with "stop caveman" / "normal mode" or change level with `/caveman lite|full|ultra`.

## Keeping this file current

This document describes a moving target. The repo will grow source code, a package manifest, a test suite, and a git remote over time. **When you make a change that invalidates anything here, update this file in the same turn** — do not leave future Claude instances reading stale guidance. In particular, revise the sections below as soon as the relevant condition flips:

- **Domain model** — when the spec in `spec/MVP.md` changes, reconcile the eight-point list here (especially ID prefixes, angle conventions, and the vector endpoint formula).
- **UI architecture** (`geometry/ui/CLAUDE.md`) — keep its module pointers current, and mark what is not built yet.

If you're unsure whether a change warrants a CLAUDE.md edit, err toward updating: a small stale line is worse than a small redundant one.

## License

This project is licensed under the **Apache License 2.0**. The full text is in `LICENSE` at the repo root.

**Every new Python source file must begin with this header** (adjust the filename comment as needed):

```python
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
```

Apply this header to:

- All files under `geometry/` (including `__init__.py` stubs)
- `main.py`
- `spec/design/_generate_drawio.py`
- Any new `.py` file added to the project, including test files under `tests/`

Do **not** add headers to `.md`, `.toml`, `.drawio`, `.json`, or other non-code files.

When adding a third-party dependency, verify it carries a license compatible with Apache 2.0 (permissive licenses — MIT, BSD, Apache 2.0 — are fine; GPL is not). Note any compatibility checks here if a non-obvious dependency is added.

- `pylint` (GPL-2.0-or-later) and `yamllint` (GPL-3.0-or-later) are development tools only: they run as separate programs, are never imported by `geometry/`, and are not in the wheel. Keep them out of `requirements.txt` and `[project] dependencies`.

## Repository status

The headless core is implemented: `models/`, `utils/`, `project.py`, `persistence/`, and in `services/` the `geometry`, `validation`, `commands`, `recompute`, `dep_graph` and `render` modules (`geometry` still lacks convex skull, and Solid measures for unequal layers and 3D hull Solids; `render` has the 2D builders only). The main window exists: `canvas/canvas_view.py` and `canvas/viewport.py`, and in `ui/` the menubar with shortcuts, the toolbar, the status bar, opening and saving project files, `canvas_tabs.py` (2D tab only) and `side_panel.py` (empty body). Still missing: `services/slice.py`, the 3D and Slice tabs, click capture (so the window cannot create or select objects), cards, object and Options dialogs and the properties panel. The entry point (`geometry/__main__.py`) opens the main window; `--version` prints the version without one.

The real entry point is `geometry/__main__.py` (declared in `pyproject.toml`). `main.py` at the repo root is a convenience shim for `python main.py` during development; keep all startup logic in `geometry/__main__.py`.

## Code style

Multi-paragraph docstrings with a `Fields` section are **encouraged** for all public classes (especially data models and service methods). Use NumPy docstring style:

```python
class Foo:
    """One-line summary.

    Fields
    ------
    bar : str
        Description of bar.
    baz : int
        Description of baz.
    """
```

This overrides any default "one short line max" rule — rich documentation is valuable in this codebase.

Inline comments follow the normal rule: only when the WHY is non-obvious.

## Environment + common commands

The project has a Python 3.14 virtualenv at `.venv/` (gitignored). `requirements.txt` holds the runtime dependencies as ranges, and `requirements-dev.in` adds the development tools (`ruff`, `pytest`, `pylint`, `pyright`, `pytest-cov`, `yamllint`, `pymarkdownlnt`, `mdformat`, `mdformat-gfm`, and `flake8`) and `packaging`, which `scripts/check_venv.py` imports. `requirements-dev.txt` is the lock file compiled from both: exact versions of every package, installed by CI and the virtualenv. Never edit it by hand. Note that `flake8` is installed/available but is **not** one of the CI gate checks listed below. Activate it before running anything:

```bash
source .venv/bin/activate          # or: .venv/bin/python <cmd>
```

- **`./scripts/check.sh` — run the full CI gate locally. Run this before every commit/push.** It mirrors the `lint` and `test` jobs in `.github/workflows/ci.yml` step-for-step and in order; keep the two in lockstep. `./scripts/check.sh lint` and `./scripts/check.sh test` run one stage. `.github/workflows/release.yml` has no copy of the checks: it calls `ci.yml` as a reusable workflow and publishes only if every job passes.
- `python3 -m venv .venv && .venv/bin/python -m pip install -r requirements-dev.txt` — recreate the venv from scratch (e.g. on a fresh clone). Use the **venv's own pip** (`.venv/bin/python -m pip`), not the system pip — system pip on Debian redirects `--prefix` installs to a `local/` subdirectory and skips entry-point script creation.
- `.venv/bin/python -m pip install -r requirements-dev.txt` — bring the venv back in line with the lock file. Run it when `check.sh` reports a `[venv]` mismatch, for example after pulling a Dependabot merge. In a worktree whose `.venv` is a symlink, do not run it: replace the link with a separate venv instead (see "Parallel sessions"; `check_venv.py` prints the command).
- `uvx --python 3.14 --from pip-tools pip-compile --strip-extras --output-file=requirements-dev.txt requirements-dev.in` — regenerate the lock file after editing `requirements-dev.in` or `requirements.txt`. Add `--upgrade` to move every package to the newest version its constraints allow. `tests/test_requirements_lock.py` fails if you forget. It uses pip-tools because Dependabot supports `pip-compile` files; no Dependabot PR has confirmed that here yet.
- `.venv/bin/python spec/design/_generate_drawio.py` — regenerate `spec/design/geometry-app-ui-ux.drawio` from the Python source. Run this whenever you change the generator; never hand-edit the drawio XML.

The gate has two independent stages, which are separate CI jobs that run in parallel: tests run whether or not lint passes. **`lint`** is checks 1–8 and **`test`** is check 9. All must pass, but a failed check does not stop the ones after it, so one run shows every failure. Before either stage, `scripts/check.sh` runs `scripts/check_venv.py`, which fails if a package pinned in `requirements-dev.txt` is missing from the venv or has another version (extra packages and the Python version are not checked); CI has no such step because it installs that file from scratch. `scripts/check.sh` then runs the checks in this exact order:

1. `.venv/bin/ruff check .` — lint. Rule families are listed in `[tool.ruff.lint]` in `pyproject.toml`.
2. `.venv/bin/ruff format --check .` — formatting is verified, not applied. Run `.venv/bin/ruff format .` first to apply it.
3. `.venv/bin/pylint $(git ls-files '*.py')` — runs over **every tracked `.py` file** with no `--fail-under`, so *any* message (including refactor/convention messages like `duplicate-code` across test files) fails CI. Lint config lives under `[tool.pylint.*]` in `pyproject.toml`.
4. `.venv/bin/yamllint --strict .` — YAML lint. Rules live in `.yamllint`; `--strict` makes warnings fail too.
5. `pymarkdown scan` — Markdown structure (heading levels, fence languages, blank lines). Covers tracked `.md` files outside `.claude/` and `.github/`; rules live in `[tool.pymarkdown]` in `pyproject.toml`.
6. `scripts/check_tables.py` — fails when a Markdown table row has more cells than its header. **Escape `|` inside table cells as `\|`, even in code spans:** GitHub hides the extra cells and mdformat deletes them, so fix these rows before applying mdformat.
7. `mdformat --check` — Markdown formatting, same files, settings in `.mdformat.toml`. To apply it: `git ls-files -z '*.md' ':!.claude' ':!.github' | xargs -0 .venv/bin/mdformat`.
8. `.venv/bin/pyright --pythonpath .venv/bin/python` — type check in `standard` mode. Pyright is the engine behind Pylance; both read `[tool.pyright]` in `pyproject.toml`. Do not exempt files or switch rules off there; suppress a deliberate error with a one-line `# pyright: ignore[<rule>]`.
9. `.venv/bin/pytest --cov` — run tests and fail if coverage of `geometry/` drops below `fail_under` in `[tool.coverage.report]`. Plain `pytest` skips the coverage check. CI runs it under `xvfb-run -a`, a virtual X display, and `check.sh` does the same when `xvfb-run` is installed, using the real display otherwise. UI and canvas tests take the `tk_root` fixture from `tests/conftest.py`: without a display it skips the test, or fails it when `CI` is set. It also reports exceptions raised in Tk callbacks, which Tk only prints.

A third CI job, `build-wheel`, builds the wheel, checks that it contains only `geometry/`, installs it and runs `geosketch --version` (CI has no display). It is deliberately not part of `check.sh`; it mirrors the build and smoke-test steps in `release.yml`, so change those two together.

`lint`, `test` and `build-wheel` are required checks in the branch protection of `main`, matched by job name. Renaming a job blocks every PR until the protection rule changes too, so ask the user before doing it.

Packages are listed explicitly in `pyproject.toml` (`[tool.setuptools.packages.find]`).

**GitHub Actions conventions.** Third-party actions are **pinned to a full commit SHA** with a trailing `# vX.Y.Z` comment (e.g. `actions/checkout@34e1148…  # v4.3.1`) — never a floating tag. Match this when adding or bumping an action. `.github/dependabot.yml` runs weekly `pip` and `github-actions` update groups; the latter keeps these SHA pins current (so review/merge those PRs rather than hand-bumping). Dependabot PRs carry the `dependencies` label. Other workflows beyond `ci.yml`: `codeql.yml` (weekly CodeQL scan), `dependency-review.yml` (PR license/vuln gate, denies GPL/AGPL/LGPL), `release.yml` (tag-triggered build + GitHub Release).

**NumPy float64** is the reference precision for all geometry results.

## Spec-driven workflow (how the user expects work to be done)

The user follows the **Spec-Driven Workflow v1** documented in `.github/instructions/spec-driven-workflow-v1.instructions.md`. Three artifacts are treated as the source of truth and should be kept in sync when work happens:

- `requirements.md` — user stories + acceptance criteria in **EARS notation** (`WHEN … THE SYSTEM SHALL …`)
- `design.md` — architecture, data flow, interfaces, data models
- `tasks.md` — trackable implementation plan

The expected phase loop is **Analyze → Design → Implement → Validate → Reflect → Handoff**. When the user asks for "the spec", "the design", or "tasks", they mean these documents — create them if missing rather than improvising prose answers.

The `spec/MVP.md` document is the authoritative product spec. When something in conversation conflicts with it, surface the conflict before changing the spec.

## Domain model that recurs across every feature

Eight things below appear in nearly every form, calculation, and persistence concern — keep them straight before editing anything geometry-related:

1. **Coordinate system is UTM in meters**, expressed as `(easting, northing)`. Every Point also has an `altitude` (Z) in meters, defaulting to 0.0 when absent from the JSON. Easting comes first in tuples; northing comes first in the *point-import text format* (regex `(\w+)\s+([\d.-]+)\s+([\d.-]+)` captures name, then northing, then easting). Do not flip these silently. The domain's 2D geometry calculations (area, polygon intersection) use only (easting, northing). Distance between two Points is **3D** (`√[(Δe)²+(Δn)²+(Δz)²]`). Altitude is additionally used by the 3D and Slice view tabs.
2. **Two angle conventions coexist.** Azimuth is clockwise from North in `[0, 2π)`. Angle is standard-math counter-clockwise from East. Every direction-bearing object (Line, Ray, Vector, Tangent) carries `direction_mode` (`azimuth`|`angle`) and `direction_units` (`radians`|`degrees`) but stores `direction` internally in **radians**. Conversions are bidirectional. In-memory enums are uppercase (`DirectionMode.AZIMUTH`); the JSON wire format uses lowercase strings (`"azimuth"`). Deserialization is case-insensitive but always re-saves canonical lowercase. The `ElevatedObject` base class (`models/common.py`) provides `direction` and `elevation` fields to these four types — `elevation` here is the bearing angle above the horizontal plane (in radians), **not** an altitude coordinate. Altitude is a `Point`-only field; do not confuse the two.
3. **Polygons are stored CCW.** Any polygon creation path (click, form, file import, relative-offset import) ends up CCW. The one exception is `convex_hull_3d`'s rank-3 facet polygons, which are wound by outward 3D normal and may have zero `(E, N)` area (as may a flat hull lying in a vertical plane). Default mechanism is **signed-area reverse** on the user-supplied boundary order (works for convex *and* concave). Polygon **file import** additionally exposes an opt-in `Sort (centroid + polar angle)` mode for unordered point sets — this is the *only* place centroid+angle sort is allowed, and it is documented as convex-only. Polygons with `|signed_area| < EPS_AREA`, or whose thickness (`2·|signed_area| / bounding-box diagonal`) is below `EPS_DISTANCE`, are degenerate and must be rejected on creation, import and vertex edits; `CreateObjectCommand` does not check this, so its callers must run `validate_polygon_non_degenerate` first (polygons from `convex_hull_3d` are exempt). Simplicity (no self-intersections) is always validated. `is_convex` is cached on creation/modification using the cross-product method.
4. **Object identity is a string ID** of the form `"<type>_NNN"` (e.g. `pt_001`, `ln_001`, `pg_001`, `ry_001`, `vc_001`, `ci_001`, `ba_001`, `cy_001`, `so_001`, `tg_001`). References between objects (line→points, polygon→points, tangent→shape+point where shape is a Circle or Ball, intersection point→its two parent Lines/Polygons via `Point.parent_ids`, etc.) are **ID strings, not memory pointers**, and must survive save/load.
5. **Cascading delete.** Deleting a point removes every line/ray/vector/circle/tangent/polygon that references it. Deleting a line or polygon removes its intersection points. Modifying a point's coordinates or a polygon's vertices triggers recomputation of all dependents (directions, distances, intersection points); if an intersection would be lost, the command raises `IntersectionLostError` until the user chooses (`spec/MVP.md`, Point).
6. **Ten object types share a common visual envelope** of `name`, `id`, `type`, `alpha` (0.0–1.0), `visibility`. **Point** additionally carries a single `color` (marker color). All other types — **Line, Polygon, Ray, Vector, Circle, Ball, Cylinder, Solid, Tangent** — carry `line_color` (stroke/outline) and `fill_color` (interior fill). Both are always stored; `fill_color` is only rendered for objects with a closed surface (Circle, Polygon, Ball, Cylinder, Solid) — for 1D objects (Line, Ray, Vector, Tangent) it is present in the schema but ignored at render time. The JSON persistence schema in `spec/MVP.md` puts these at the top level and nests type-specific fields under `properties` — match that shape exactly when serializing.
7. **Vector endpoint formula** uses the azimuth + elevation convention: `endpoint = (origin_e + length·sin(az)·cos(el), origin_n + length·cos(az)·cos(el), origin_z + length·sin(el))`. The `sin(az)/cos(az)` swap relative to standard math angle is intentional; do not "fix" it.
8. **Distance semantics differ by argument type.** Point↔point = 3D Euclidean distance (`√[(Δe)²+(Δn)²+(Δz)²]`), matching Vector `length`. Point↔polygon = 0 if inside, else min edge distance (2D). Ray↔polygon = distance to nearest intersection or **Infinity**. Polygon↔polygon = 0 if they touch/intersect, else min edge-to-edge.

## UI architecture

Before planning or changing any UI or canvas work (`geometry/ui/`, `geometry/canvas/`, `models/slice_plane.py`), read `geometry/ui/CLAUDE.md`. It holds the binding UI rules.

## PR review and issue implementation workflow

### PR reviews

After completing a PR review, **always post the findings as a comment on the PR** using `gh pr comment <number> --body "..."`. Do not just report findings in the conversation — they must be recorded on the PR itself.

In addition to the comment, **submit a formal review** with `gh pr review <number>` to record the verdict in GitHub's review state — a plain comment does not set review state or satisfy branch-protection required-review counts. Match the event to the verdict: `--approve` when good to merge, `--request-changes` when there are blocking issues, `--comment -b "..."` for non-blocking notes. **Self-review caveat:** GitHub rejects `--approve`/`--request-changes` on a PR you authored (HTTP 422, "Can not approve your own pull request"); when author == reviewer — the common case in this single-maintainer repo — use `--comment` and state the approve/request-changes decision in the body. The `--comment` event requires a non-empty `-b/--body` (or `-F -` to pipe the same markdown you wrote for the `gh pr comment` body). The comment is the canonical, living write-up — re-edited on every review pass (see the Test Plan paragraph below); the formal review is a point-in-time verdict snapshot, and because a submitted review body cannot be edited, submit a fresh one only when the verdict changes.

When a PR includes a **Test Plan** section (a checklist of test steps), **execute every step** as part of the review — even if the checklist items are already marked done. After running each step, update the comment to mark passing items with `[x]` and failing items with a note. Do this on every review pass, including re-reviews before merge, so the test plan reflects the current state of the code.

**Verifying prior review issues is always done by reading the actual files** — never by relying on commit messages, PR comment text, or agent reports alone. For each previously raised issue, read the relevant file and line(s) to confirm the fix is present. Grepping for a function name does not count; read the body. Claiming an issue is resolved without file-level evidence is not acceptable.

**Review agents:** launch `pr-review-toolkit:comment-analyzer` and `pr-review-toolkit:pr-test-analyzer` with `model: sonnet`.

### Issue implementation

When implementing an issue that contains **Acceptance Criteria** and/or a **Definition of Done**, treat each item as a gate:

1. After finishing implementation, go through every Acceptance Criterion and every Definition of Done item one by one and verify it is satisfied.
2. Post a comment on the issue **and** on any PR that closes it, marking each item `[x]` (done) or `[ ]` (not done) with a brief note.
3. **Do not merge the PR and do not close the issue until every item is marked `[x]`.** If an item cannot be satisfied, surface the blocker explicitly before proceeding.

## Git workflow

**Never commit directly to `main`.** All changes — including documentation, spec edits, and code — must go through a feature branch and a pull request.

1. Check whether another session is using this checkout (see "Parallel sessions" below). If so, work in a new worktree instead of switching branches here.
2. Create a branch before making any changes (`git worktree add -b` already does this): `git checkout -b <type>/<short-description>` (e.g. `feat/point-model`, `fix/polygon-winding`, `docs/update-readme`).
3. Commit your work on the branch.
4. Open a PR against `main` on GitHub (`gh pr create`).
5. Do not push directly to `main` or use `git push origin main`.

Branch naming convention: `<type>/<kebab-description>` where type is one of `feat`, `fix`, `refactor`, `docs`, `chore`, `test`.

### Parallel sessions: use a separate worktree

**Before the first file edit or branch switch of a task, check whether another session is working in this checkout on a different task. If one is, do your work in a new git worktree.** Two sessions in one checkout share its branch and uncommitted files, so one can switch branches under the other or commit its changes.

1. List the other sessions with whatever the environment offers: `list_sessions` in the desktop app (compare `cwd`), `ListAgents` in the CLI. Also run `git status` and `git worktree list`.

2. A session counts if it is open in this same checkout and is not on your team. An idle session still counts while its work is unfinished: uncommitted changes, or a branch or PR that is not merged yet. Uncommitted changes you did not make count too, even if no session is listed.

3. Your team is the subagents you spawned, the session that started yours, and sessions started for the same task. They may share a checkout, but never let two of them edit the same files at once.

4. If a session counts, or you cannot tell, create a worktree from up-to-date `main` and move into it (`EnterWorktree` with `path`). Leave the original checkout's branch and files alone:

   ```bash
   git fetch origin
   git worktree add .claude/worktrees/<short-description> -b <type>/<short-description> --no-track origin/main
   ```

5. Share the main checkout's virtualenv: from the worktree root, run `ln -s ../../../.venv .venv`. Create a separate one (with the command in "Environment + common commands") only if the task changes the venv, such as adding, upgrading or removing a dependency, or if `check.sh` reports a `[venv]` mismatch. Never run `pip install` or recreate the venv through the symlink, because that changes it for every session.

6. If you are already in a worktree of your own, stay there. After the PR merges, remove the worktree as described in the `merge-pr` skill.

Read-only work (questions, reviews that only read files) does not need a worktree.

### History and merging

**Never rewrite history unless the user explicitly instructs it.** That rules out `git rebase`, `git commit --amend` on pushed commits, squashing, `git reset` of published commits, and `git push --force` / `--force-with-lease`. Review follow-ups land as new commits on top of the branch. Dependabot rebasing its own branches is fine.

**Merge a PR only when asked, and load the `merge-pr` skill first.** Use a merge commit pinned to the reviewed head (`gh pr merge <N> --merge --match-head-commit <sha>`), never a squash or rebase merge. CI must pass on the PR's current head before any merge, however the request is worded: "merge it" or "finish up" means merge once CI is green. A passing local gate does not replace CI.

## `.github/` directory — what's actually loaded

`.github/agents/`, `.github/instructions/`, and `.github/skills/` are **the user's curated library of GitHub Copilot-style agent personas, instruction docs, and skill packs**. They are *not* automatically loaded by Claude Code and they are not Claude Code subagents. Treat them as reference material the user may point you at ("follow the principal-software-engineer agent", "use the spec-driven workflow instructions"). Read the specific file when invoked; do not pre-load them.

The top-level `.agent.md` defines a "UX Design Documenter" persona — same category, same caveat.
