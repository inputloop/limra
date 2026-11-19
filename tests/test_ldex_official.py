"""Tests for the official LDEx use case.  Skipped when LIMRA's packages are not unpacked
(scripts/ldex_vendor.py); LIMRA's license does not allow shipping them in this repository."""
import copy
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from ldexforge import forge, gates, xmlio  # noqa: E402
from ldexforge.spec import UseCase, ldex_home  # noqa: E402

UCX = os.path.join(HERE, "usecases/ldex-bem2-vol-ci-dental/usecase.xml")
HAVE = os.path.isdir(os.path.join(ldex_home(), "LDExBenefitsEnrollmentManagement_2.0.2024.09.13"))


@unittest.skipUnless(HAVE, "LDEx packages not unpacked under LDEX_HOME")
class Official(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.uc = UseCase(UCX)
        cls.acme = cls.uc.reader("ACME-MUTUAL")
        cls.nwd = cls.uc.reader("NORTHWIND-DENTAL")
        cls.t = {x.id: x for x in cls.uc.tests}

    def test_model_is_the_official_schema(self):
        s = self.uc.model.schema_of("Transmission")
        self.assertEqual(s.namespace, "https://ldex.limra.com/schemas/LDExBEM")
        self.assertEqual(s.version, "2.0.2024.09.13")
        self.assertFalse(s.qualified)
        self.assertIn("TransmissionResponse", self.uc.model.roots)

    def test_readers_come_from_bcm(self):
        self.assertEqual(self.acme.plans["ACM-CI-STD27"]["gi"], 20000)
        self.assertEqual(self.acme.plans["ACM-CI-STD27"]["questions"], ["HQ-CANCER-10Y", "HQ-HEART"])
        self.assertEqual(self.nwd.plans["NWD-PPO-GOLD"]["max_child_age"], 24)
        self.assertEqual(self.nwd.withhold, ["Employer[]/Employee[]/EmployeeSocialSecurityNumber"])

    def test_oracle_matches_hand_written_tests_and_official_xsds(self):
        for r in self.uc.readers:
            for tc in self.uc.tests:
                if tc.expect_for(r.id) is None:
                    continue
                rec = forge.map_event(self.uc, r, tc.event)
                p, _ = gates.check_payload(self.uc, r, tc.event, forge.build(self.uc, rec), rec, tc)
                self.assertEqual(p, [], "%s %s" % (r.id, tc.id))

    def test_round_trip_with_groups_and_singletons(self):
        rec = forge.map_event(self.uc, self.acme, self.t["T03"].event)
        xml = forge.build(self.uc, rec)
        self.assertTrue(xml.splitlines()[1].startswith("<bem:Transmission"))
        self.assertIn("<Employer>", xml)       # unqualified children
        back = xmlio.parse(self.uc.model, xml, self.uc.profile.groups)
        self.assertEqual(xmlio.canon(back), xmlio.canon(rec))

    def test_minimum_necessary_for_health_answers(self):
        rec = forge.map_event(self.uc, self.acme, self.t["T07"].event)
        qs = [q["QuestionIdentifier"] for q in rec["groups"]["Employer[]/Employee[]/Coverage[]/CoverageQuestionAnswer[]"]]
        self.assertEqual(qs, ["HQ-CANCER-10Y", "HQ-HEART"])        # HQ-STROKE was not configured
        bad = copy.deepcopy(rec)
        bad["groups"]["Employer[]/Employee[]/Coverage[]/CoverageQuestionAnswer[]"].append(
            {"CoverageQuestionAnswerID": "QA-X", "QuestionIdentifier": "HQ-STROKE", "AnswerIndicator": "true",
             "AnswerPartyID": "E100007"})
        self.assertTrue(any("minimum-necessary" in p for p in gates.conformance(self.uc, self.acme, bad)))

    def test_focus_events_sit_on_the_rare_cases(self):
        """focus_events (LLM training only): synthetic, deterministic, about half accepted at each
        date limit, two-reason events rejected for the reason checked first, and health answers that
        mix asked and unasked questions; Northwind, with no questions configured, gets no health kind."""
        from collections import Counter
        p = self.uc.plugin
        for r in (self.acme, self.nwd):
            evs = p.focus_events(self.uc, r, 7, 200, "FZ")
            self.assertEqual(evs, p.focus_events(self.uc, r, 7, 200, "FZ"))
            self.assertEqual(gates.synthetic_hygiene(evs), [])
            kinds = [k for k in p.FOCUS_KINDS if k != "health" or any(x["questions"] for x in r.plans.values())]
            lab = Counter()
            for i, ev in enumerate(evs):
                m = forge.map_event(self.uc, r, ev)
                lab[(kinds[i % len(kinds)], m["fields"].get(p.R + "MessageText", "accept"))] += 1
            for kind, reason in (("child_age", "DependentOverAge"), ("hire", "EffectiveBeforeHire")):
                n = sum(v for (k, _), v in lab.items() if k == kind)
                self.assertTrue(0.25 < lab[(kind, reason)] / n < 0.75, (kind, lab))
            self.assertEqual(lab[("two_reasons", "accept")], 0)
            self.assertGreater(lab[("two_reasons", "TierDependentMismatch")], 0)
            self.assertEqual("health" in kinds, r is self.acme)
            n = sum(v for (k, _), v in lab.items() if k == "tier")
            self.assertTrue(0.3 < lab[("tier", "TierDependentMismatch")] / n < 0.7, lab)
            self.assertEqual(sum(v for (k, x), v in lab.items() if k == "ids" and x != "accept"), 0)
            ids = [ev for i, ev in enumerate(evs) if kinds[i % len(kinds)] == "ids"]
            self.assertTrue(all(d["id"].startswith("D-") and c["id"] == d["id"]
                                for ev in ids for d, c in zip(ev["dependents"], ev["covered"][1:])))
        evs = p.focus_events(self.uc, self.acme, 7, 200, "FZ")[3::6]
        asked = [sum(a["q"] in self.acme.plan_for(e["plan"])[1]["questions"] for a in e["health_answers"]) for e in evs]
        self.assertTrue(any(n < len(e["health_answers"]) for n, e in zip(asked, evs)))

    def test_v6_decision_steps(self):
        """llmformat-v6 targets carry the oracle's walk through its rules, ending at the first check
        that fails; the failing check is the reject reason; the prompt is v5's and has no steps."""
        from ldexforge import llmformat
        plugin = self.uc.plugin
        v5, v6 = llmformat.Codebook(self.uc, "llmformat-v5"), llmformat.Codebook(self.uc, "llmformat-v6")
        seen = set()
        evs = plugin.corpus(8, 400, "S")
        for r in self.uc.readers:
            for ev in evs + plugin.focus_events(self.uc, r, 3, 200, "Q"):
                steps = plugin.decision_steps(self.uc, r, ev)
                reason = plugin.reject_reason(self.uc, r, ev)
                self.assertEqual([s.split(" ")[0] for s in steps], ["#%d" % i for i in range(1, len(steps) + 1)])
                for s in steps[:-1]:
                    self.assertTrue(s.endswith(" ok"), s)
                if reason:
                    self.assertTrue(steps[-1].endswith(" " + reason), steps)
                    seen.add(reason)
                else:
                    self.assertEqual(len(steps), 7)
                    self.assertTrue(steps[-1].startswith("#7 answers ") and steps[-1].endswith(" ok"))
                tier = next((s for s in steps if s.startswith("#5 ")), None)
                if tier and ev.get("tier") in plugin.TIER_NEEDS:
                    need, has = tier.split(" needs ")[1].split(" has ")
                    has = " ".join(has.split(" ")[:4])
                    fits = need.replace("1+", has.split(" ")[3] if has.split(" ")[3] != "0" else "1+") == has
                    self.assertEqual(fits, " mismatch" not in tier, tier)
                kids = next((s for s in steps if s.startswith("#6 ")), None)
                if kids:
                    self.assertEqual(">" in kids, kids.endswith("DependentOverAge"), kids)
                rec = forge.map_event(self.uc, r, ev)
                text = v6.to_text(rec, ev, r)
                self.assertEqual([l for l in text.split("\n") if l not in steps], v5.to_text(rec, ev).split("\n"))
                self.assertEqual(v6.prompt(r, ev), v5.prompt(r, ev))
                self.assertFalse(any(s in v6.prompt(r, ev) for s in steps))
        self.assertEqual(seen, set(plugin.REMARK) | {"MissingRequired"})
        with self.assertRaises(ValueError):
            v6.to_text(rec, ev)

    def test_v7_steps_are_the_only_notes(self):
        """llmformat-v7: no v3/v4 notes; the steps show the values they compare; the prompt adds the
        plan's guaranteed-issue amount and nothing from the steps; the record still round-trips."""
        from ldexforge import llmformat
        plugin = self.uc.plugin
        v5, v7 = llmformat.Codebook(self.uc, "llmformat-v5"), llmformat.Codebook(self.uc, "llmformat-v7")
        kinds = set()
        for r in self.uc.readers:
            for ev in plugin.corpus(8, 400, "S") + plugin.focus_events(self.uc, r, 3, 200, "Q"):
                rec = forge.map_event(self.uc, r, ev)
                text = v7.to_text(rec, ev, r)
                notes = [l for l in text.split("\n") if l.startswith("#")]
                self.assertEqual(notes, plugin.decision_steps(self.uc, r, ev, True))
                self.assertEqual(xmlio.canon(v7.from_text(text)), xmlio.canon(rec))
                self.assertLess(len(text), len(v5.to_text(rec, ev)) + 400)
                p = v7.prompt(r, ev)
                self.assertFalse(any(n in p for n in notes))
                plan = r.plan_for(ev.get("plan"))[1]
                self.assertEqual("guaranteed issue" in p, plan is not None)
                reason = plugin.reject_reason(self.uc, r, ev)
                self.assertEqual(notes[-1].endswith(" " + reason) if reason else notes[-1].startswith("#8 answers "), True)
                for n in notes:
                    if n.startswith("#4 eff ") and ev.get("hire_date"):
                        self.assertEqual(" < " in n, n.endswith("EffectiveBeforeHire"))
                    if n.startswith("#8 answers "):
                        qa = [k for k in rec["groups"] if k.endswith("CoverageQuestionAnswer[]")]
                        sent = [i["QuestionIdentifier"] for k in qa for i in rec["groups"][k]]
                        words = n.split(" ")[2:-1]
                        kept = [(words[i - 1], words[i + 1]) for i, w in enumerate(words) if w == "kept"]
                        self.assertEqual([q for q, _ in kept], sent, n)
                        ind = [i["AnswerIndicator"] for k in qa for i in rec["groups"][k]]
                        self.assertEqual([{"yes": "true", "no": "false"}[v] for _, v in kept], ind, n)
                        self.assertEqual(words.count("kept") + words.count("dropped"),
                                         len(ev.get("health_answers") or []), n)
                        for i, w in enumerate(words):        # a dropped answer's value is never written
                            if w == "dropped" and i + 1 < len(words):
                                self.assertNotIn(words[i + 1], ("yes", "no"), n)
                        kinds.add("dropped" if "dropped" in words else "answers")
                    if n.startswith("#7 amount "):
                        kinds.add(n.split(" ")[-2] if "pended" not in n else "pended")
                        f = rec["fields"]
                        self.assertEqual("pended" in n, any(k.endswith("ElectedBenefitAmount") for k in f), n)
                        if "pended" in n:
                            self.assertIn("benefit %s elected %s" % (
                                next(v for k, v in f.items() if k.endswith("/BenefitAmount")),
                                next(v for k, v in f.items() if k.endswith("ElectedBenefitAmount"))), n)
        self.assertTrue({"pended", "full", "none", "dropped", "answers"} <= kinds, kinds)

    def test_v5_prompt_context(self):
        """llmformat-v5 adds reader facts after the event in the prompt (from the event and the BCM
        only); earlier formats' prompts are unchanged, and the target is v4's."""
        from ldexforge import llmformat
        ev = next(e for e in self.uc.plugin.corpus(5, 300, "S") if len(e["dependents"]) > 1)
        v4, v5 = llmformat.Codebook(self.uc, "llmformat-v4"), llmformat.Codebook(self.uc, "llmformat-v5")
        self.assertEqual(v4.prompt(self.nwd, ev), llmformat.prompt(self.nwd.id, ev))
        p = v5.prompt(self.nwd, ev)
        self.assertTrue(p.startswith(llmformat.prompt(self.nwd.id, ev)[:-3]) and p.endswith("\n=>\n"))
        ctx = self.uc.plugin.prompt_context(self.uc, self.nwd, ev)
        self.assertEqual(len(ctx), 1 + len(ev["dependents"]))
        if self.nwd.plan_for(ev["plan"])[1]:
            self.assertIn("children to age 24", ctx[0])
        self.assertTrue(any(" spouse " in c or " child " in c for c in ctx[1:]))
        rec = forge.map_event(self.uc, self.nwd, ev)
        self.assertEqual(v5.to_text(rec, ev), v4.to_text(rec, ev))
        acme_ci = next(e for e in self.uc.plugin.corpus(6, 300, "S") if e["plan"] == "CI-STD")
        self.assertIn("asks HQ-CANCER-10Y HQ-HEART", self.uc.plugin.prompt_context(self.uc, self.acme, acme_ci)[0])

    def test_rejection_is_an_rsp_document(self):
        rec = forge.map_event(self.uc, self.nwd, self.t["T05"].event)
        self.assertEqual(rec["root"], "TransmissionResponse")
        self.assertEqual(self.uc.profile.label(rec), "UnsupportedProduct")
        self.assertEqual(gates.schema(self.uc, forge.build(self.uc, rec)), [])

    def test_schema_gate_agrees_with_limra_artifacts(self):
        self.assertTrue(forge._reference_ok(self.uc))


if __name__ == "__main__":
    unittest.main()


UCE = os.path.join(HERE, "usecases/ldex-eois-ci/usecase.xml")


@unittest.skipUnless(HAVE, "LDEx packages not unpacked under LDEX_HOME")
class Batching(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.uc = UseCase(UCX)
        cls.r = cls.uc.reader("ACME-MUTUAL")

    def records(self, n=30):
        day1, day2 = self.uc.plugin.batch_events(77, n)
        recs = [forge.map_event(self.uc, self.r, e) for e in day1]
        return [x for x in recs if x["root"] == "Transmission"], [x for x in recs if x["root"] != "Transmission"], day2

    def test_one_valid_file_with_correct_audit(self):
        from ldexforge import batch
        acc, _, _ = self.records()
        files = batch.assemble(self.uc, acc, "ChangesOnly", created="2026-12-15T00:00:00Z")
        self.assertEqual(len(files), 1)
        self.assertEqual(batch.check_file(self.uc, self.r, files[0]), [])
        self.assertIn("<CoverageRecordQuantity>%d</CoverageRecordQuantity>" % len(acc), files[0])

    def test_round_trip_and_split(self):
        from ldexforge import batch
        acc, _, _ = self.records()
        whole = batch.assemble(self.uc, acc, created="2026-12-15T00:00:00Z")[0]
        for rec in acc:
            cid = rec["fields"]["Employer[]/Employee[]/Coverage[]/CoverageID"]
            got = batch.extract(self.uc, whole, cid)
            self.assertEqual(self.uc.plugin.coverage_view(self.uc, got), self.uc.plugin.coverage_view(self.uc, rec))
        parts = batch.assemble(self.uc, acc, created="2026-12-15T00:00:00Z", max_employees=5)
        self.assertGreater(len(parts), 1)
        for p in parts:
            self.assertEqual(batch.check_file(self.uc, self.r, p), [])

    def test_broken_file_is_caught(self):
        from ldexforge import batch
        acc, _, _ = self.records()
        whole = batch.assemble(self.uc, acc, created="2026-12-15T00:00:00Z")[0]
        self.assertTrue(batch.check_file(self.uc, self.r, whole.replace("<CoverageEventID>", "<CoverageEventID>X", 1)))

    def test_snapshots_report_terminations_once(self):
        from ldexforge import batch
        acc, _, day2 = self.records(60)
        book = batch.EnrollmentBook(self.uc)
        book.apply(acc)
        book.apply([forge.map_event(self.uc, self.r, e) for e in day2 if forge.map_event(self.uc, self.r, e)["root"] == "Transmission"])
        first = book.snapshot("FullFile")
        second = book.snapshot("FullFile")
        term = "Employer[]/Employee[]/Coverage[]/CoverageTerminationDate"
        self.assertTrue(any(term in r["fields"] for r in first))
        self.assertFalse(any(term in r["fields"] for r in second))
        self.assertFalse(any(term in r["fields"] for r in book.snapshot("ActivesOnly")))


@unittest.skipUnless(HAVE, "LDEx packages not unpacked under LDEX_HOME")
class EOIStatus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.uc = UseCase(UCE)
        cls.t = {x.id: x for x in cls.uc.tests}

    def test_oracle_matches_hand_written_tests(self):
        for r in self.uc.readers:
            for tc in self.uc.tests:
                if tc.expect_for(r.id) is None:
                    continue
                rec = forge.map_event(self.uc, r, tc.event)
                p, _ = gates.check_payload(self.uc, r, tc.event, forge.build(self.uc, rec), rec, tc)
                self.assertEqual(p, [], "%s %s" % (r.id, tc.id))

    def test_rejections_use_limra_error_codes(self):
        rec = forge.map_event(self.uc, self.uc.reader("ORBIT-BENEFITS"), self.t["E14"].event)
        self.assertEqual(rec["fields"]["TransactionDetail[]/TransactionRemark[]/MessageTypeCode"], "InvalidBenefitAmount")
        codes = self.uc.model.enums["BusinessErrorCategory"]
        from ldexforge.usecases.ldex_eois import REMARK
        self.assertTrue(all(m in codes for _, _, m in REMARK.values()))

    def test_beacon_gets_no_names_or_ssn(self):
        rec = forge.map_event(self.uc, self.uc.reader("BEACON-HR"), self.t["E18"].event)
        self.assertNotIn("Employer[]/Employee[]/EmployeeSocialSecurityNumber", rec["fields"])
        self.assertNotIn("Employer[]/Employee[]/EmployeeName/LastName", rec["fields"])

    def test_schema_gate_agrees_with_limra_artifacts(self):
        self.assertTrue(forge._reference_ok(self.uc))


@unittest.skipUnless(HAVE, "LDEx packages not unpacked under LDEX_HOME")
class EOISSteps(unittest.TestCase):
    @unittest.skipUnless(HAVE, "LDEx packages not unpacked under LDEX_HOME")
    def test_v7_steps_and_focus_events(self):
        """EOI Status on llmformat-v7: steps end at the check that gives the reject reason, an accepted
        decision's last step carries the total benefit amount, the prompt names the reader's employer
        and plans, and focus events are synthetic and cover employer, partial and list cases."""
        from ldexforge import llmformat
        uc = UseCase(UCE)
        p = uc.plugin
        cb = llmformat.Codebook(uc, "llmformat-v7")
        for r in uc.readers:
            focus = p.focus_events(uc, r, 5, 300, "Q")
            self.assertEqual(focus, p.focus_events(uc, r, 5, 300, "Q"))
            self.assertEqual(gates.synthetic_hygiene(focus), [])
            reasons = set()
            for ev in p.corpus(8, 400, "S") + focus:
                rec = forge.map_event(uc, r, ev)
                steps = p.decision_steps(uc, r, ev, True)
                reason = p.reject_reason(uc, r, ev)
                reasons.add(reason)
                self.assertTrue(all(s.endswith(" ok") for s in steps[:-1]), steps)
                if reason:
                    self.assertTrue(steps[-1].endswith(" " + reason), steps)
                else:
                    self.assertEqual(len(steps), 8)
                    total = [v for k, v in rec["fields"].items() if k.endswith("TotalBenefitAmount")]
                    self.assertEqual(steps[-1].split(" ")[-2], total[0] if total else "none", steps[-1])
                text = cb.to_text(rec, ev, r)
                self.assertEqual([l for l in text.split("\n") if l.startswith("#")], steps)
                self.assertEqual(xmlio.canon(cb.from_text(text)), xmlio.canon(rec))
                self.assertIn("employer %s plans" % r.employer_id, cb.prompt(r, ev))
            self.assertTrue({None, "EmployerNotFound", "BadPartialAmount", "NothingPended"} <= reasons)


@unittest.skipUnless(HAVE, "LDEx packages not unpacked under LDEX_HOME")
class LLMFormat(unittest.TestCase):
    def test_round_trip(self):
        from ldexforge import llmformat
        for path in (UCX, UCE):
            uc = UseCase(path)
            for fmt in llmformat.FORMATS:
                cb = llmformat.Codebook(uc, fmt)
                for e in uc.plugin.corpus(5, 200, "F"):
                    for r in uc.readers:
                        rec = forge.map_event(uc, r, e)
                        self.assertEqual(xmlio.canon(cb.from_text(cb.to_text(rec, e, r))), xmlio.canon(rec))

    def test_v3_notes_come_from_the_event_and_decide_nothing(self):
        from ldexforge import llmformat
        uc = UseCase(UCE)
        cb = llmformat.Codebook(uc, "llmformat-v3")
        ev = dict(uc.tests[0].event, approved_amount=20000, elected_amount=20000, decided_amount=40000)
        text = cb.to_text(forge.map_event(uc, uc.readers[0], ev), ev)
        self.assertEqual(text.split("\n")[:3], ["#approved_amount 20000 < decided_amount 40000",
                                                 "#approved_amount 20000 = elected_amount 20000",
                                                 "#decided_amount 40000 > elected_amount 20000"])
        bad_notes = "\n".join("#nonsense" for _ in range(3)) + "\n" + "\n".join(text.split("\n")[3:])
        self.assertEqual(xmlio.canon(cb.from_text(bad_notes)), xmlio.canon(cb.from_text(text)))

    def test_v4_date_notes(self):
        from ldexforge import llmformat
        ev = {"eff": "07/01/2027", "hire_date": "11/19/2015", "received_at": "2027-05-27T17:53:00Z", "amount": 1,
              "dependents": [{"dob": "05/22/2001"}, {"dob": "07/02/2001"}]}
        self.assertEqual(llmformat.date_comparisons(ev), [
            "#eff 07/01/2027 > hire_date 11/19/2015",
            "#dependents.1.dob 05/22/2001 +26y eff", "#dependents.1.dob 05/22/2001 +14y hire_date",
            "#dependents.2.dob 07/02/2001 +25y eff", "#dependents.2.dob 07/02/2001 +14y hire_date"])

    def test_malformed_model_output_is_refused(self):
        from ldexforge import llmformat
        cb = llmformat.Codebook(UseCase(UCX), "llmformat-v1")
        for bad in ("", "X\nf1=a", "A\nf99999=a", "A\ng9:d1=x"):
            with self.assertRaises(ValueError):
                cb.from_text(bad)
        cb = llmformat.Codebook(UseCase(UCX))
        for bad in ("A\nNoSuchElement=a", "R\nCoverageTierCode=x", "A\nNoGroup:x=1"):
            with self.assertRaises(ValueError):
                cb.from_text(bad)
