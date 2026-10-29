"""A stand-in for llama.cpp's llama-server that serves a trained student, so DreamReader can run it.

DreamReader starts its engine as
    ENGINE -m BLOB --host H --port P -c CTX --jinja -np N --alias NAME --api-key KEY [...]
This accepts that command line, reads the student's weights from the GGUF blob, and answers
/health and /v1/chat/completions: the last user message is a source event (JSON); the reply is
the payload XML.  Point DreamReader at it with DREAMREADER_ENGINE (see scripts/prove-dreamreader.sh).
"""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .dream import USECASE_KEY, WEIGHTS_KEY, gguf_strings
from .spec import UseCase
from . import xmlio
from .student import Student

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_UC = os.path.join(HERE, "usecases", "vol-ci-dental", "usecase.xml")


def parse_args(argv):
    o = {}
    i = 0
    while i < len(argv):
        k = argv[i]
        if k in ("-m", "--host", "--port", "-c", "-np", "--alias", "--api-key", "-ngl"):
            o[k] = argv[i + 1]
            i += 2
        else:
            i += 1
    return o


def main(argv=None):
    o = parse_args(argv if argv is not None else sys.argv[1:])
    meta = gguf_strings(o["-m"])
    if WEIGHTS_KEY not in meta:
        sys.stderr.write("not an ldexforge student: %s has no %s\n" % (o["-m"], WEIGHTS_KEY))
        sys.exit(2)
    student = Student.loads(meta[WEIGHTS_KEY])
    uc_path = meta.get(USECASE_KEY) or os.environ.get("LDEXFORGE_USECASE") or DEFAULT_UC
    uc = UseCase(uc_path if os.path.isabs(uc_path) else os.path.join(HERE, uc_path))
    alias, key = o.get("--alias", "student"), o.get("--api-key")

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
                text = xmlio.build(uc.model, student.predict(uc.model, uc.profile, ev), uc.profile.groups)
            except (ValueError, IndexError, KeyError) as e:
                text = "error: the last user message must be one source event as JSON (%s)" % e
            self._json(200, {"object": "chat.completion", "model": alias, "created": int(time.time()),
                             "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                                          "finish_reason": "stop"}],
                             "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}})

    srv = ThreadingHTTPServer((o.get("--host", "127.0.0.1"), int(o.get("--port", "8080"))), H)
    parent = os.getppid()

    def watch():  # exit with the process that started us, as llama-server does under DreamReader
        while True:
            time.sleep(1)
            if os.getppid() != parent:
                os._exit(0)
    threading.Thread(target=watch, daemon=True).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
