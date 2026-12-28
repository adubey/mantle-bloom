#!/usr/bin/env bash
# Start (or restart) mantle-bloom in the background.
#
# Default: the single-process app (backend + production frontend bundle served from one
# origin by FastAPI, see backend/app/desktop.py). Builds the frontend, then runs it on
# :8000 -- one process, one port, the same thing bin/package.sh freezes into a binary.
#
# --dev: the two-process development setup instead -- uvicorn + the Vite dev server (hot
# module reload, unminified) on a separate port, for active frontend work. Only --dev needs
# a second port.
#
# --port overrides the default 8000 (e.g. to run a second instance alongside one already
# up); --frontend-port overrides the Vite dev port (5173, --dev only). Logs go to
# /tmp/mantle-bloom-<port>.log (and /tmp/mantle-bloom-frontend-<frontend-port>.log in --dev)
# so parallel instances don't clobber each other.
#
# --replay-log turns on the server's replay log (backend/app/replay_log.py, #442): the world
# before any step whose health metrics go askew is saved for replay, under
# $MANTLE_BLOOM_REPLAY_LOG_DIR, or ~/.mantle-bloom/replay-logs/<port>/ if that isn't set. Off
# by default. See docs/debugging/replay-logs.md.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
export MANTLE_BLOOM_RIVER_ARM="${MANTLE_BLOOM_RIVER_ARM:-outlet-bound}"
export MANTLE_BLOOM_DEPTH_CAP_M="${MANTLE_BLOOM_DEPTH_CAP_M:-20000}"
cd "$REPO_ROOT"

# Interactive launches default to auto. Preserve an empty setting for validation.
export MANTLE_BLOOM_THREADS="${MANTLE_BLOOM_THREADS-auto}"
dev=false
port=8000
frontend_port=5173
stay_awake=false
replay_log=false
while [ $# -gt 0 ]; do
  case "$1" in
    --threads)
      export MANTLE_BLOOM_THREADS="${2:?--threads requires a positive integer or auto}"
      shift 2 ;;
    --threads=*) export MANTLE_BLOOM_THREADS="${1#*=}"; shift ;;
    --dev) dev=true; shift ;;
    --stay-awake) stay_awake=true; shift ;;
    --replay-log) replay_log=true; shift ;;
    --port|--backend-port)
      port="$2"; shift 2 ;;
    --frontend-port)
      frontend_port="$2"; shift 2 ;;
    *)
      echo "Unknown argument: $1 (supported: --threads N|auto, --dev, --stay-awake, --replay-log, --port PORT, --frontend-port PORT)" >&2
      exit 1
      ;;
  esac
done

# Validate before setup or stopping a working server (#1409).
PYTHONPATH=backend python3 -m app.thread_options

# Both modes need the frontend's node_modules (the production build below, or
# the Vite dev server with --dev). setup.sh leaves
# node_modules/.package-lock.json as its install marker; without it the build
# fails with cryptic tsc TS2688 errors about missing type packages (#775). A
# marker older than package-lock.json is just as broken -- a new dependency
# (#1236's qrcode-generator) is absent from node_modules -- so check freshness
# exactly as setup.sh does (bin/setup.sh:60), and install instead of failing:
# setup.sh is safe to re-run and only reinstalls what is out of date.
if [ ! -f frontend/node_modules/.package-lock.json ] || [ frontend/package-lock.json -nt frontend/node_modules/.package-lock.json ]; then
  echo "Frontend dependencies are missing or out of date -- running ./bin/setup.sh..."
  "$SCRIPT_DIR/setup.sh"
fi

# Keep the native Rust extension in sync after pulling Rust changes (#1039);
# --skip-if-unchanged exits immediately without invoking cargo when up to date.
if [ -x backend/.venv/bin/python ]; then
  backend/.venv/bin/python bin/build_rust.py --locked --skip-if-unchanged
fi

"$SCRIPT_DIR/stop.sh" --port "$port" --frontend-port "$frontend_port"
if [ "$stay_awake" = true ]; then
  CAFFEINATE=caffeinate
else
  CAFFEINATE=
fi
if [ "$replay_log" = true ]; then
  export MANTLE_BLOOM_REPLAY_LOG_DIR="${MANTLE_BLOOM_REPLAY_LOG_DIR:-$HOME/.mantle-bloom/replay-logs/$port}"
  echo "Replay log: $MANTLE_BLOOM_REPLAY_LOG_DIR"
fi

if [ "$dev" = true ]; then
  BACKEND_LOGS="/tmp/mantle-bloom-${port}.log"
  FRONTEND_LOGS="/tmp/mantle-bloom-frontend-${frontend_port}.log"
  api_base="http://localhost:$port"

  echo "Starting backend (uvicorn) on :$port with logs ${BACKEND_LOGS}..."
  (
    cd backend
    source .venv/bin/activate
    FRONTEND_PORT="$frontend_port" nohup ${CAFFEINATE:-} uvicorn app.main:app --host 127.0.0.1 --port "$port" > "$BACKEND_LOGS" 2>&1 &
  )

  echo "Starting frontend dev server on :$frontend_port with logs ${FRONTEND_LOGS}..."
  (
    cd frontend
    VITE_API_BASE="$api_base" nohup ${CAFFEINATE:-} npm run dev -- --port "$frontend_port" --strictPort > "$FRONTEND_LOGS" 2>&1 &
  )

  for i in $(seq 1 30); do
    backend_up=$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:$port/docs" || true)
    frontend_up=$(curl -s -o /dev/null -w "%{http_code}" "http://localhost:$frontend_port/" || true)
    if [ "$backend_up" = "200" ] && [ "$frontend_up" = "200" ]; then
      echo "Backend:  http://127.0.0.1:$port"
      echo "Frontend: http://localhost:$frontend_port  <-- open this"
      exit 0
    fi
    sleep 1
  done
  echo "Timed out waiting for the dev servers to come up -- check the logs above." >&2
  exit 1
fi

# Default: single-process app.
LOGS="/tmp/mantle-bloom-${port}.log"
echo "Building frontend (production bundle)..."
(cd frontend && VITE_API_BASE="" npm run build) > "$LOGS" 2>&1

echo "Starting mantle-bloom on :$port with logs ${LOGS}..."
(
  cd backend
  source .venv/bin/activate
  MANTLE_BLOOM_PORT="$port" MANTLE_BLOOM_NO_BROWSER=1 \
    nohup ${CAFFEINATE:-} python -m app.desktop >> "$LOGS" 2>&1 &
)

for i in $(seq 1 30); do
  if [ "$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:$port/" || true)" = "200" ]; then
    echo "mantle-bloom: http://127.0.0.1:$port  <-- open this"
    exit 0
  fi
  sleep 1
done

echo "Timed out waiting for mantle-bloom to come up -- check ${LOGS}." >&2
exit 1
