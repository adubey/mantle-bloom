#!/usr/bin/env bash
# Rebuild stored lesson data, then run the complete lesson test set (#1357).
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
TASK_TMP="${MANTLE_BLOOM_LESSON_TMP:-${RUNNER_TEMP:-${TMPDIR:-/tmp}}}"
SAVES_DIR="$TASK_TMP/mantle-bloom-lesson-saves"
CACHE_DIR="$TASK_TMP/mantle-bloom-lesson-cache"

python3 "$SCRIPT_DIR/compute_budget.py" check --run sim --gb 6
"$REPO_ROOT/backend/.venv/bin/python" "$SCRIPT_DIR/debug/regenerate_lesson_worlds.py" --saves-dir "$SAVES_DIR" --cache-dir "$CACHE_DIR"

cd "$REPO_ROOT/backend"
source .venv/bin/activate
python3 "$SCRIPT_DIR/compute_budget.py" check --run unit
WORKERS="$(python3 "$SCRIPT_DIR/compute_budget.py" workers --run unit)"
python -m pytest unit_tests/*lesson*.py -q -n "$WORKERS"

cd "$REPO_ROOT/frontend"
npm run test:lessons
