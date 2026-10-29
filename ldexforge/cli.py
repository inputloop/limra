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
    if a.report:
        os.makedirs(os.path.dirname(os.path.abspath(a.report)), exist_ok=True)
        fails = {}
        for t in res["tests"]:
            if not t["ok"]:
                fails[t["id"]] = t["problems"][:3]
        with open(a.report, "w", encoding="utf-8") as f:
            json.dump({"use_case": uc.id, "reader": r.id, "model": a.model, "verdict": "PASS" if ok else "FAIL",
                       "tests": "%d/%d" % (res["tests_passed"], res["tests_total"]), "test_failures": fails,
                       "holdout_n": len(holdout), "holdout_rate": res["holdout_rate"],
                       "holdout_failures_sample": res["holdout"]["fail"][:10],
                       "payload_problems": res["payload_problems"]}, f, indent=1, sort_keys=True)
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


def cmd_install_gguf(a):
    from .dream import install_gguf
    path, digest = install_gguf(a.models, a.name, a.gguf)
    print("installed %s -> sha256:%s" % (a.name, digest))
    return 0


def cmd_compliance(a):
    from .compliance import audit
    uc = _uc(a)
    problems = audit(uc, dreamreader_host=a.host, api_key_set=bool(os.environ.get("DREAMREADER_API_KEY")))
    for p in problems:
        print(p)
    print("compliance preflight: %s" % ("PASS" if not any(p.startswith("FAIL") for p in problems) else "FAIL"))
    return 1 if any(p.startswith("FAIL") for p in problems) else 0


def cmd_batch(a):
    """Map a JSONL file of source events and write LDEx batch file(s) plus one LDEx Response."""
    from . import batch
    from .student import Student
    uc = _uc(a)
    r = uc.reader(a.reader)
    student = None
    if a.student:
        with open(a.student) as f:
            student = Student.loads(f.read())
    with open(a.events) as f:
        events = [json.loads(l) for l in f if l.strip()]
    recs = [forge.predict(uc, student, e) if student else forge.map_event(uc, r, e) for e in events]
    acc = [x for x in recs if x["root"] == uc.profile.accept_root]
    rej = [x for x in recs if x["root"] == uc.profile.reject_root]
    os.makedirs(a.out, exist_ok=True)
    files = batch.assemble(uc, acc, a.type, max_employees=None if a.no_split else r.max_employees)
    problems = []
    for i, x in enumerate(files, 1):
        problems += batch.check_file(uc, r, x)
        with open(os.path.join(a.out, "transmission-%d.xml" % i), "w", encoding="utf-8") as f:
            f.write(x)
    guid = batch._parse(uc.model, files[0])[0].findtext(uc.batch.header["guid"]) if files else "NONE"
    created = max(e.get("received_at", "") for e in events) if events else ""
    rsp, status, total = batch.response(uc, rej, guid, len(acc), created)
    with open(os.path.join(a.out, "response.xml"), "w", encoding="utf-8") as f:
        f.write(rsp)
    print("%d events: %d accepted in %d file(s), %d rejected; response status %s" % (
        total, len(acc), len(files), len(rej), status))
    for p in problems:
        print("PROBLEM " + p)
    return 1 if problems else 0


def cmd_prove_batch(a):
    from . import batchproof
    from .student import Student
    uc = _uc(a)
    rc = 0
    for r in uc.readers:
        if a.reader and r.id != a.reader:
            continue
        with open(os.path.join(a.proofs, uc.id, r.id, "student.json")) as f:
            s = Student.loads(f.read())
        out = batchproof.prove_batch(uc, r, s, os.path.join(a.proofs, uc.id, r.id, "batch"))
        print("== %s batch: %s (%d accepted, %d rejected events)" % (r.id, out["verdict"], out["accepted"], out["rejected"]))
        for k, v in out["checks"].items():
            print("    %-42s %s" % (k, "pass" if v else "FAIL"))
        for k, v in sorted(out["notes"].items()):
            print("    %s: %s" % (k, v))
        rc |= out["verdict"] != "PASS"
    return rc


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
    p = sub.add_parser("install-gguf")
    p.add_argument("--models", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("gguf")
    p.set_defaults(fn=cmd_install_gguf)
    p = sub.add_parser("eval-dream")
    p.add_argument("--reader", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--dreamreader", default="http://127.0.0.1:11435")
    p.add_argument("--holdout", type=int, default=100)
    p.add_argument("--report", help="write the scores as JSON here")
    p.set_defaults(fn=cmd_eval_dream)
    p = sub.add_parser("export-sft")
    p.add_argument("--reader", required=True)
    p.add_argument("--corpus", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_export)
    p = sub.add_parser("compliance")
    p.add_argument("--host", default="127.0.0.1", help="the address DreamReader binds to")
    p.set_defaults(fn=cmd_compliance)
    p = sub.add_parser("batch")
    p.add_argument("--reader", required=True)
    p.add_argument("--student", help="a trained student.json (default: the oracle)")
    p.add_argument("--type", default="ChangesOnly", choices=["ChangesOnly", "ActivesOnly", "FullFile"])
    p.add_argument("--no-split", action="store_true", help="ignore the partner's maxEmployees")
    p.add_argument("--out", required=True)
    p.add_argument("events", help="JSONL, one source event per line")
    p.set_defaults(fn=cmd_batch)
    p = sub.add_parser("prove-batch")
    p.add_argument("--reader")
    p.add_argument("--proofs", default="proofs")
    p.set_defaults(fn=cmd_prove_batch)
    p = sub.add_parser("verify-ledger")
    p.add_argument("ledger")
    p.set_defaults(fn=cmd_verify_ledger)
    a = ap.parse_args(argv)
    sys.exit(a.fn(a))
