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

    def test_rejection_is_an_rsp_document(self):
        rec = forge.map_event(self.uc, self.nwd, self.t["T05"].event)
        self.assertEqual(rec["root"], "TransmissionResponse")
        self.assertEqual(self.uc.profile.label(rec), "UnsupportedProduct")
        self.assertEqual(gates.schema(self.uc, forge.build(self.uc, rec)), [])

    def test_schema_gate_agrees_with_limra_artifacts(self):
        self.assertTrue(forge._reference_ok(self.uc))


if __name__ == "__main__":
    unittest.main()
