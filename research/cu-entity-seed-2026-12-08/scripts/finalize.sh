#!/bin/bash
# Finalize after the search stops: closure top-up, last labels/features/types pass,
# final choose, facts, outputs, and the check's draw + fresh page reads for ROUND.
# Usage: finalize.sh ROUND SEED
set -u
ROUND=${1:-1}
SEED=${2:-20261208}
W="$HOME/.bainluck/cu-entity-seed-2026-12-08"
cd "$W" || exit 1
PY="python3 -I"
step() { echo "$(date '+%H:%M:%S') == $*"; }
if pgrep -f "scripts/res[o]lve.py --rounds" >/dev/null; then echo "resolver still running; refusing"; exit 3; fi
if [ "$ROUND" = "1" ]; then
  step "last labels/features/types pass (no new searches)"
  $PY scripts/resolve.py --rounds 1 --per-round 0 --deadline 1 --stop-coverage 2 || exit 4
  step "closure top-up"; $PY scripts/closure_topup.py || exit 5
  : facts cache was refreshed with the precision fix at 23:11, nothing to delete
fi
step "final choose"; $PY scripts/resolve.py --choose-only || exit 6
step "facts"; $PY scripts/facts.py || exit 7
step "outputs"; $PY scripts/build_outputs.py || exit 8
step "draw round $ROUND seed $SEED"; $PY scripts/grade.py draw --round "$ROUND" --seed "$SEED" || exit 9
step "fresh page reads + sheets"; $PY scripts/grade.py fetch --round "$ROUND" || exit 10
step "fact checks"; $PY scripts/grade.py facts --round "$ROUND" || exit 11
step "done round $ROUND"
