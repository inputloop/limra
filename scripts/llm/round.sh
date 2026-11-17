#!/bin/sh
# round.sh -- one turn of the circular build for an LLM student, for any use case, reader and base.
#   sh scripts/llm/round.sh <usecase.xml> <reader> <llm-dir> <round> [options as env vars]
#
# Round 0 trains a first adapter from BASE.  Round N >= 1:
#   1. circle.py runs the current GGUF (<llm-dir>/<reader>.gguf) on a fresh dev draw and the tests,
#      and writes oracle-labelled variants of each failure plus BOUNDARY fresh boundary events;
#   2. train.py resumes the current adapter on fresh events plus every round's variants so far
#      (or, with NEW_STAGE=1, freezes the current merged model as a new base and starts a fresh
#      adapter of rank RANK on top: the way to change rank without losing what was learned);
#   3. prove-llm.sh writes the GGUF, checks it against torch, serves it through DreamReader and gates it.
#
# Env: BASE (HF dir, round 0 and NEW_STAGE), RANK (16), MINUTES (95), EXAMPLES (3000 per round,
# 6000 in round 0), LR (5e-4 in round 0, else 2e-4), PER_FAILURE (24), BOUNDARY (0), HOLDOUT (100),
# DEV (fresh dev events searched for failures, 300), FROM_ADAPTER (resume an earlier saved adapter
# instead of the current one), FORMAT (llmformat-v2; v3 adds comparison notes, v4 date notes),
# DECISION_WEIGHT (loss weight of the A/R token, 1), CTX (1600),
# TPB (tokens per batch, 4096), GC=1 for gradient checkpointing (any base: 135M at 4096 tokens
# peaks near the 14 GB memory limit without it, and was once killed there),
# THREADS (CPU threads for search and training, 4; halve it when two rounds share the machine),
# NO_GATE=1 (stop after training: a DreamReader gate must run alone, since anything else on the CPU
# makes its llama.cpp threads spin and its requests time out),
# FOCUS (fresh events on the cases the plugin marks rare, written to focus-<R>-<N>.jsonl; 0),
# SEED (training data seed; set a new one when resuming a killed round, so it sees fresh events),
# DREAMREADER_SRC.  In round 0, FROM_ADAPTER resumes a killed run from its checkpoint.  Writes <llm-dir>/round-<N>.log; the gate report goes to proofs/.
set -eu
HERE=$(cd "$(dirname "$0")/../.." && pwd)
cd "$HERE"
U=$1; R=$2; D=$3; N=$4
VPY=build/llm-venv/bin/python
RANK=${RANK:-16}; MINUTES=${MINUTES:-95}; PER_FAILURE=${PER_FAILURE:-24}; BOUNDARY=${BOUNDARY:-0}
HOLDOUT=${HOLDOUT:-100}; CTX=${CTX:-1600}; SEED=${SEED:-$((9001 + 100 * N))}; TPB=${TPB:-4096}
GCFLAG=""; [ "${GC:-0}" = 1 ] && GCFLAG="--grad-checkpoint"
THREADS=${THREADS:-4}
FMT="--format ${FORMAT:-llmformat-v2} --decision-weight ${DECISION_WEIGHT:-1}"
mkdir -p "$D"
LOG="$D/round-$N.log"
exec > "$LOG" 2>&1
echo "round $N for $R in $D: rank $RANK, $MINUTES min, boundary $BOUNDARY, base ${BASE:-(current)}"
if [ "$N" = 0 ]; then
  : "${BASE:?round 0 needs BASE=<HF checkpoint dir>}"
  RESUME=""
  if [ -n "${FROM_ADAPTER:-}" ]; then          # a killed round 0: carry on from its last checkpoint
    rm -rf "$D/adapter-$R-prev"; cp -r "$FROM_ADAPTER" "$D/adapter-$R-prev"
    RESUME="--resume-adapter $D/adapter-$R-prev"
  fi
  # shellcheck disable=SC2086
  "$VPY" scripts/llm/train.py lora --usecase "$U" --out "$D" --reader "$R" --base-model "$BASE" --rank "$RANK" $RESUME \
    --examples "${EXAMPLES:-6000}" --epochs 2 --minutes "$MINUTES" --ctx "$CTX" --tokens-per-batch "$TPB" $GCFLAG \
    $FMT --lr "${LR:-5e-4}" --seed "$SEED" --threads "$THREADS"
  echo "$BASE" > "$D/base-$R.txt"
else
  if [ -e "$D/circle-$R-$N.jsonl" ]; then     # a rerun of a killed round keeps its search (an empty
                                              # file is a search that found no failures, not a missing one)
    echo "reusing $D/circle-$R-$N.jsonl"
  else
    # the search runs on <dir>/<reader>.gguf: after a FROM_ADAPTER rollback, write that adapter's GGUF
    # first (scripts/llm/to_gguf.py), or the search looks at the wrong model
    [ -f "$D/$R.gguf" ] || { echo "no $D/$R.gguf to search with (write it with scripts/llm/to_gguf.py)"; exit 1; }
    if ! "$VPY" scripts/llm/circle.py --usecase "$U" --reader "$R" --gguf "$D/$R.gguf" --round "$N" --threads "$THREADS" \
      --dev "${DEV:-300}" --per-failure "$PER_FAILURE" --boundary "$BOUNDARY" --boundary-out "$D/boundary-$R-$N.jsonl" \
      --focus "${FOCUS:-0}" --focus-out "$D/focus-$R-$N.jsonl" \
      --out "$D/circle-$R-$N.tmp"; then
      echo "failure search failed: not training on a round with no search"; exit 1
    fi
    mv "$D/circle-$R-$N.tmp" "$D/circle-$R-$N.jsonl"
  fi
  # every round's failure variants, but only this round's boundary set: piling up boundary sets
  # (each 2:1 reject before they were balanced) taught the model to over-reject (Orbit round 6)
  EXTRA=""
  for f in "$D"/circle-"$R"-*.jsonl; do EXTRA="$EXTRA --extra-events $f"; done
  [ -s "$D/boundary-$R-$N.jsonl" ] && EXTRA="$EXTRA --extra-events $D/boundary-$R-$N.jsonl"
  [ -s "$D/focus-$R-$N.jsonl" ] && EXTRA="$EXTRA --extra-events $D/focus-$R-$N.jsonl"
  if [ "${NEW_STAGE:-0}" = 1 ]; then          # freeze what was learned, then a fresh adapter on top
    rm -rf "$D/stage$N-$R"; cp -r "$D/merged-$R" "$D/stage$N-$R"
    echo "$D/stage$N-$R" > "$D/base-$R.txt"
    RESUME=""
  else
    if [ -n "${FROM_ADAPTER:-}" ]; then        # go back to an earlier round's adapter (a regression)
      rm -rf "$D/adapter-$R-prev"; cp -r "$FROM_ADAPTER" "$D/adapter-$R-prev"
    else
      rm -rf "$D/adapter-$R-prev"; cp -r "$D/adapter-$R" "$D/adapter-$R-prev"   # the run checkpoints over adapter-$R
    fi
    RESUME="--resume-adapter $D/adapter-$R-prev"
  fi
  # shellcheck disable=SC2086
  "$VPY" scripts/llm/train.py lora --usecase "$U" --out "$D" --reader "$R" --base-model "$(cat "$D/base-$R.txt")" \
    --rank "$RANK" $RESUME $EXTRA --examples "${EXAMPLES:-3000}" --epochs 2 --minutes "$MINUTES" --ctx "$CTX" \
    --tokens-per-batch "$TPB" $GCFLAG $FMT --lr "${LR:-2e-4}" --seed "$SEED" --threads "$THREADS"
fi
if [ "${NO_GATE:-0}" = 1 ]; then              # training shares the machine; gates run alone, one at a time
  echo "round $N trained; gate skipped (NO_GATE=1): run prove-llm.sh with LLM_REPORTS=$D/reports/round-$N"
  exit 0
fi
# prove-llm.sh gates every reader with a merged model in D; keep D to one reader per directory
# reports go to <llm-dir>/reports/round-N/<reader>/; copy them to proofs/ only when they are the best
LLM_REPORTS="$D/reports/round-$N" DREAMREADER_SRC=${DREAMREADER_SRC:-../dreamreader/go} \
  sh scripts/llm/prove-llm.sh "$U" "$D" "$HOLDOUT"
echo "round $N done"
