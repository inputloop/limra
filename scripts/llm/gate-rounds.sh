#!/bin/sh
# gate-rounds.sh <usecase.xml> <holdout> <dir>:<round> [<dir>:<round> ...]
# Wait until every listed round (started with run-round.sh and NO_GATE=1) has ended, then gate them
# one at a time: a gate needs the whole machine, so two must not run together.  <dir> is the round
# directory, named after its reader (build/llm-v3/ACME-MUTUAL).  For each round the adapter and merged
# model are kept as adapter-<R>-round<N> and merged-<R>-round<N>, the report goes to
# <dir>/reports/round-<N>/ and the gate's output to <dir>/round-<N>-gate.log.  Prints GATES-DONE last.
#   DREAMREADER_SRC=../dreamreader/go sh scripts/llm/gate-rounds.sh usecases/ldex-bem2-vol-ci-dental/usecase.xml 100 \
#       build/llm-v3/ACME-MUTUAL:19 build/llm-v3/NORTHWIND-DENTAL:10
# A model that gets every event right at a reduced holdout must be gated again at the use case's own
# holdout before it counts as a pass.
cd "$(dirname "$0")/../.." || exit 1
U=$1; H=$2; shift 2
for x in "$@"; do
  until grep -q "^EXIT" "${x%%:*}/round-${x##*:}.log" 2>/dev/null; do sleep 30; done
done
for x in "$@"; do
  D=${x%%:*}; N=${x##*:}; R=$(basename "$D")
  rm -rf "$D/adapter-$R-round$N" "$D/merged-$R-round$N"
  cp -r "$D/adapter-$R" "$D/adapter-$R-round$N"; cp -r "$D/merged-$R" "$D/merged-$R-round$N"
  echo "== gate $R round $N $(date -u +%H:%M)"
  LLM_REPORTS=$D/reports/round-$N sh scripts/llm/prove-llm.sh "$U" "$D" "$H" > "$D/round-$N-gate.log" 2>&1
  echo "rc $?"; grep -E "tests [0-9]|verdict" "$D/round-$N-gate.log"
done
echo GATES-DONE
