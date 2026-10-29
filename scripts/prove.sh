#!/bin/sh
# prove.sh -- rebuild every proof from nothing and write proofs/PROOF-LOG.txt.
#   sh scripts/prove.sh               everything, including the DreamReader run if Go and its source are here
#   DREAMREADER_SRC=/path/to/dreamreader/go sh scripts/prove.sh
# Exit status is non-zero if any step fails.  Re-run it rather than trusting the committed log.
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
cd "$HERE"
LOG=proofs/PROOF-LOG.txt
mkdir -p proofs build
: > "$LOG"
rc=0
step() { name=$1; shift; echo "### $name" | tee -a "$LOG"; if "$@" >> "$LOG" 2>&1; then echo "PASS $name" | tee -a "$LOG"; else echo "FAIL $name" | tee -a "$LOG"; rc=1; fi; echo >> "$LOG"; }

{ echo "ldexforge proof run"; echo "python: $(python3 --version 2>&1)"; echo "xmllint: $(xmllint --version 2>&1 | head -n 1)"
  echo "go: $(go version 2>/dev/null || echo absent)"; echo "commit: $(git rev-parse --short HEAD 2>/dev/null || echo none)"; echo; } >> "$LOG"

step "unit tests" python3 -m unittest discover -s tests
step "oracle agrees with the hand-written test cases" python3 -m ldexforge check-oracle
step "HIPAA preflight of reader specs and runtime" python3 -m ldexforge compliance
step "circular build (train, test, falsify, generate) for every reader" python3 -m ldexforge forge --out proofs
for l in proofs/*/*/ledger.jsonl; do step "audit ledger intact: $l" python3 -m ldexforge verify-ledger "$l"; done
for d in proofs/*/*/; do
  r=$(basename "$d")
  step "export SFT chat data for an LLM student: $r" python3 -m ldexforge export-sft --reader "$r" --corpus "${d}corpus.jsonl" --out "build/$r.sft.jsonl"
  head -n 2 "build/$r.sft.jsonl" > "${d}sft-sample.jsonl"
done
SRC=${DREAMREADER_SRC:-"$HERE/../dreamreader/go"}
if command -v go >/dev/null 2>&1 && [ -f "$SRC/dreamreader.go" ]; then
  step "serve the trained students through DreamReader and gate them over its API" env DREAMREADER_SRC="$SRC" sh scripts/prove-dreamreader.sh proofs
else
  echo "SKIP DreamReader run: needs go and dreamreader.go (set DREAMREADER_SRC; looked in $SRC)" | tee -a "$LOG"
fi
(cd proofs && find . -type f ! -name SHA256SUMS ! -name PROOF-LOG.txt | sort | xargs sha256sum > SHA256SUMS)
echo "result: $([ $rc -eq 0 ] && echo ALL PASS || echo SOME FAILED)" | tee -a "$LOG"
exit $rc
