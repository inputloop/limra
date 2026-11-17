"""The serving guard (ldexforge/guard.py): an LLM student's answer is released only if the reader's
reference student maps the event to the same record."""
import copy
import os
import tempfile
import unittest

from ldexforge import forge, guard
from ldexforge.spec import UseCase

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UC = UseCase(os.path.join(HERE, "usecases", "vol-ci-dental", "usecase.xml"))


class Guard(unittest.TestCase):
    def setUp(self):
        self.r = UC.readers[0]
        self.ref = guard.load(UC, self.r.id)
        self.evs = UC.plugin.corpus(31, 60, "GD")

    def test_agreement_is_released(self):
        for ev in self.evs:
            v = guard.check(UC, self.ref, ev, forge.map_event(UC, self.r, ev))
            self.assertEqual(v, {"status": "released", "reasons": []})

    def test_any_difference_is_held_and_reasons_carry_no_values(self):
        ev = next(e for e in self.evs if forge.map_event(UC, self.r, e)["root"] == UC.profile.accept_root)
        good = forge.map_event(UC, self.r, ev)
        field = sorted(good["fields"])[0]
        bad = copy.deepcopy(good)
        bad["fields"][field] = "SECRET-VALUE-123"
        v = guard.check(UC, self.ref, ev, bad)
        self.assertEqual(v["status"], "held")
        self.assertEqual(v["reasons"], ["differs from the reference student: " + field])
        self.assertNotIn("SECRET-VALUE-123", guard.held_text(ev, v))
        self.assertFalse(guard.held_text(ev, v).lstrip().startswith("<"))      # not a payload
        gone = copy.deepcopy(good)
        del gone["fields"][field]
        self.assertEqual(guard.check(UC, self.ref, ev, gone)["status"], "held")
        flipped = dict(copy.deepcopy(good), root=UC.profile.reject_root)
        self.assertEqual(guard.check(UC, self.ref, ev, flipped)["reasons"], ["differs from the reference student: root"])

    def test_unparseable_and_wrong_notes_are_held(self):
        ev = self.evs[0]
        self.assertEqual(guard.check(UC, self.ref, ev, None)["reasons"], ["unparseable"])
        v = guard.check(UC, self.ref, ev, forge.map_event(UC, self.r, ev), notes_ok=False)
        self.assertEqual((v["status"], v["reasons"]), ("held", ["notes differ from what the event calls for"]))

    def test_a_group_difference_is_held(self):
        for ev in self.evs:
            good = forge.map_event(UC, self.r, ev)
            g = next((k for k, v in good.get("groups", {}).items() if v), None)
            if g:
                bad = copy.deepcopy(good)
                bad["groups"][g] = bad["groups"][g][:-1]
                self.assertEqual(guard.check(UC, self.ref, ev, bad)["reasons"], ["differs from the reference student: " + g])
                return

    def test_no_reference_student_is_an_error_not_a_pass(self):
        with self.assertRaises(OSError):
            guard.load(UC, self.r.id, "/nonexistent/student.json")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "holds.jsonl")
            guard.log(p, self.evs[0], {"status": "held", "reasons": ["unparseable"]}, "m")
            self.assertIn(self.evs[0]["event_id"], open(p).read())


if __name__ == "__main__":
    unittest.main()
