#!/bin/bash
# Round 2 finish: last labels/features/types pass, closure top-up for the new event roots,
# final choose, facts, outputs into out/deliver_r2, then the round 2 draw (round 1's links
# excluded) and fresh page reads under their own cache tag.
set -u
W="$HOME/.bainluck/cu-entity-seed-2026-12-08"
cd "$W" || exit 1
PY="python3 -I"
S=scripts_r2
step() { echo "$(date '+%H:%M:%S') == $*"; }
if pgrep -f "scripts_r2/res[o]lve.py --rounds" >/dev/null; then echo "resolver still running; refusing"; exit 3; fi
step "last labels/features/types pass"; $PY $S/resolve.py --rounds 1 --per-round 0 --deadline 1 --stop-coverage 2 || exit 4
step "closure top-up (round 1 roots, then round 2 event roots)"; $PY $S/closure_topup.py || exit 5; $PY $S/closure_topup.py r2 || exit 5
step "final choose"; $PY $S/resolve.py --choose-only || exit 6
step "facts"; $PY $S/facts.py || exit 7
step "outputs"; $PY $S/build_outputs.py "$W/out/deliver_r2" || exit 8
step "draw round 2"; $PY $S/grade.py draw --round 2 --seed 20261209 || exit 9
step "fresh page reads + sheets"; CU_GRADE_TAG=grade_r2 $PY $S/grade.py fetch --round 2 || exit 10
step "fact checks"; CU_GRADE_TAG=grade_r2 $PY $S/grade.py facts --round 2 || exit 11
step "done round 2"
