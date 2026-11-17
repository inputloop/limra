"""llama-server stand-in that runs a real GGUF language model with llama.cpp (llama-cpp-python), for
DreamReader to start as its engine (DREAMREADER_ENGINE).  It accepts llama-server's command line
(-m, --host, --port, -c, --alias, --api-key, ...), answers /health and /v1/chat/completions.

The last user message is a source event (JSON).  The model writes the compact record format
(ldexforge/llmformat.py), greedily, token by token; the engine serializes that record to LDEx XML
with the schema-ordered builder.  Serializing decides nothing: a wrong value from the model is a
wrong value in the XML, and malformed model output is returned as-is so the gate counts it wrong.
With {"ldexforge_raw": true} in the request, the model's own text comes back untouched.

With LDEXFORGE_GUARD set (auto, or a student.json), every reply passes ldexforge/guard.py first: it is
released only if the reader's reference student maps the event to the same record and the model's
notes are the ones the event calls for.  Otherwise the reply is "HELD for review (...)" in place of
a payload, with the reasons in "ldexforge_guard" and, with LDEXFORGE_GUARD_LOG, one line in that file.
"""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, HERE)

from llama_cpp import Llama  # noqa: E402

from ldexforge import guard, llmformat, xmlio  # noqa: E402
from ldexforge.spec import UseCase  # noqa: E402


def args(argv):
    o, i = {}, 0
    while i < len(argv):
        if argv[i] in ("-m", "--host", "--port", "-c", "-np", "--alias", "--api-key", "-ngl", "-t", "--threads"):
            o[argv[i]] = argv[i + 1]
            i += 2
        else:
            i += 1
    return o


def main():
    o = args(sys.argv[1:])
    ctx = int(o.get("-c", "2048"))
    llm = Llama(model_path=o["-m"], n_ctx=min(ctx, 4096), n_threads=int(o.get("-t", o.get("--threads", "4"))),
                verbose=False)
    meta = llm.metadata
    if meta.get("ldexforge.format") not in llmformat.FORMATS:
        sys.stderr.write("%s is not an ldexforge LLM student (no ldexforge.format)\n" % o["-m"])
        sys.exit(2)
    uc = UseCase(os.path.join(HERE, meta["ldexforge.usecase"]))
    reader = uc.reader(meta["ldexforge.reader"])
    cb = llmformat.Codebook(uc, meta["ldexforge.format"])
    bos = [llm.token_bos()] if "tokenizer.ggml.bos_token_id" in meta else []      # Qwen2.5 has none
    # LDEXFORGE_GUARD=auto (the reader's proofs/<UC>/<READER>/student.json) or a path to a student.json:
    # an answer is released only if the reference student agrees (ldexforge/guard.py).  A guard that
    # was asked for and cannot load stops the engine: it must not serve unguarded.
    ref, hold_log = None, os.environ.get("LDEXFORGE_GUARD_LOG")
    if os.environ.get("LDEXFORGE_GUARD"):
        g = os.environ["LDEXFORGE_GUARD"]
        try:
            ref = guard.load(uc, reader.id, None if g == "auto" else g)
        except (OSError, ValueError) as e:
            sys.stderr.write("guard requested but no reference student for %s: %s\n" % (reader.id, e))
            sys.exit(2)
    lock = threading.Lock()
    key, alias = o.get("--api-key"), o.get("--alias", "llm")

    def generate(ev):
        # BOS is put in explicitly (when the model has one): a BPE model's GGUF says not to add it
        ids = bos + llm.tokenize(cb.prompt(reader, ev).encode("utf-8"), add_bos=False, special=False)
        out = []
        with lock:
            llm.reset()
            for tok in llm.generate(ids, temp=0.0, top_k=1, repeat_penalty=1.0):
                if tok == llm.token_eos() or len(ids) + len(out) >= llm.n_ctx() - 1:
                    break
                out.append(tok)
        return llm.detokenize(out).decode("utf-8", errors="replace"), len(ids), len(out)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, code, v):
            b = json.dumps(v).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            if self.path.startswith("/health"):
                return self._json(200, {"status": "ok"})
            return self._json(404, {"error": {"message": "File Not Found"}})

        def do_POST(self):
            if key and self.headers.get("Authorization") != "Bearer " + key:
                return self._json(401, {"error": {"message": "Invalid API Key", "type": "authentication_error"}})
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if not self.path.startswith("/v1/chat/completions"):
                return self._json(404, {"error": {"message": "File Not Found"}})
            msgs = [m for m in body.get("messages", []) if m.get("role") == "user"]
            try:
                ev = json.loads(msgs[-1]["content"])
            except (ValueError, IndexError, KeyError) as e:
                return self._json(400, {"error": {"message": "the last user message must be one source event as JSON (%s)" % e}})
            raw, n_in, n_out = generate(ev)
            text, rec, verdict = raw, None, None
            if ref is not None or not body.get("ldexforge_raw"):
                try:
                    rec = cb.from_text(raw)
                    xml = xmlio.build(uc.model, rec, uc.profile.groups)
                except (ValueError, KeyError) as e:
                    rec, xml = None, "unparseable model output (%s):\n%s" % (e, raw)
                if not body.get("ldexforge_raw"):
                    text = xml
            if ref is not None:                   # the guard applies to every reply, raw or not
                verdict = guard.check(uc, ref, ev, rec, cb.notes_in(raw) == cb.notes_for(ev, reader))
                if verdict["status"] == "held":
                    text = guard.held_text(ev, verdict)
                    if hold_log:
                        guard.log(hold_log, ev, verdict, alias)
            out = {"object": "chat.completion", "model": alias, "created": int(time.time()),
                   "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                                "finish_reason": "stop"}],
                   "usage": {"prompt_tokens": n_in, "completion_tokens": n_out, "total_tokens": n_in + n_out}}
            if verdict is not None:
                out["ldexforge_guard"] = verdict
            self._json(200, out)

    srv = ThreadingHTTPServer((o.get("--host", "127.0.0.1"), int(o.get("--port", "8080"))), H)
    parent = os.getppid()

    def watch():
        while True:
            time.sleep(1)
            if os.getppid() != parent:
                os._exit(0)
    threading.Thread(target=watch, daemon=True).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
