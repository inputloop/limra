#!/bin/sh
# prove-dreamreader.sh -- serve the trained students through a real DreamReader server and gate them
# over its OpenAI-compatible API.  Builds DreamReader from source (Go), installs each student as a
# GGUF model in a throwaway store, names ldexforge.engine as the engine, and runs eval-dream.
#
#   DREAMREADER_SRC=../dreamreader/go sh scripts/prove-dreamreader.sh [proofs-dir]
#
# Needs: go, python3, xmllint.  Never touches ~/.dreamreader: HOME points into a temp folder.
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd)
SRC=${DREAMREADER_SRC:-"$HERE/../dreamreader/go"}
PROOFS=${1:-"$HERE/proofs"}
UC=VOL-CI-DENTAL
T=$(mktemp -d); SRV=""
trap '[ -n "$SRV" ] && kill "$SRV" 2>/dev/null; sleep 0.5; rm -rf "$T"' EXIT INT

[ -f "$SRC/dreamreader.go" ] || { echo "no dreamreader.go in $SRC (set DREAMREADER_SRC)"; exit 2; }
mkdir -p "$HERE/build"
(cd "$SRC" && go build -o "$HERE/build/dreamreader" dreamreader.go)
echo "dreamreader: $("$HERE/build/dreamreader" --version 2>&1 | head -n 1)"

H="$T/home"; M="$H/.dreamreader/models"; mkdir -p "$M" "$T/engine"
ENG="$T/engine/llama-server"
printf '#!/bin/sh\nPYTHONPATH="%s" exec python3 -m ldexforge.engine "$@"\n' "$HERE" > "$ENG"; chmod +x "$ENG"

cd "$HERE"
python3 -m ldexforge install --models "$M" --name ldex-acme:v1 "$PROOFS/$UC/ACME-MUTUAL/student.json"
python3 -m ldexforge install --models "$M" --name ldex-northwind:v1 "$PROOFS/$UC/NORTHWIND-DENTAL/student.json"

P=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')
KEY=$(python3 -c 'import secrets;print(secrets.token_hex(16))')
HOME="$H" DREAMREADER_HOME="$H/.dreamreader" DREAMREADER_ENGINE="$ENG" DREAMREADER_BACKEND=cpu \
  DREAMREADER_GITHUB_API=http://127.0.0.1:9/offline DREAMREADER_API_KEY="$KEY" \
  "$HERE/build/dreamreader" serve --host 127.0.0.1 --port "$P" > "$T/so" 2> "$T/se" & SRV=$!
i=0; until curl -sf "http://127.0.0.1:$P/health" >/dev/null 2>&1; do
  i=$((i+1)); [ $i -lt 100 ] || { echo "dreamreader did not start:"; cat "$T/se"; exit 1; }; sleep 0.1; done
echo "health: $(curl -s "http://127.0.0.1:$P/health")"
echo "models: $(curl -s -H "Authorization: Bearer $KEY" "http://127.0.0.1:$P/v1/models" | python3 -c 'import json,sys;print(" ".join(m["id"] for m in json.load(sys.stdin)["data"]))')"
export DREAMREADER_API_KEY="$KEY"

echo "== one request through DreamReader (test case T06, critical illness over guaranteed issue)"
EV=$(python3 -c 'from ldexforge.spec import UseCase;import json;print(json.dumps([t.event for t in UseCase("usecases/vol-ci-dental/usecase.xml").tests if t.id=="T06"][0]))')
python3 -c 'import json,sys;print(json.dumps({"model":"ldex-acme:v1","messages":[{"role":"user","content":sys.argv[1]}]}))' "$EV" \
  | curl -s -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' -d @- "http://127.0.0.1:$P/v1/chat/completions" \
  | python3 -c 'import json,sys;print(json.load(sys.stdin)["choices"][0]["message"]["content"])'

rc=0
for pair in ACME-MUTUAL:ldex-acme:v1 NORTHWIND-DENTAL:ldex-northwind:v1; do
  r=${pair%%:*}; m=${pair#*:}
  echo "== eval-dream $r via $m"
  python3 -m ldexforge eval-dream --reader "$r" --model "$m" --dreamreader "http://127.0.0.1:$P" --holdout 300 | tail -n 3 || rc=1
done
echo "== dreamreader log"; sed 's/^\[[0-9:]*\] //' "$T/se" | sed "s#$T#T#g; s#port [0-9]*#port P#g"
exit $rc
