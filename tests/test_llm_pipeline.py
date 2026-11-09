"""The parts of the LLM student pipeline (scripts/llm/) that run without the ML libraries: how
training examples are made, and that what the model is trained to write parses back to the oracle's
record.  Training, GGUF conversion and serving need build/llm-venv and are proved by prove-llm.sh."""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "scripts", "llm"))

import llm_lib  # noqa: E402
from ldexforge import forge, llmformat, xmlio  # noqa: E402
from ldexforge.spec import UseCase  # noqa: E402

UC = UseCase(os.path.join(HERE, "usecases", "vol-ci-dental", "usecase.xml"))


def event_of(prompt):
    return json.loads(prompt.split("\n")[1])


class TrainingExamples(unittest.TestCase):
    def test_targets_parse_back_to_the_oracle_record(self):
        for fmt in llmformat.FORMATS:
            cb = llmformat.Codebook(UC, fmt)
            for r in UC.readers:
                pairs = llm_lib.make_examples(UC, [r.id], 40, 7, fmt=fmt)
                self.assertGreaterEqual(len(pairs), 30)
                for p, t in pairs:
                    self.assertTrue(p.startswith("@%s\n" % r.id) and p.endswith("=>\n"))
                    want = forge.map_event(UC, r, event_of(p))
                    self.assertEqual(xmlio.canon(cb.from_text(t)), xmlio.canon(want), fmt)

    def test_no_gate_event_or_person_in_training_data(self):
        held = llm_lib.held_out(UC)
        ids = {e["event_id"] for e in held}
        pairs = llm_lib.make_examples(UC, [UC.readers[0].id], 200, 3, extra={UC.readers[0].id: held[:5]})
        evs = [event_of(p) for p, _ in pairs]
        self.assertFalse(ids & {e["event_id"] for e in evs})
        self.assertFalse(llm_lib.gates.leakage(evs, held, "held"))

    def test_varied_ids_stay_clear_of_gate_prefixes(self):
        evs = llm_lib.varied_corpus(UC, 5, 120)
        self.assertEqual(len(evs), 120)
        self.assertGreater(len({e["event_id"].rstrip("0123456789") for e in evs}), 3)
        for e in evs:
            self.assertFalse(e["event_id"].startswith(llm_lib.GATE_PREFIXES), e["event_id"])

    def test_same_seed_same_examples(self):
        a = llm_lib.make_examples(UC, [UC.readers[0].id], 30, 11)
        self.assertEqual(a, llm_lib.make_examples(UC, [UC.readers[0].id], 30, 11))
        self.assertNotEqual(a, llm_lib.make_examples(UC, [UC.readers[0].id], 30, 12))

    def test_jsonl_round_trip(self):
        import tempfile
        pairs = llm_lib.make_examples(UC, [UC.readers[0].id], 10, 1)
        with tempfile.TemporaryDirectory() as d:
            llm_lib.write_jsonl(os.path.join(d, "x.jsonl"), pairs)
            self.assertEqual(llm_lib.read_jsonl(os.path.join(d, "x.jsonl")), pairs)


class ModelOutput(unittest.TestCase):
    def test_malformed_output_is_rejected_not_repaired(self):
        cb = llmformat.Codebook(UC, "llmformat-v2")
        r = UC.readers[0]
        ev = llm_lib.varied_corpus(UC, 9, 1)[0]
        good = cb.to_text(forge.map_event(UC, r, ev))
        for bad in ("", "X\n" + good, good.replace("\n", "\nnot_a_field=1\n", 1), "maybe"):
            with self.assertRaises(ValueError):
                cb.from_text(bad)

    def test_notes_decide_nothing(self):
        cb = llmformat.Codebook(UC, "llmformat-v4")
        r = UC.readers[0]
        ev = llm_lib.varied_corpus(UC, 9, 1)[0]
        text = cb.to_text(forge.map_event(UC, r, ev), ev)
        body = "\n".join(l for l in text.split("\n") if not l.startswith("#"))
        self.assertEqual(cb.from_text(text), cb.from_text(body))
        self.assertEqual(cb.from_text("#anything 1 < 2\n" + body), cb.from_text(body))


if __name__ == "__main__":
    unittest.main()
