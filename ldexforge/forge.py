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

from . import gates, xmlio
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
def map_event(uc, reader, ev):
    return uc.plugin.map_event(uc, reader, ev)


def build(uc, rec):
    return xmlio.build(uc.model, rec, uc.profile.groups)


def predict(uc, student, ev):
    return student.predict(uc.model, uc.profile, ev)


def fit(uc, reader, corpus):
    return Student().fit(uc.model, uc.profile, [(e, map_event(uc, reader, e)) for e in corpus])


def local_backend(uc, student):
    return lambda ev: build(uc, predict(uc, student, ev))


def evaluate(uc, reader, backend, holdout, dev=None, full_dev=False):
    """Score a backend.  Returns a result dict; never raises on a bad payload."""
    res = {"tests": [], "holdout": {"n": len(holdout), "pass": 0, "fail": []}, "dev_fail": [],
           "payload_problems": {"xsd": 0, "phi-leak": 0, "minimum-necessary": 0, "conformance": 0}}

    def run(ev, tc=None, full=True):
        want = map_event(uc, reader, ev)
        try:
            xml = backend(ev)
        except Exception as e:  # a backend that dies fails the case; it does not stop the run
            return ["backend: %s" % e], None
        if full:
            p, _ = gates.check_payload(uc, reader, ev, xml, want, tc)
        else:
            try:
                got = xmlio.parse(uc.model, xml, uc.profile.groups)
            except ValueError as e:
                return ["parse: %s" % e], xml
            p = gates.phi_leak(uc, ev, xml, reader)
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
        rec = map_event(uc, reader, tc.event)
        p, _ = gates.check_payload(uc, reader, tc.event, build(uc, rec), rec, tc)
        bad += p
    out["F4-oracle-matches-hand-written-tests"] = not bad
    out["F5-training-data-synthetic-only"] = not gates.synthetic_hygiene(corpus)
    out["F6-no-train-test-leakage"] = not (gates.leakage(corpus, [t.event for t in uc.tests], "test")
                                          + gates.leakage(corpus, holdout, "holdout"))
    out["F7-gates-catch-planted-defects"] = all(_planted(uc, reader).values())
    out["F8a-untrained-student-fails-gate"] = not _gate_ok(uc, iter0_result)
    out["F8b-leaky-student-is-caught"] = _leaky_caught(uc, reader, student)
    again = fit(uc, reader, corpus)
    out["F9-training-is-reproducible"] = sha(again.w) == sha(student.w)
    out["F10-audit-ledger-intact"] = not Ledger.verify(ledger_path)
    exam = uc.plugin.corpus(uc.gate["examSeed"], uc.gate["exam"], "EXAM")
    out["F6-no-train-test-leakage"] = out["F6-no-train-test-leakage"] and not gates.leakage(corpus, exam, "exam")
    er = evaluate(uc, reader, local_backend(uc, student), [], exam)
    exam_rate = 1 - len(er["dev_fail"]) / max(1, len(exam))
    out["F11-final-exam-on-never-seen-events"] = exam_rate >= uc.gate["examPassRate"]
    if hasattr(uc.plugin, "reference_artifacts"):
        out["F12-schema-gate-agrees-with-standard-body-artifacts"] = _reference_ok(uc)
    return out, exam_rate


def _planted(uc, reader):
    """F7: the plugin breaks a correct payload several ways; each break must be caught."""
    ev, good, broken = uc.plugin.planted(uc, reader)
    caught = {}
    for name, rec in broken:
        p, _ = gates.check_payload(uc, reader, ev, build(uc, rec), good)
        caught[name] = bool(p)
    return caught


def _leaky_caught(uc, reader, student):
    """F8b: a student that copies a PHI-only source field into the payload must fail the gates.
    The plugin names one or more probes; the first test this reader accepts is used."""
    probes = uc.plugin.leak_probe(uc)
    probes = [probes] if isinstance(probes, tuple) else probes
    for tid, path, field in probes:
        tc = next(t for t in uc.tests if t.id == tid)
        rec = predict(uc, student, tc.event)
        if rec["root"] != uc.profile.accept_root or path not in rec["fields"]:
            continue
        rec = copy.deepcopy(rec)
        leak = tc.event[field]
        rec["fields"][path] += " " + (leak if isinstance(leak, str) else " ".join(map(str, leak)))
        p, _ = gates.check_payload(uc, reader, tc.event, build(uc, rec), map_event(uc, reader, tc.event), tc)
        return any(x.startswith("phi-leak") for x in p)
    return False


def _reference_ok(uc):
    """F12: the schema gate accepts the standard body's reference instances and rejects the
    artifacts known to be defective, so it is the real schema, enforced, not a lookalike."""
    good, bad = uc.plugin.reference_artifacts(uc)
    if not good or not bad:
        return False

    def valid(path):
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
        return not gates.schema(uc, text)
    return all(valid(p) for p in good) and not any(valid(p) for p in bad)


def _gate_ok(uc, res):
    return res["tests_passed"] == res["tests_total"] and res["holdout_rate"] >= uc.gate["holdoutPassRate"]


# ---------------------------------------------------------------- the loop
def forge(uc, reader, out_dir, proposer=None, log=print, max_failures=40):
    """Run the circular build for one reader.  Returns the final summary dict."""
    g = uc.gate
    os.makedirs(out_dir, exist_ok=True)
    ledger_path = os.path.join(out_dir, "ledger.jsonl")
    ledger = Ledger(ledger_path, fresh=True)
    rng = random.Random(g["seedSeed"] + 7)      # not the seed corpus's stream: IDs must not repeat
    corpus = uc.plugin.seed_corpus(g["seedSeed"], g["seedExamples"])
    dev = uc.plugin.corpus(g["devSeed"], g["devPool"], "DEV")
    holdout = uc.plugin.corpus(g["holdoutSeed"], g["holdout"], "HOLD")
    test_events = [t.event for t in uc.tests]
    proposer = proposer or (lambda ev, n, tag: uc.plugin.variants(ev, n, rng, tag))
    iter0 = None
    batch_no = 0
    for it in range(g["maxIterations"] + 1):
        t0 = time.time()
        student = fit(uc, reader, corpus)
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
                batch = uc.plugin.corpus(g["devSeed"] + 7919 * batch_no, g["devPool"], "DEVX%03d" % batch_no)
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
            more = uc.plugin.corpus(g["devSeed"] + 7919 * batch_no, g["devPool"], "DEVX%03d" % batch_no)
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
        if tc.expect_for(reader.id):
            with open(os.path.join(samples, "%s.xml" % tc.id), "w", encoding="utf-8") as f:
                f.write(build(uc, predict(uc, student, tc.event)))
    summary = {"use_case": uc.id, "reader": reader.id, "verdict": "PASS" if ok else "FAIL",
               "iterations": it, "corpus_size": len(corpus), "weights_sha256": sha(student.w),
               "tests": "%d/%d" % (res["tests_passed"], res["tests_total"]),
               "holdout_rate": res["holdout_rate"], "exam_rate": exam_rate, "falsifiers": fz}
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    return summary
