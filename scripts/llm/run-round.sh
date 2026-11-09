#!/bin/sh
# run-round.sh <usecase.xml> <reader> <dir> <round> -- one round.sh round with the defaults the
# published models used, then "EXIT <rc>" as the last line of <dir>/round-<round>.log so a waiting
# script (gate-rounds.sh) can tell the round has ended.  Every setting can be overridden from the
# environment; see round.sh for what each one does.  To train two readers at once on a 4-core
# machine, start each with NO_GATE=1 THREADS=2 TPB=2048 and gate them afterwards, one at a time.
cd "$(dirname "$0")/../.." || exit 1
FORMAT=${FORMAT:-llmformat-v3} DECISION_WEIGHT=${DECISION_WEIGHT:-1} FROM_ADAPTER=${FROM_ADAPTER:-} LR=${LR:-2e-4} \
RANK=${RANK:-64} GC=1 TPB=${TPB:-4096} CTX=${CTX:-1600} MINUTES=${MINUTES:-95} EXAMPLES=${EXAMPLES:-3000} \
DEV=${DEV:-300} PER_FAILURE=${PER_FAILURE:-12} BOUNDARY=${BOUNDARY:-0} FOCUS=${FOCUS:-0} BASE=${BASE:-} \
THREADS=${THREADS:-4} NO_GATE=${NO_GATE:-0} sh scripts/llm/round.sh "$1" "$2" "$3" "$4"
echo "EXIT $?" >> "$3/round-$4.log"
