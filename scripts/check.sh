#!/usr/bin/env bash
#
# Run the same checks as the `lint-and-test` job in .github/workflows/ci.yml,
# in the same order, against the project virtualenv. Run this before every
# commit/push so CI failures surface locally first.
#
# Keep this script in lockstep with ci.yml: if a step is added, removed, or
# reordered there, mirror the change here (and vice versa).
#
# Usage:
#   ./scripts/check.sh
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON="$ROOT/.venv/bin/python"
RUFF="$ROOT/.venv/bin/ruff"
PYLINT="$ROOT/.venv/bin/pylint"
YAMLLINT="$ROOT/.venv/bin/yamllint"
PYMARKDOWN="$ROOT/.venv/bin/pymarkdown"
MDFORMAT="$ROOT/.venv/bin/mdformat"
PYRIGHT="$ROOT/.venv/bin/pyright"
PYTEST="$ROOT/.venv/bin/pytest"

echo "==> [1/9] ruff check ."
"$RUFF" check .

echo "==> [2/9] ruff format --check ."
"$RUFF" format --check .

echo "==> [3/9] pylint (all tracked *.py)"
# shellcheck disable=SC2046  # word-splitting of the file list is intended
"$PYLINT" $(git ls-files '*.py')

echo "==> [4/9] yamllint"
"$YAMLLINT" --strict .

echo "==> [5/9] pymarkdown (own Markdown files)"
git ls-files -z '*.md' ':!.claude' ':!.github' | xargs -0 "$PYMARKDOWN" scan

# Before mdformat, which deletes the cells this step reports.
echo "==> [6/9] check_tables.py (own Markdown files)"
git ls-files -z '*.md' ':!.claude' ':!.github' | xargs -0 "$PYTHON" scripts/check_tables.py

echo "==> [7/9] mdformat --check (own Markdown files)"
git ls-files -z '*.md' ':!.claude' ':!.github' | xargs -0 "$MDFORMAT" --check

echo "==> [8/9] pyright"
# CI runs with its Python on PATH; here the virtualenv may not be activated.
"$PYRIGHT" --pythonpath "$PYTHON"

echo "==> [9/9] pytest --cov"
"$PYTEST" --cov --tb=short

echo
echo "==> All CI checks passed."
