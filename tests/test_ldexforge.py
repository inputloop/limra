"""Unit tests: python3 -m unittest discover -s tests"""
import copy
import json
import os
import random
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from ldexforge import compliance, dream, forge, gates, oracle, synth, xmlio  # noqa: E402
from ldexforge.spec import UseCase  # noqa: E402
from ldexforge.student import Student, learn_decision_list, apply_list  # noqa: E402

UC = UseCase(os.path.join(HERE, "usecases/vol-ci-dental/usecase.xml"))
ACME = UC.reader("ACME-MUTUAL")
NWD = UC.reader("NORTHWIND-DENTAL")


def tc(i):
    return next(t for t in UC.tests if t.id == i)


class ModelAndOracle(unittest.TestCase):
    def test_model_order_and_codes_come_from_xsd(self):
        leaves = [p for p, _ in UC.model.leaves()]
        self.assertEqual(leaves[0], "Header/TransmissionID")
        self.assertLess(leaves.index("Transaction/Coverage/PlanID"), leaves.index("Transaction/Coverage/EffectiveDate"))
        self.assertIn("PendingEOI", UC.model.enum_for("Transaction/Coverage/CoverageStatusCode"))

    def test_oracle_matches_every_hand_written_expectation(self):
        for r in UC.readers:
            for t in UC.tests:
                if t.expect_for(r.id) is None:
                    continue
                rec = oracle.map_event(UC, r, t.event)
                p, _ = gates.check_payload(UC, r, t.event, xmlio.build(UC.model, rec), rec, t)
                self.assertEqual(p, [], "%s %s" % (r.id, t.id))

    def test_xml_round_trip(self):
        rec = oracle.map_event(UC, ACME, tc("T03").event)
        self.assertEqual(xmlio.canon(xmlio.parse(UC.model, xmlio.build(UC.model, rec))), xmlio.canon(rec))


class Gates(unittest.TestCase):
    def test_phi_leak_is_caught_and_tags_are_not_mistaken_for_it(self):
        ev = tc("T08").event
        rec = oracle.map_event(UC, ACME, ev)
        self.assertEqual(gates.phi_leak(UC, ev, xmlio.build(UC.model, rec)), [])  # "Coverage" tag is not a leak
        rec["fields"]["Transaction/Member/Person/LastName"] += " diabetic"
        self.assertTrue(gates.phi_leak(UC, ev, xmlio.build(UC.model, rec)))

    def test_minimum_necessary_blocks_ssn_for_northwind(self):
        rec = oracle.map_event(UC, NWD, tc("T01").event)
        rec["fields"]["Transaction/Member/Person/SSN"] = "912-34-0001"
        self.assertTrue(any("minimum-necessary" in p for p in gates.conformance(UC, NWD, rec)))

    def test_hygiene_refuses_real_looking_people(self):
        ev = copy.deepcopy(tc("T01").event)
        self.assertEqual(gates.synthetic_hygiene([ev]), [])
        ev["ssn"] = "123-45-6789"
        ev["first"] = "John"
        self.assertEqual(len(gates.synthetic_hygiene([ev])), 2)

    def test_variants_keep_the_property_and_change_the_person(self):
        rng = random.Random(1)
        for t in UC.tests:
            for v in synth.variants(t.event, 3, rng, "V"):
                self.assertEqual(oracle.reject_reason(UC, ACME, v), oracle.reject_reason(UC, ACME, t.event), t.id)
                self.assertFalse(gates.leakage([v], [t.event], "t"))

    def test_ledger_detects_tampering(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "l.jsonl")
            led = forge.Ledger(p)
            led.append({"a": 1})
            led.append({"a": 2})
            self.assertEqual(forge.Ledger.verify(p), [])
            with open(p) as f:
                lines = f.read().splitlines()
            lines[0] = lines[0].replace('"a": 1', '"a": 9')
            with open(p, "w") as f:
                f.write("\n".join(lines) + "\n")
            self.assertTrue(forge.Ledger.verify(p))


class Learner(unittest.TestCase):
    def test_decision_list_recovers_precedence(self):
        rows, labels = [], []
        rng = random.Random(3)
        for _ in range(400):
            a, b = rng.random() < 0.3, rng.random() < 0.3
            rows.append({"a": a, "b": b, "noise": rng.random() < 0.5})
            labels.append("A" if a else "B" if b else "ok")      # A outranks B
        dl = learn_decision_list(rows, labels, default="ok")
        for a in (True, False):
            for b in (True, False):
                want = "A" if a else "B" if b else "ok"
                self.assertEqual(apply_list(dl, {"a": a, "b": b, "noise": False}), want)

    def test_seed_student_fails_and_full_student_passes(self):
        seed = synth.seed_corpus(3303, 6)
        s0 = Student().fit(UC.model, [(e, oracle.map_event(UC, ACME, e)) for e in seed])
        self.assertNotEqual(xmlio.canon(s0.predict(UC.model, tc("T06").event)),
                            xmlio.canon(oracle.map_event(UC, ACME, tc("T06").event)))
        big = synth.corpus(11, 900, "U")
        s1 = Student().fit(UC.model, [(e, oracle.map_event(UC, ACME, e)) for e in big])
        for i in ("T05", "T06", "T09", "T15"):
            self.assertEqual(xmlio.canon(s1.predict(UC.model, tc(i).event)),
                             xmlio.canon(oracle.map_event(UC, ACME, tc(i).event)), i)
        self.assertEqual(Student.loads(s1.dumps()).w, s1.w)


class Dream(unittest.TestCase):
    def test_gguf_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = dream.install_student(d, "ldex-test:v1", '{"x": 1}')
            meta = dream.gguf_strings(path)
            self.assertEqual(meta[dream.WEIGHTS_KEY], '{"x": 1}')
            self.assertEqual(meta["general.architecture"], "ldexstudent")
            self.assertTrue(os.path.exists(os.path.join(d, "manifests/registry.ollama.ai/library/ldex-test/v1")))

    def test_prompt_pack_carries_reader_rules(self):
        p = dream.prompt_pack(UC, NWD)
        self.assertIn("childAgeLimit 25", p)
        self.assertIn("NWD-PPO-GOLD", p)
        self.assertNotIn("Transaction/Member/Person/SSN.", p.split("Optional elements allowed:")[1].split("\n")[0])

    def test_llm_proposer_takes_good_answers_and_falls_back(self):
        answers = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                b = json.dumps({"choices": [{"message": {"content": answers.pop(0)}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            client = dream.DreamClient("http://127.0.0.1:%d" % srv.server_port)
            prop = dream.llm_proposer(UC, client, "any")
            good = dict(tc("T01").event, first="Wren", emp_id="E777777")
            answers += ["```json\n" + json.dumps([good, {"bogus_field": 1}]) + "\n```", "not json"]
            got = prop(tc("T01").event, 3, "G00")
            self.assertEqual(len(got), 3)
            self.assertEqual(got[0]["first"], "Wren")           # the model's usable answer is kept
            got = prop(tc("T01").event, 2, "G01")             # garbage: all from the fallback
            self.assertEqual(len(got), 2)
        finally:
            srv.shutdown()
            srv.server_close()


class Compliance(unittest.TestCase):
    def test_preflight_passes_as_shipped(self):
        self.assertFalse([p for p in compliance.audit(UC) if p.startswith("FAIL")])

    def test_preflight_fails_open_bind_without_key_and_missing_baa(self):
        self.assertTrue([p for p in compliance.audit(UC, "0.0.0.0", False) if p.startswith("FAIL")])
        r = copy.deepcopy(ACME)
        r.hipaa = dict(r.hipaa, baaRef="")
        uc = copy.copy(UC)
        uc.readers = [r]
        self.assertTrue([p for p in compliance.audit(uc) if "business associate" in p and p.startswith("FAIL")])


if __name__ == "__main__":
    unittest.main()
