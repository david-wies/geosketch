#!/usr/bin/env bash
#
# Run the same checks as the `lint` and `test` jobs in .github/workflows/ci.yml,
# in the same order, against the project virtualenv. Run this before every
# commit/push so CI failures surface locally first.
#
# As in CI, a failed check does not stop the ones after it. The script lists the
# failures at the end and exits with status 1 if there were any.
#
# Before the checks it compares the virtualenv with requirements-dev.txt. CI has
# no such step because it installs that file from scratch on every run.
#
# Keep this script in lockstep with ci.yml: if a step is added, removed, or
# reordered there, mirror the change here (and vice versa).
#
# Usage:
#   ./scripts/check.sh          # both stages
#   ./scripts/check.sh lint     # the eight static checks
#   ./scripts/check.sh test     # pytest with coverage (under xvfb-run if installed)
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

BIN="$ROOT/.venv/bin"
PYTHON="$BIN/python"

FAILED=()

# check <name> <command...>: run one check and record it if it fails.
check() {
  local name="$1"
  shift
  echo "==> $name"
  "$@" || FAILED+=("$name")
}

# Run a command on every tracked Python file.
on_python() {
  git ls-files -z '*.py' | xargs -0 "$@"
}

# Run a command on our own Markdown files.
on_markdown() {
  git ls-files -z '*.md' ':!.claude' ':!.github' | xargs -0 "$@"
}

run_lint() {
  check "[lint 1/8] ruff check" "$BIN/ruff" check .
  check "[lint 2/8] ruff format --check" "$BIN/ruff" format --check .
  check "[lint 3/8] pylint" on_python "$BIN/pylint"
  check "[lint 4/8] yamllint" "$BIN/yamllint" --strict .
  check "[lint 5/8] pymarkdown" on_markdown "$BIN/pymarkdown" scan
  # Before mdformat, which deletes the cells this step reports.
  check "[lint 6/8] check_tables.py" on_markdown "$PYTHON" scripts/check_tables.py
  check "[lint 7/8] mdformat --check" on_markdown "$BIN/mdformat" --check
  # CI runs with its Python on PATH; here the virtualenv may not be activated.
  check "[lint 8/8] pyright" "$BIN/pyright" --pythonpath "$PYTHON"
}

run_test() {
  local cmd=("$BIN/pytest" --cov --tb=short -rs)
  # As in CI, a virtual display, so test windows do not flash on the desktop.
  if command -v xvfb-run >/dev/null; then
    cmd=(xvfb-run -a "${cmd[@]}")
  fi
  check "[test 1/1] pytest --cov" "${cmd[@]}"
}

check_venv() {
  check "[venv] check_venv.py" "$PYTHON" scripts/check_venv.py requirements-dev.txt
}

STAGE="${1:-all}"
case "$STAGE" in
  lint)
    check_venv
    run_lint
    ;;
  test)
    check_venv
    run_test
    ;;
  all)
    check_venv
    run_lint
    run_test
    ;;
  *)
    echo "Usage: $0 [lint|test|all]" >&2
    exit 2
    ;;
esac

echo
if [ "${#FAILED[@]}" -gt 0 ]; then
  echo "==> ${#FAILED[@]} check(s) failed:" >&2
  printf '      %s\n' "${FAILED[@]}" >&2
  exit 1
fi
echo "==> All checks passed (stage: $STAGE)."
