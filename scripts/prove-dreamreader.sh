#!/bin/sh
# prove-dreamreader.sh -- serve the trained students through a real DreamReader server and gate them
# over its OpenAI-compatible API.  Builds DreamReader from source (Go), installs each reader's student
# as a GGUF model in a throwaway store, names ldexforge.engine as the engine, and runs eval-dream.
#
#   DREAMREADER_SRC=../dreamreader/go sh scripts/prove-dreamreader.sh [usecase.xml] [proofs-dir]
#
# Needs: go, python3, xmllint, curl.  Never touches ~/.dreamreader: HOME points into a temp folder.
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd)
SRC=${DREAMREADER_SRC:-"$HERE/../dreamreader/go"}
UCX=${1:-usecases/vol-ci-dental/usecase.xml}
PROOFS=${2:-"$HERE/proofs"}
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
UCID=$(python3 -c 'import sys;from ldexforge.spec import UseCase;print(UseCase(sys.argv[1]).id)' "$UCX")
READERS=$(python3 -c 'import sys;from ldexforge.spec import UseCase;print(" ".join(r.id for r in UseCase(sys.argv[1]).readers))' "$UCX")
SLUG=$(echo "$UCID" | tr 'A-Z' 'a-z')
for r in $READERS; do
  python3 -m ldexforge --usecase "$UCX" install --models "$M" --name "$SLUG-$(echo "$r" | tr 'A-Z' 'a-z'):v1" \
    "$PROOFS/$UCID/$r/student.json" | sed "s#$T#T#g"
done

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

FIRST=$(echo "$READERS" | cut -d' ' -f1)
TID=$(python3 -c 'import sys;from ldexforge.spec import UseCase;u=UseCase(sys.argv[1]);print(next(t.id for t in u.tests if (t.expect_for(sys.argv[2]) or {}).get("outcome")=="Accept"))' "$UCX" "$FIRST")
echo "== one request through DreamReader: test case $TID for $FIRST"
EV=$(python3 -c 'import sys,json;from ldexforge.spec import UseCase;print(json.dumps([t.event for t in UseCase(sys.argv[1]).tests if t.id==sys.argv[2]][0]))' "$UCX" "$TID")
python3 -c 'import json,sys;print(json.dumps({"model":sys.argv[2],"messages":[{"role":"user","content":sys.argv[1]}]}))' "$EV" "$SLUG-$(echo "$FIRST" | tr 'A-Z' 'a-z'):v1" \
  | curl -s -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' -d @- "http://127.0.0.1:$P/v1/chat/completions" \
  | python3 -c 'import json,sys;print(json.load(sys.stdin)["choices"][0]["message"]["content"])'

rc=0
for r in $READERS; do
  m="$SLUG-$(echo "$r" | tr 'A-Z' 'a-z'):v1"
  echo "== eval-dream $r via $m"
  if ! python3 -m ldexforge --usecase "$UCX" eval-dream --reader "$r" --model "$m" \
       --dreamreader "http://127.0.0.1:$P" --holdout 300 > "$T/eval" 2>&1; then rc=1; fi
  tail -n 3 "$T/eval"
done
echo "== dreamreader log"; sed 's/^\[[0-9:]*\] //' "$T/se" | sed "s#$T#T#g; s#port [0-9]*#port P#g"
exit $rc
