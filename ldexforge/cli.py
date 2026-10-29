"""Command line: python3 -m ldexforge <command> ..."""
import argparse
import json
import os
import sys

from . import forge, gates
from .spec import UseCase, REPO


def _uc(a):
    return UseCase(a.usecase)


def cmd_check_oracle(a):
    uc = _uc(a)
    bad = 0
    for r in uc.readers:
        for tc in uc.tests:
            if tc.expect_for(r.id) is None:
                continue
            rec = forge.map_event(uc, r, tc.event)
            p, _ = gates.check_payload(uc, r, tc.event, forge.build(uc, rec), rec, tc)
            if p:
                bad += 1
                print("FAIL %s %s: %s" % (r.id, tc.id, "; ".join(p)))
    print("oracle vs hand-written tests: %s" % ("PASS" if not bad else "%d FAIL" % bad))
    return 1 if bad else 0


def cmd_forge(a):
    uc = _uc(a)
    proposer = None
    if a.proposer_model:
        from .dream import DreamClient, llm_proposer
        proposer = llm_proposer(uc, DreamClient(a.dreamreader, os.environ.get("DREAMREADER_API_KEY")), a.proposer_model)
    rc = 0
    for r in uc.readers:
        if a.reader and r.id != a.reader:
            continue
        print("== %s / %s" % (uc.id, r.id))
        s = forge.forge(uc, r, os.path.join(a.out, uc.id, r.id), proposer=proposer)
        print("== %s: %s after %d iteration(s), corpus %d, weights %s" % (
            r.id, s["verdict"], s["iterations"], s["corpus_size"], s["weights_sha256"][:16]))
        rc |= s["verdict"] != "PASS"
    return rc


def cmd_map(a):
    """Map one event with a trained student (or the oracle) and print the XML."""
    from .student import Student
    uc = _uc(a)
    r = uc.reader(a.reader)
    ev = json.load(open(a.event)) if a.event != "-" else json.load(sys.stdin)
    if a.student:
        with open(a.student) as f:
            rec = forge.predict(uc, Student.loads(f.read()), ev)
    else:
        rec = forge.map_event(uc, r, ev)
    sys.stdout.write(forge.build(uc, rec))
    return 0


def cmd_install(a):
    from .dream import install_student
    uc = os.path.relpath(os.path.abspath(a.usecase), REPO)
    with open(a.student) as f:
        blob = install_student(a.models, a.name, f.read(), uc)
    print("installed %s -> %s" % (a.name, blob))
    return 0


def cmd_eval_dream(a):
    """Score any model served by DreamReader against the same gate."""
    from .dream import DreamClient, dream_backend, prompt_pack
    uc = _uc(a)
    r = uc.reader(a.reader)
    client = DreamClient(a.dreamreader, os.environ.get("DREAMREADER_API_KEY"))
    backend = dream_backend(client, a.model, prompt_pack(uc, r))
    holdout = uc.plugin.corpus(uc.gate["holdoutSeed"], a.holdout, "HOLD")
    res = forge.evaluate(uc, r, backend, holdout)
    for t in res["tests"]:
        print("%s %s %s" % ("PASS" if t["ok"] else "FAIL", t["id"], "; ".join(t["problems"][:2])))
    print("tests %d/%d  holdout %.1f%%  problems %s" % (res["tests_passed"], res["tests_total"],
                                                         100 * res["holdout_rate"], res["payload_problems"]))
    ok = res["tests_passed"] == res["tests_total"] and res["holdout_rate"] >= uc.gate["holdoutPassRate"] \
        and not any(res["payload_problems"].values())
    print("verdict: %s (via DreamReader model %s)" % ("PASS" if ok else "FAIL", a.model))
    return 0 if ok else 1


def cmd_export(a):
    from .dream import export_sft, prompt_pack
    uc = _uc(a)
    r = uc.reader(a.reader)
    corpus = [json.loads(l) for l in open(a.corpus)]
    n = export_sft(uc, r, corpus, a.out)
    with open(a.out + ".system.txt", "w", encoding="utf-8") as f:
        f.write(prompt_pack(uc, r))
    print("wrote %d chat examples to %s (system prompt in %s.system.txt)" % (n, a.out, a.out))
    return 0


def cmd_compliance(a):
    from .compliance import audit
    uc = _uc(a)
    problems = audit(uc, dreamreader_host=a.host, api_key_set=bool(os.environ.get("DREAMREADER_API_KEY")))
    for p in problems:
        print(p)
    print("compliance preflight: %s" % ("PASS" if not any(p.startswith("FAIL") for p in problems) else "FAIL"))
    return 1 if any(p.startswith("FAIL") for p in problems) else 0


def cmd_verify_ledger(a):
    p = forge.Ledger.verify(a.ledger)
    print("\n".join(p) or "ledger intact")
    return 1 if p else 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ldexforge", description=__doc__)
    ap.add_argument("--usecase", default="usecases/vol-ci-dental/usecase.xml")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-oracle").set_defaults(fn=cmd_check_oracle)
    p = sub.add_parser("forge")
    p.add_argument("--reader")
    p.add_argument("--out", default="proofs")
    p.add_argument("--dreamreader", default="http://127.0.0.1:11435")
    p.add_argument("--proposer-model", help="a DreamReader model that proposes new events (optional)")
    p.set_defaults(fn=cmd_forge)
    p = sub.add_parser("map")
    p.add_argument("--reader", required=True)
    p.add_argument("--student")
    p.add_argument("event")
    p.set_defaults(fn=cmd_map)
    p = sub.add_parser("install")
    p.add_argument("--models", required=True, help="DreamReader model store ($DREAMREADER_HOME/models)")
    p.add_argument("--name", required=True, help="e.g. ldex-acme:v1")
    p.add_argument("student")
    p.set_defaults(fn=cmd_install)
    p = sub.add_parser("eval-dream")
    p.add_argument("--reader", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--dreamreader", default="http://127.0.0.1:11435")
    p.add_argument("--holdout", type=int, default=100)
    p.set_defaults(fn=cmd_eval_dream)
    p = sub.add_parser("export-sft")
    p.add_argument("--reader", required=True)
    p.add_argument("--corpus", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_export)
    p = sub.add_parser("compliance")
    p.add_argument("--host", default="127.0.0.1", help="the address DreamReader binds to")
    p.set_defaults(fn=cmd_compliance)
    p = sub.add_parser("verify-ledger")
    p.add_argument("ledger")
    p.set_defaults(fn=cmd_verify_ledger)
    a = ap.parse_args(argv)
    sys.exit(a.fn(a))
