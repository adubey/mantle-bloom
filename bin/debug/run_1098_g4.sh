#!/usr/bin/env bash
# #1098, RFC 0022 gate G4: run the preregistered protocol (analysis/issue1098/README.md)
# one run at a time, resumably. A run whose JSON exists is skipped.
#
#   SEEDS=A,B OUT=~/mantle-bloom-captures/issue-1098 bin/debug/run_1098_g4.sh
#
# Order: save-compatibility pairs, then each seed's start save, 2.0 Myr arms and 0.5 Myr arms.
# Compatibility saves are read from $SAVES (default $MANTLE_BLOOM_SAVES_DIR, else ~/Documents/Mantle-Bloom Saves)
# and checked against their SHA-256 first. Set NO_WAIT=1 to skip the compute-budget wait (an
# owner override). Score afterwards with bin/debug/rfc0022_g4_score.py.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PY="$ROOT/backend/.venv/bin/python"
DRIVER="$ROOT/bin/debug/rfc0022_g4_coupled.py"
OUT="${OUT:?set OUT to the capture directory}"
SEEDS="${SEEDS:?set SEEDS to the two drawn seeds, comma-separated}"
SAVES="${SAVES:-${MANTLE_BLOOM_SAVES_DIR:-$HOME/Documents/Mantle-Bloom Saves}}"
mkdir -p "$OUT"

wait_budget() {
  [[ -n "${NO_WAIT:-}" ]] && return
  until python3 "$ROOT/bin/compute_budget.py" check --run sim --gb "$1" >/dev/null 2>&1; do sleep 120; done
}

# name, peak GB, driver args...; skipped when $OUT/<name>.json or <name>.failed exists.
run() {
  local name="$1" gb="$2"
  shift 2
  if [[ -f "$OUT/$name.json" || -f "$OUT/$name.failed" ]]; then
    echo "skip $name"
    return
  fi
  wait_budget "$gb"
  echo "$(date '+%F %T') start $name"
  # A failed run is a result (a compatibility failure, say): mark it and go on.
  if PYTHONPATH="$ROOT/backend" "$PY" "$DRIVER" "$@" --out "$OUT/$name.json.partial" >"$OUT/$name.log" 2>&1; then
    mv "$OUT/$name.json.partial" "$OUT/$name.json"
    echo "$(date '+%F %T') done $name"
  else
    touch "$OUT/$name.failed"
    echo "$(date '+%F %T') FAILED $name (see $name.log)"
  fi
}

# label, save file, SHA-256, expected peak GB. Small saves first.
COMPAT="v1-seed443034896|mantle-bloom-seed443034896-6200000y.mbworld|43ce1c41e23589eb3be2dc56ce644182bbaa382c7405b5151f5162ca137fb65d|3
v5-seed443034896|mantle-bloom-seed443034896-67400000y.bloom|519767a9e661f06b22188c3494d3c32aca22250b9137161f4a65b3b16be0ba69|3
envelope-seed374464662|mantle-bloom-seed374464662-132600000y.mbworld|0f8c50c9788684c0ce28050e42a9eb1289f5092ba7fbe3a834c1809ce6a4279c|6
v5-seed910211954|seed910211954-225.1myr.bloom|c5b1f5d832e83e63f2a90a9f9f7bff03c885e831a0c6e585e22678a718168043|6"

while IFS='|' read -r label file sha gb; do
  save="$SAVES/$file"
  got="$(shasum -a 256 "$save" | cut -d' ' -f1)"
  [[ "$got" == "$sha" ]] || { echo "checksum mismatch for $file: $got" >&2; exit 1; }
  for arm in legacy candidate; do
    run "compat-$label-$arm" "$gb" run "$save" --climate "$arm" --myr 1 --step-years 500000 --checkpoint-myr 0.5
  done
done <<<"$COMPAT"

IFS=',' read -r -a seed_list <<<"$SEEDS"
for seed in "${seed_list[@]}"; do
  start="$OUT/seed-$seed-0y.bloom"
  if [[ ! -f "$start" ]]; then
    wait_budget 3
    echo "$(date '+%F %T') generate $seed"
    PYTHONPATH="$ROOT/backend" "$PY" "$DRIVER" generate --seed "$seed" --out "$start" >"$OUT/seed-$seed-generate.log" 2>&1
  fi
  for step in 2.0 0.5; do
    years="$(python3 -c "print(int(float('$step') * 1e6))")"
    for arm in legacy candidate; do
      run "seed-$seed-$arm-$step" 4 run "$start" --climate "$arm" --myr 50 --step-years "$years" --checkpoint-myr 10
    done
  done
done

(cd "$OUT" && shasum -a 256 ./*.bloom ./*.json ./*.log > SHA256SUMS)
echo "$(date '+%F %T') all runs done"
