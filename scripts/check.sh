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

RUFF="$ROOT/.venv/bin/ruff"
PYLINT="$ROOT/.venv/bin/pylint"
PYRIGHT="$ROOT/.venv/bin/pyright"
PYTEST="$ROOT/.venv/bin/pytest"

echo "==> [1/5] ruff check ."
"$RUFF" check .

echo "==> [2/5] ruff format --check ."
"$RUFF" format --check .

echo "==> [3/5] pylint (all tracked *.py)"
# shellcheck disable=SC2046  # word-splitting of the file list is intended
"$PYLINT" $(git ls-files '*.py')

echo "==> [4/5] pyright"
# CI runs with its Python on PATH; here the virtualenv may not be activated.
"$PYRIGHT" --pythonpath "$ROOT/.venv/bin/python"

echo "==> [5/5] pytest"
# Mirror CI: a pytest exit code of 5 means "no tests collected", which CI
# treats as success.
"$PYTEST" --tb=short || {
    code=$?
    if [ "$code" -eq 5 ]; then
        echo "No tests collected."
    else
        exit "$code"
    fi
}

echo
echo "==> All CI checks passed."
