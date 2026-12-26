#!/usr/bin/env bash
# Run only the backend unit tests affected by this branch's changes -- a faster loop than
# bin/unit_test.sh's full suite when you're iterating on a handful of files. "Affected" is
# computed by bin/list_affected_tests.py: the change set is the diff against main plus
# anything currently uncommitted, mapped to test files through app/'s own import graph (a
# module's tests, plus every module that transitively imports it). Pass --base <ref> to
# compare against something other than main; anything else is forwarded to pytest, e.g.
# `./bin/affected_test.sh -v` or `./bin/affected_test.sh -n 2`. The default worker count comes
# from bin/compute_budget.py, as in bin/unit_test.sh.
#
# Falls back to the full suite whenever the affected set can't be trusted (a file the import
# graph can't map, e.g. a new __init__.py) -- see list_affected_tests.py's docstring. This is
# the pre-push check (CI runs it on every PR with --base set to the PR's base); the routine
# suite runs on a schedule in .github/workflows/full-suite.yml. Lesson tests are excluded and
# run via bin/release_lesson_check.sh after release data regeneration.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"

# --base can appear anywhere, not just first -- everything else is forwarded to pytest
# untouched, in order (e.g. `./bin/affected_test.sh -v --base main` must not hand pytest a
# literal "--base main" it doesn't understand).
BASE_ARGS=()
PYTEST_ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --base)
      BASE_ARGS=(--base "$2")
      shift 2
      ;;
    *)
      PYTEST_ARGS+=("$1")
      shift
      ;;
  esac
done

# Word-split intentionally (no mapfile -- macOS ships bash 3.2, which lacks it): every path
# list_affected_tests.py prints is a plain unit_tests/test_*.py filename, never containing a
# space.
AFFECTED="$(python3 "$SCRIPT_DIR/list_affected_tests.py" "${BASE_ARGS[@]+"${BASE_ARGS[@]}"}")"
# Lesson tests and their prepared-data checks run in the release workflow, where the lesson
# data is regenerated first. Keep unrelated backend changes from selecting them in routine CI.
AFFECTED="$(printf '%s\n' "$AFFECTED" | grep -vE '(^|/)test_[^/]*lesson[^/]*\.py$' || true)"
if [[ -z "$AFFECTED" ]]; then
  echo "No affected tests." >&2
  exit 0
fi

WORKERS="$(python3 "$SCRIPT_DIR/compute_budget.py" workers --run unit)"

cd "$REPO_ROOT/backend"
source .venv/bin/activate
python -m pytest $AFFECTED -q -n "$WORKERS" "${PYTEST_ARGS[@]+"${PYTEST_ARGS[@]}"}"
