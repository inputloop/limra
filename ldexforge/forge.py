"""The circular build: train, test, falsify, generate for what failed, retrain, until the gate passes.

    seed corpus --> fit student --> tests + dev pool + holdout --> gate?
         ^                                   |                      | yes: falsifiers, then PASS
         |                                   v                      v no
         +---- label with oracle <---- generate variants of every failure (or ask an LLM)

Held-out data never feeds the generator: only test cases and the dev pool do.  The holdout is
drawn from its own seed and only ever scored.
"""
import copy
import hashlib
import json
import os
import random
import time

from . import gates, oracle, synth, xmlio
from .student import Student


def sha(data):
    if not isinstance(data, (bytes, str)):
        data = json.dumps(data, sort_keys=True)
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- ledger
class Ledger:
    """Append-only JSONL, each entry chained to the one before by sha256 (an audit trail)."""

    def __init__(self, path, fresh=False):
        self.path = path
        if fresh and os.path.exists(path):
            os.unlink(path)
        self.prev = "0" * 64
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    self.prev = json.loads(line)["hash"]

    def append(self, entry):
        body = dict(entry, prev=self.prev)
        body["hash"] = sha(self.prev + json.dumps(body, sort_keys=True))
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(body, sort_keys=True) + "\n")
        self.prev = body["hash"]
        return body

    @staticmethod
    def verify(path):
        prev = "0" * 64
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        for n, line in enumerate(lines, 1):
            e = json.loads(line)
            h = e.pop("hash")
            if e.get("prev") != prev or sha(prev + json.dumps(e, sort_keys=True)) != h:
                return ["ledger: entry %d breaks the chain" % n]
            prev = h
        return []


# ---------------------------------------------------------------- backends
def local_backend(uc, student):
    return lambda ev: xmlio.build(uc.model, student.predict(uc.model, ev))


def evaluate(uc, reader, backend, holdout, dev=None, full_dev=False):
    """Score a backend.  Returns a result dict; never raises on a bad payload."""
    res = {"tests": [], "holdout": {"n": len(holdout), "pass": 0, "fail": []}, "dev_fail": [],
           "payload_problems": {"xsd": 0, "phi-leak": 0, "minimum-necessary": 0, "conformance": 0}}

    def run(ev, tc=None, full=True):
        want = oracle.map_event(uc, reader, ev)
        try:
            xml = backend(ev)
        except Exception as e:  # a backend that dies fails the case; it does not stop the run
            return ["backend: %s" % e], None
        if full:
            p, _ = gates.check_payload(uc, reader, ev, xml, want, tc)
        else:
            try:
                got = xmlio.parse(uc.model, xml)
            except ValueError as e:
                return ["parse: %s" % e], xml
            p = gates.phi_leak(uc, ev, xml)
            if xmlio.canon(got) != xmlio.canon(want):
                p.append("oracle: " + gates._diff(got, want))
        for x in p:
            k = x.split(":", 1)[0]
            if k in res["payload_problems"]:
                res["payload_problems"][k] += 1
        return p, xml

    for tc in uc.tests:
        if tc.expect_for(reader.id) is None:
            continue
        p, _ = run(tc.event, tc)
        res["tests"].append({"id": tc.id, "category": tc.category, "ok": not p, "problems": p})
    for ev in holdout:
        p, _ = run(ev)
        if p:
            res["holdout"]["fail"].append({"event_id": ev["event_id"], "problems": p[:3]})
        else:
            res["holdout"]["pass"] += 1
    for ev in dev or []:
        p, _ = run(ev, full=full_dev)
        if p:
            res["dev_fail"].append(ev)
    res["tests_passed"] = sum(t["ok"] for t in res["tests"])
    res["tests_total"] = len(res["tests"])
    res["holdout_rate"] = res["holdout"]["pass"] / max(1, len(holdout))
    return res


# ---------------------------------------------------------------- falsifiers
def falsifiers(uc, reader, student, corpus, holdout, result, iter0_result, ledger_path):
    """Every way the claim 'this model is LDEx-compliant for this reader' could be shown false.

    A falsifier PASSES when it tried to break the claim and could not.
    """
    out = {}
    pp = result["payload_problems"]
    out["F1-no-phi-leak"] = pp["phi-leak"] == 0
    out["F2-minimum-necessary"] = pp["minimum-necessary"] == 0 and pp["conformance"] == 0
    out["F3-schema-valid"] = pp["xsd"] == 0
    # F4: the oracle itself agrees with every hand-written expectation
    bad = []
    for tc in uc.tests:
        if tc.expect_for(reader.id) is None:
            continue
        rec = oracle.map_event(uc, reader, tc.event)
        p, _ = gates.check_payload(uc, reader, tc.event, xmlio.build(uc.model, rec), rec, tc)
        bad += p
    out["F4-oracle-matches-hand-written-tests"] = not bad
    out["F5-training-data-synthetic-only"] = not gates.synthetic_hygiene(corpus)
    out["F6-no-train-test-leakage"] = not (gates.leakage(corpus, [t.event for t in uc.tests], "test")
                                          + gates.leakage(corpus, holdout, "holdout"))
    out["F7-gates-catch-planted-defects"] = all(_planted(uc, reader).values())
    out["F8a-untrained-student-fails-gate"] = not _gate_ok(uc, iter0_result)
    out["F8b-leaky-student-is-caught"] = _leaky_caught(uc, reader, student)
    again = Student().fit(uc.model, [(e, oracle.map_event(uc, reader, e)) for e in corpus])
    out["F9-training-is-reproducible"] = sha(again.w) == sha(student.w)
    out["F10-audit-ledger-intact"] = not Ledger.verify(ledger_path)
    exam = synth.corpus(uc.gate["examSeed"], uc.gate["exam"], "EXAM")
    out["F6-no-train-test-leakage"] = out["F6-no-train-test-leakage"] and not gates.leakage(corpus, exam, "exam")
    er = evaluate(uc, reader, local_backend(uc, student), [], exam)
    exam_rate = 1 - len(er["dev_fail"]) / max(1, len(exam))
    out["F11-final-exam-on-never-seen-events"] = exam_rate >= uc.gate["examPassRate"]
    return out, exam_rate


def _planted(uc, reader):
    """F7: take a correct payload, break it five ways; each break must be caught."""
    tc = next(t for t in uc.tests if t.id == "T08")
    ev = tc.event
    good = oracle.map_event(uc, reader, ev)
    caught = {}

    def check(name, rec=None, xml=None):
        xml = xml or xmlio.build(uc.model, rec)
        p, _ = gates.check_payload(uc, reader, ev, xml, good)
        caught[name] = bool(p)

    r = copy.deepcopy(good)
    r["fields"]["Transaction/Member/Person/LastName"] = "Elderbrook " + ev["notes"]
    check("phi-in-name", r)
    r = copy.deepcopy(good)
    extra = [p for p, i in uc.model.leaves() if i["optional"] and p not in reader.permitted_optional
             and "[]" not in p] or ["Transaction/Coverage/ElectedAmount"]
    r["fields"][extra[0]] = "912-34-9999" if extra[0].endswith("SSN") else "1"
    check("extra-element", r)
    r = copy.deepcopy(good)
    r["fields"]["Transaction/Coverage/CoverageTierCode"] = "EmployeeAndPets"
    check("bad-code", r)
    r = copy.deepcopy(good)
    r["fields"]["Transaction/Coverage/PlanID"] = "ZZZ-NOT-A-PLAN"
    check("foreign-plan", r)
    r = copy.deepcopy(good)
    r["fields"]["Transaction/Member/Person/BirthDate"] = "1988-02-03"
    check("wrong-value", r)
    return caught


def _leaky_caught(uc, reader, student):
    """F8b: a student that copies free-text notes into the payload must fail the gates."""
    tc = next(t for t in uc.tests if t.id == "T08")
    rec = student.predict(uc.model, tc.event)
    if rec["root"] != "BenefitsEnrollment":
        return False
    rec = copy.deepcopy(rec)
    rec["fields"]["Transaction/Member/Person/FirstName"] += " " + tc.event["notes"]
    p, _ = gates.check_payload(uc, reader, tc.event, xmlio.build(uc.model, rec),
                               oracle.map_event(uc, reader, tc.event), tc)
    return any(x.startswith("phi-leak") for x in p)


def _gate_ok(uc, res):
    return res["tests_passed"] == res["tests_total"] and res["holdout_rate"] >= uc.gate["holdoutPassRate"]


# ---------------------------------------------------------------- the loop
def forge(uc, reader, out_dir, proposer=None, log=print, max_failures=40):
    """Run the circular build for one reader.  Returns the final summary dict."""
    g = uc.gate
    os.makedirs(out_dir, exist_ok=True)
    ledger_path = os.path.join(out_dir, "ledger.jsonl")
    ledger = Ledger(ledger_path, fresh=True)
    rng = random.Random(g["seedSeed"])
    corpus = synth.seed_corpus(g["seedSeed"], g["seedExamples"])
    dev = synth.corpus(g["devSeed"], g["devPool"], "DEV")
    holdout = synth.corpus(g["holdoutSeed"], g["holdout"], "HOLD")
    test_events = [t.event for t in uc.tests]
    proposer = proposer or (lambda ev, n, tag: synth.variants(ev, n, rng, tag))
    iter0 = None
    batch_no = 0
    for it in range(g["maxIterations"] + 1):
        t0 = time.time()
        examples = [(e, oracle.map_event(uc, reader, e)) for e in corpus]
        student = Student().fit(uc.model, examples)
        res = evaluate(uc, reader, local_backend(uc, student), holdout, dev)
        if iter0 is None:
            iter0 = res
        gate = _gate_ok(uc, res)
        entry = {"use_case": uc.id, "reader": reader.id, "iteration": it, "corpus_size": len(corpus),
                 "corpus_sha256": sha(corpus), "weights_sha256": sha(student.w),
                 "tests": "%d/%d" % (res["tests_passed"], res["tests_total"]),
                 "failing_tests": [t["id"] for t in res["tests"] if not t["ok"]],
                 "holdout_rate": round(res["holdout_rate"], 4), "dev_failures": len(res["dev_fail"]),
                 "payload_problems": res["payload_problems"], "seconds": round(time.time() - t0, 2)}
        ledger.append(entry)
        log("  iter %2d  corpus %4d  tests %s  holdout %5.1f%%  dev-fail %3d  %s" % (
            it, len(corpus), entry["tests"], 100 * res["holdout_rate"], len(res["dev_fail"]),
            ("fail: " + " ".join(entry["failing_tests"][:8])) if entry["failing_tests"] else ""))
        failing = [t for t in uc.tests if any(r["id"] == t.id and not r["ok"] for r in res["tests"])]
        fail_events = [t.event for t in failing] + res["dev_fail"]
        if not fail_events and gate:
            # stopping rule: the unchanged student must also get k fresh dev batches fully right
            streak = 0
            while streak < g["cleanDevBatches"]:
                batch_no += 1
                batch = synth.corpus(g["devSeed"] + 7919 * batch_no, g["devPool"], "DEVX%03d" % batch_no)
                dev.extend(batch)
                bf = evaluate(uc, reader, local_backend(uc, student), [], batch)["dev_fail"]
                log("    fresh dev batch %d: %d of %d wrong" % (batch_no, len(bf), len(batch)))
                ledger.append({"use_case": uc.id, "reader": reader.id, "iteration": it, "fresh_dev_batch": batch_no,
                               "wrong": len(bf), "of": len(batch), "weights_sha256": sha(student.w)})
                if bf:
                    fail_events = bf
                    break
                streak += 1
            if streak >= g["cleanDevBatches"]:
                fz, exam_rate = falsifiers(uc, reader, student, corpus, holdout, res, iter0, ledger_path)
                ok = all(fz.values())
                ledger.append({"use_case": uc.id, "reader": reader.id, "iteration": it, "falsifiers": fz,
                               "exam_rate": exam_rate, "verdict": "PASS" if ok else "FAIL",
                               "weights_sha256": sha(student.w)})
                for k, v in fz.items():
                    log("    %-40s %s" % (k, "pass" if v else "FAIL"))
                log("    final exam: %.2f%% of %d never-seen events exactly right" % (100 * exam_rate, g["exam"]))
                summary = _finish(uc, reader, out_dir, student, corpus, res, fz, it, ok, exam_rate)
                if not ok:
                    log("  a falsifier failed: the build does not pass")
                return summary
        if not fail_events:
            batch_no += 1
            more = synth.corpus(g["devSeed"] + 7919 * batch_no, g["devPool"], "DEVX%03d" % batch_no)
            dev.extend(more)
            log("  nothing left to learn from in the dev pool; drew %d more dev events" % len(more))
            continue
        # generate: variants of every failure, tests first, then dev, capped and deterministic
        new = []
        for ev in fail_events[:max_failures]:
            new.extend(proposer(ev, g["variantsPerFailure"], "G%02d" % it))
        new = [e for e in new if not gates.synthetic_hygiene([e])]
        held = gates.leakage(new, test_events + holdout, "x")
        leaked = {h.split("event ")[1].split(" ")[0] for h in held}
        corpus.extend(e for e in new if e["event_id"] not in leaked)
    summary = _finish(uc, reader, out_dir, student, corpus, res, None, it, False, None)
    log("  gave up after %d iterations" % it)
    return summary


def _finish(uc, reader, out_dir, student, corpus, res, fz, it, ok, exam_rate):
    with open(os.path.join(out_dir, "student.json"), "w", encoding="utf-8") as f:
        f.write(student.dumps())
    with open(os.path.join(out_dir, "corpus.jsonl"), "w", encoding="utf-8") as f:
        for e in corpus:
            f.write(json.dumps(e, sort_keys=True) + "\n")
    samples = os.path.join(out_dir, "samples")
    os.makedirs(samples, exist_ok=True)
    for tc in uc.tests:
        if tc.id in ("T03", "T06", "T07", "T09", "T15") and tc.expect_for(reader.id):
            with open(os.path.join(samples, "%s.xml" % tc.id), "w", encoding="utf-8") as f:
                f.write(xmlio.build(uc.model, student.predict(uc.model, tc.event)))
    summary = {"use_case": uc.id, "reader": reader.id, "verdict": "PASS" if ok else "FAIL",
               "iterations": it, "corpus_size": len(corpus), "weights_sha256": sha(student.w),
               "tests": "%d/%d" % (res["tests_passed"], res["tests_total"]),
               "holdout_rate": res["holdout_rate"], "exam_rate": exam_rate, "falsifiers": fz}
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    return summary
