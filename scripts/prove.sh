#!/bin/sh
# prove.sh -- rebuild every proof from nothing and write proofs/PROOF-LOG.txt.
#   sh scripts/prove.sh               both use cases; the official one needs LIMRA's LDEx packages
#                                     under LDEX_HOME (scripts/ldex_vendor.py), the DreamReader step
#                                     needs Go and a dreamreader checkout
#   DREAMREADER_SRC=/path/to/dreamreader/go LDEX_HOME=/path/to/ldex sh scripts/prove.sh
#   LLM_PROVE=1 ... also gates the trained LLM students (scripts/llm/).  Opt-in because it needs the
#   ML venv and trained models; ORBIT-BENEFITS has a passing one (agent.md §4), the others none yet
# Exit status is non-zero if any step fails.  Re-run it rather than trusting the committed log.
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
cd "$HERE"
LOG=proofs/PROOF-LOG.txt
mkdir -p proofs build
: > "$LOG"
rc=0
step() { name=$1; shift; echo "### $name" | tee -a "$LOG"; if "$@" >> "$LOG" 2>&1; then echo "PASS $name" | tee -a "$LOG"; else echo "FAIL $name" | tee -a "$LOG"; rc=1; fi; echo >> "$LOG"; }
skip() { echo "SKIP $1" | tee -a "$LOG"; echo >> "$LOG"; }

LDEX=${LDEX_HOME:-"$HERE/vendor/ldex"}
SRC=${DREAMREADER_SRC:-"$HERE/../dreamreader/go"}
{ echo "ldexforge proof run"; echo "python: $(python3 --version 2>&1)"; echo "xmllint: $(xmllint --version 2>&1 | head -n 1)"
  echo "go: $(go version 2>/dev/null || echo absent)"; echo "commit: $(git rev-parse --short HEAD 2>/dev/null || echo none)"
  if [ -f "$LDEX/MANIFEST.sha256" ]; then echo "LDEx packages: $(ls "$LDEX" | grep -v MANIFEST | tr '\n' ' ')"
    echo "LDEx MANIFEST.sha256: $(sha256sum "$LDEX/MANIFEST.sha256" | cut -c1-64)"; else echo "LDEx packages: not unpacked"; fi
  echo; } >> "$LOG"

step "unit tests" python3 -m unittest discover -s tests
for UCX in usecases/vol-ci-dental/usecase.xml usecases/ldex-bem2-vol-ci-dental/usecase.xml usecases/ldex-eois-ci/usecase.xml; do
  if ! python3 -c 'import sys;from ldexforge.spec import UseCase;UseCase(sys.argv[1])' "$UCX" >/dev/null 2>&1; then
    skip "$UCX: cannot load it ($(python3 -c 'import sys;from ldexforge.spec import UseCase;UseCase(sys.argv[1])' "$UCX" 2>&1 | tail -n 1))"
    continue
  fi
  UCID=$(python3 -c 'import sys;from ldexforge.spec import UseCase;print(UseCase(sys.argv[1]).id)' "$UCX")
  step "$UCID: oracle agrees with the hand-written test cases" python3 -m ldexforge --usecase "$UCX" check-oracle
  step "$UCID: HIPAA preflight of reader specs and runtime" python3 -m ldexforge --usecase "$UCX" compliance
  step "$UCID: circular build (train, test, falsify, generate) for every reader" python3 -m ldexforge --usecase "$UCX" forge --out proofs
  for l in proofs/"$UCID"/*/ledger.jsonl; do step "$UCID: audit ledger intact: $l" python3 -m ldexforge verify-ledger "$l"; done
  for d in proofs/"$UCID"/*/; do
    r=$(basename "$d")
    step "$UCID: export SFT chat data for an LLM student: $r" python3 -m ldexforge --usecase "$UCX" export-sft --reader "$r" --corpus "${d}corpus.jsonl" --out "build/$UCID-$r.sft.jsonl"
    head -n 2 "build/$UCID-$r.sft.jsonl" > "${d}sft-sample.jsonl"
  done
  if grep -q '<Batch ' "$UCX"; then
    step "$UCID: batch files (merge, audit, integrity, round trip, split, response, snapshots)" python3 -m ldexforge --usecase "$UCX" prove-batch --proofs proofs
  fi
  if command -v go >/dev/null 2>&1 && [ -f "$SRC/dreamreader.go" ]; then
    step "$UCID: serve the trained students through DreamReader and gate them over its API" env DREAMREADER_SRC="$SRC" sh scripts/prove-dreamreader.sh "$UCX" proofs
    LLMDIR=${LLM_DIR:-build/llm}/$UCID
    if [ "${LLM_PROVE:-0}" != 1 ]; then
      skip "$UCID: LLM students not gated in this run (set LLM_PROVE=1; last results: proofs/$UCID/*/llm/eval.json)"
    elif [ -x build/llm-venv/bin/python ] && ls "$LLMDIR"/merged-* >/dev/null 2>&1 && \
       [ "$(python3 -c 'import sys,os;from ldexforge.spec import UseCase;u=UseCase(sys.argv[1]);print(int(any(os.path.isdir(os.path.join(sys.argv[2],"merged-"+r.id)) for r in u.readers)))' "$UCX" "$LLMDIR")" = 1 ]; then
      step "$UCID: LLM students as GGUF through DreamReader (llama.cpp), gated" env DREAMREADER_SRC="$SRC" sh scripts/llm/prove-llm.sh "$UCX" "$LLMDIR" "${LLM_HOLDOUT:-300}"
    else
      skip "$UCID: no trained LLM students for this use case in $LLMDIR (scripts/llm/train.py)"
    fi
  else
    skip "$UCID: DreamReader run needs go and dreamreader.go (set DREAMREADER_SRC; looked in $SRC)"
  fi
done
(cd proofs && find . -type f ! -name SHA256SUMS ! -name PROOF-LOG.txt | sort | xargs sha256sum > SHA256SUMS)
echo "result: $([ $rc -eq 0 ] && echo ALL PASS || echo SOME FAILED)" | tee -a "$LOG"
exit $rc
