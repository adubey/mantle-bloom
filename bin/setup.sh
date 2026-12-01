#!/usr/bin/env bash
# One-step setup for a fresh clone or a new worktree: creates backend/.venv (if missing) and
# installs the backend's runtime, test and lint deps at the versions pinned in
# backend/constraints.txt, installs the frontend's deps from frontend/package-lock.json,
# and initializes/syncs CodeGraph (expected @colbymchenry/codegraph@1.6.7) when not in CI.
# Safe to re-run any time -- pip skips what's already satisfied, npm ci only runs when
# package-lock.json is newer than the last install, and codegraph sync refreshes an existing
# index (delete .codegraph/ to force a full rebuild). Note: npm install -g only runs when
# codegraph is missing from PATH; existing installs keep their version (mismatch warns).
#
# Each worktree gets its own venv: don't symlink another tree's, since a branch that changes
# backend/constraints.txt would then upgrade the venv every other tree runs from.
#
# PYTHON overrides the interpreter used to create the venv (default python3, needs 3.10+).
# --backend-only skips the frontend (CodeGraph still indexes unless opted out).
# MANTLE_BLOOM_SKIP_RUST=1 skips building the Rust extension.
# MANTLE_BLOOM_SKIP_CODEGRAPH=1 skips CodeGraph CLI install and indexing.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"

frontend=true
while [ $# -gt 0 ]; do
  case "$1" in
    --backend-only) frontend=false; shift ;;
    *)
      echo "Unknown argument: $1 (supported: --backend-only)" >&2
      exit 1
      ;;
  esac
done

cd "$REPO_ROOT/backend"
if [ ! -x .venv/bin/python ]; then
  "${PYTHON:-python3}" -c 'import sys; sys.exit(sys.version_info < (3, 10))' \
    || { echo "Need Python 3.10+ (set PYTHON=/path/to/python3.x)" >&2; exit 1; }
  echo "Creating backend/.venv with $("${PYTHON:-python3}" --version)..."
  "${PYTHON:-python3}" -m venv .venv
  .venv/bin/python -m pip install -q --upgrade pip
fi
echo "Installing backend deps..."
.venv/bin/python -m pip install -q -r requirements.txt -c constraints.txt

if [ "${MANTLE_BLOOM_SKIP_RUST:-0}" != "1" ]; then
  echo "Building Rust extension..."
  .venv/bin/python "$REPO_ROOT/bin/build_rust.py" --skip-if-unchanged
fi

# Persist a per-worktree save-directory default for tools that need frontend-saved worlds.
# This file lives under the ignored venv so setup doesn't expose a personal path in Git.
SAVE_ENV="$REPO_ROOT/backend/.venv/mantle-bloom-env.sh"
if [ ! -f "$SAVE_ENV" ]; then
  cat > "$SAVE_ENV" <<'EOF'
# Frontend Save writes worlds to /Users/$USER/Downloads.
# Resolve the home directory only when this local file is sourced; keep $USER literal in docs.
export MANTLE_BLOOM_SAVES_DIR="${MANTLE_BLOOM_SAVES_DIR:-$HOME/Downloads}"
EOF
fi

if [ "$frontend" = true ]; then
  cd "$REPO_ROOT/frontend"
  if [ ! -f node_modules/.package-lock.json ] || [ package-lock.json -nt node_modules/.package-lock.json ]; then
    echo "Installing frontend deps..."
    npm ci --no-audit --no-fund
  else
    echo "Frontend deps up to date."
  fi
fi

# Index or sync the worktree for CodeGraph (skip in CI or when opted out).
CODEGRAPH_PIN="1.6.7"
if [ -z "${CI:-}" ] && [ "${MANTLE_BLOOM_SKIP_CODEGRAPH:-0}" != "1" ]; then
  if ! command -v codegraph >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
    echo "Installing CodeGraph CLI (@colbymchenry/codegraph@$CODEGRAPH_PIN)..."
    npm install -g "@colbymchenry/codegraph@$CODEGRAPH_PIN" || echo "CodeGraph CLI install failed; skipping index." >&2
  fi
  if ! command -v codegraph >/dev/null 2>&1; then
    echo "CodeGraph CLI not found on PATH; skipping index." >&2
  else
    cg_ver="$(codegraph --version 2>/dev/null || true)"
    if [ -n "$cg_ver" ] && [ "$cg_ver" != "$CODEGRAPH_PIN" ]; then
      echo "Warning: codegraph version $cg_ver differs from expected $CODEGRAPH_PIN." >&2
    fi
    if [ ! -f "$REPO_ROOT/.codegraph/codegraph.db" ]; then
      echo "Initializing CodeGraph index..."
      (cd "$REPO_ROOT" && codegraph init -y) || echo "CodeGraph init failed; skipping index." >&2
    else
      echo "Syncing CodeGraph index..."
      (cd "$REPO_ROOT" && codegraph sync) || echo "CodeGraph sync failed; skipping." >&2
    fi
  fi
fi

echo 'Local saved-world lookup defaults to /Users/$USER/Downloads; set MANTLE_BLOOM_SAVES_DIR to override.'
echo "Done. Tests: ./bin/affected_test.sh (or ./bin/unit_test.sh); app: ./bin/restart.sh"
