"""Shared pieces of the LLM student pipeline (runs in the ML venv: torch, transformers, peft,
sentencepiece).  Imports ldexforge from the repository for data, labels and the gate."""
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, HERE)

from ldexforge import forge, gates, llmformat  # noqa: E402
from ldexforge.spec import UseCase  # noqa: E402

GATE_SEEDS = ("devSeed", "holdoutSeed", "seedSeed", "examSeed")


def held_out(uc, n=3000):
    """Everyone the gate will ever score: tests, holdout, exam, dev (people and IDs)."""
    g = uc.gate
    evs = [t.event for t in uc.tests]
    evs += uc.plugin.corpus(g["holdoutSeed"], g["holdout"], "HOLD")
    evs += uc.plugin.corpus(g["examSeed"], g["exam"], "EXAM")
    evs += uc.plugin.corpus(g["devSeed"], g["devPool"], "DEV")
    return evs


GATE_PREFIXES = ("TEST", "HOLD", "EXAM", "DEV", "SEED")


def varied_corpus(uc, seed, n, chunk=20):
    """Synthetic events in small chunks, each with its own random ID prefix.  With one fixed prefix
    a model learns to write that prefix instead of copying the ID from its input."""
    rng = random.Random(seed)
    evs = []
    k = 0
    while len(evs) < n:
        while True:
            pre = "".join(rng.choice("ABCFGJKMNPQRTUVWXYZ") for _ in range(rng.randint(1, 4)))
            if not any(g.startswith(pre) or pre.startswith(g) for g in GATE_PREFIXES):
                break
        evs += uc.plugin.corpus(seed * 1000 + k, min(chunk, n - len(evs)), pre)
        k += 1
    return evs


def make_examples(uc, reader_ids, n_per_reader, seed, extra=None, fmt="llmformat-v2"):
    """(prompt, target) pairs: fresh synthetic events labelled by the oracle, minus any person or ID
    the gate scores (falsifier F6 applies to the LLM's training data as well)."""
    held = held_out(uc)
    out = []
    for i, rid in enumerate(reader_ids):
        r = uc.reader(rid)
        evs = varied_corpus(uc, seed + 101 * i, n_per_reader)
        evs += (extra or {}).get(rid, [])
        leaks = {h.split("event ")[1].split(" ")[0] for h in gates.leakage(evs, held, "held")}
        bad = gates.synthetic_hygiene(evs)
        if bad:
            raise SystemExit("training data fails synthetic hygiene: %s" % bad[:3])
        cb = llmformat.Codebook(uc, fmt)
        for e in evs:
            if e["event_id"] in leaks:
                continue
            out.append((llmformat.prompt(rid, e), cb.to_text(forge.map_event(uc, r, e), e)))
    random.Random(seed).shuffle(out)
    return out


def model_format(model_dir):
    """The text format a trained model writes (models from before llmformat-v2 have no marker)."""
    p = os.path.join(model_dir, "ldexforge-format.txt")
    return open(p).read().strip() if os.path.exists(p) else "llmformat-v1"


def write_jsonl(path, pairs):
    with open(path, "w", encoding="utf-8") as f:
        for p, t in pairs:
            f.write(json.dumps({"prompt": p, "target": t}) + "\n")


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [(d["prompt"], d["target"]) for d in map(json.loads, f)]
