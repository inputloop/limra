#!/bin/sh
# prove-llm.sh -- serve the trained LLM students through DreamReader and gate them like any model.
#   DREAMREADER_SRC=../dreamreader/go sh scripts/llm/prove-llm.sh <usecase.xml> <llm-dir> [holdout]
# For each reader with <llm-dir>/merged-<READER>: write a GGUF and prove llama.cpp matches torch
# (or, with only <llm-dir>/<READER>.gguf, as in models/<UC>/, take that file as it is),
# install it in a throwaway DreamReader store, start DreamReader with scripts/llm/llm_engine.py as
# its engine (real llama.cpp inference through llama-cpp-python), and run eval-dream.
# Reports land in proofs/<UC>/<READER>/llm/, or in $LLM_REPORTS/<READER>/ when set (round.sh sets it,
# so an experiment does not overwrite the published report).  Needs build/llm-venv (see agent.md).
set -eu
HERE=$(cd "$(dirname "$0")/../.." && pwd)
SRC=${DREAMREADER_SRC:-"$HERE/../dreamreader/go"}
UCX=$1; LLM=$2; N=${3:-300}
VPY="$HERE/build/llm-venv/bin/python"
T=$(mktemp -d); SRV=""
trap '[ -n "$SRV" ] && kill "$SRV" 2>/dev/null; sleep 0.5; rm -rf "$T"' EXIT INT
cd "$HERE"
(cd "$SRC" && go build -o "$HERE/build/dreamreader" dreamreader.go)
UCID=$(python3 -c 'import sys;from ldexforge.spec import UseCase;print(UseCase(sys.argv[1]).id)' "$UCX")
READERS=$(python3 -c 'import sys;from ldexforge.spec import UseCase;print(" ".join(r.id for r in UseCase(sys.argv[1]).readers))' "$UCX")
H="$T/home"; M="$H/.dreamreader/models"; mkdir -p "$M" "$T/engine"
ENG="$T/engine/llama-server"
printf '#!/bin/sh\nexec "%s" "%s/scripts/llm/llm_engine.py" "$@"\n' "$VPY" "$HERE" > "$ENG"; chmod +x "$ENG"
SLUG=$(echo "$UCID" | tr 'A-Z' 'a-z')
for r in $READERS; do
  [ -d "$LLM/merged-$r" ] || [ -f "$LLM/$r.gguf" ] || { echo "skip $r: no $LLM/merged-$r or $LLM/$r.gguf"; continue; }
  RD=${LLM_REPORTS:+$LLM_REPORTS/$r}; RD=${RD:-proofs/$UCID/$r/llm}; mkdir -p "$RD"
  if [ ! -d "$LLM/merged-$r" ]; then      # a stored GGUF (models/<UC>/): gate the file itself, no conversion
    echo "stored $LLM/$r.gguf sha256 $(sha256sum "$LLM/$r.gguf" | cut -d' ' -f1)" | tee "$RD/gguf-check.txt"
    python3 -m ldexforge install-gguf --models "$M" --name "$SLUG-llm-$(echo "$r" | tr 'A-Z' 'a-z'):v1" "$LLM/$r.gguf"
    continue
  fi
  TOK="$LLM/tokenizer.model"; [ -f "$LLM/merged-$r/tokenizer.json" ] && TOK="$LLM/merged-$r"   # pretrained base: its own BPE
  if ! "$VPY" scripts/llm/to_gguf.py --model "$LLM/merged-$r" --tokenizer "$TOK" --usecase "$UCX" \
       --reader "$r" --out "$LLM/$r.gguf" > "$T/gguf.out" 2>&1; then
    grep -v -i 'warn\|loading weights' "$T/gguf.out"; echo "GGUF check failed for $r"; exit 1
  fi
  grep -v -i 'warn\|loading weights\|n_ctx_per_seq' "$T/gguf.out" | tee "$RD/gguf-check.txt"
  python3 -m ldexforge install-gguf --models "$M" --name "$SLUG-llm-$(echo "$r" | tr 'A-Z' 'a-z'):v1" "$LLM/$r.gguf"
done
P=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')
KEY=$(python3 -c 'import secrets;print(secrets.token_hex(16))')
HOME="$H" DREAMREADER_HOME="$H/.dreamreader" DREAMREADER_ENGINE="$ENG" DREAMREADER_BACKEND=cpu \
  DREAMREADER_GITHUB_API=http://127.0.0.1:9/offline DREAMREADER_API_KEY="$KEY" DREAMREADER_CTX=4096 \
  DREAMREADER_LOAD_TIMEOUT=5m "$HERE/build/dreamreader" serve --host 127.0.0.1 --port "$P" > "$T/so" 2> "$T/se" & SRV=$!
i=0; until curl -sf "http://127.0.0.1:$P/health" >/dev/null 2>&1; do
  i=$((i+1)); [ $i -lt 100 ] || { echo "dreamreader did not start:"; cat "$T/se"; exit 1; }; sleep 0.1; done
echo "models: $(curl -s -H "Authorization: Bearer $KEY" "http://127.0.0.1:$P/v1/models" | python3 -c 'import json,sys;print(" ".join(m["id"] for m in json.load(sys.stdin)["data"]))')"
export DREAMREADER_API_KEY="$KEY"
rc=0
for r in $READERS; do
  [ -d "$LLM/merged-$r" ] || [ -f "$LLM/$r.gguf" ] || continue
  m="$SLUG-llm-$(echo "$r" | tr 'A-Z' 'a-z'):v1"
  RD=${LLM_REPORTS:+$LLM_REPORTS/$r}; RD=${RD:-proofs/$UCID/$r/llm}
  echo "== eval-dream $r via $m (holdout $N)"
  t0=$(date +%s)
  if ! python3 -m ldexforge --usecase "$UCX" eval-dream --reader "$r" --model "$m" --dreamreader "http://127.0.0.1:$P" \
       --holdout "$N" --report "$RD/eval.json" > "$T/eval" 2>&1; then rc=1; fi
  tail -n 3 "$T/eval"
  NT=$(python3 -c 'import sys;from ldexforge.spec import UseCase;print(len(UseCase(sys.argv[1]).tests))' "$UCX")
  echo "timing: $((NT + N)) events in $(( $(date +%s) - t0 )) s, one at a time, $(nproc) CPU threads" | tee "$RD/timing.txt"
done
echo "== dreamreader log"; sed 's/^\[[0-9:]*\] //' "$T/se" | sed "s#$T#T#g; s#port [0-9]*#port P#g" | head -20
exit $rc
