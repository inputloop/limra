"""One turn of the circular build for an LLM student: run the served model (its GGUF, through llama.cpp)
on the dev pool and the hand-written tests, keep what it gets wrong, and write variants of each failure
(the use case's own `variants`, labelled later by the oracle) for the next training round.

    build/llm-venv/bin/python scripts/llm/circle.py --usecase U --reader R --gguf R.gguf --round 1 \
        --out build/llm/U/circle-R-1.jsonl

The same rules as `forge` apply: held-out events (holdout, exam) never feed the generator, variants
must pass synthetic hygiene, and any variant that shares a person or ID with a scored event is dropped.
Then: `train.py lora --resume-adapter ... --extra-events <out>`.
"""
import argparse
import copy
import json
import random

from llama_cpp import Llama

import llm_lib
from ldexforge import forge, gates, llmformat, xmlio


def jitter(ev, rng):
    """Move the event's integer amounts: all by one shared step (orderings kept), one onto or next to
    another (the boundary case), or each redrawn on its own (every ordering).  Variants alone keep a
    failure's numbers, so a model can memorize the pair instead of learning the comparison.  The
    oracle labels the result, whatever it now is."""
    keys = [k for k, v in ev.items() if isinstance(v, int) and not isinstance(v, bool)]
    if not keys:
        return ev
    mode = rng.random() if len(keys) > 1 else 0.0
    if mode < 0.34:
        step = 2500 * rng.randint(-4, 8)
        if min(ev[k] for k in keys) + step > 0:
            for k in keys:
                ev[k] += step
    elif mode < 0.67:
        a, b = rng.sample(keys, 2)
        ev[a] = max(2500, ev[b] + rng.choice([0, 2500, -2500, 5000]))
    else:
        lo = min(ev[k] for k in keys)
        for k in keys:
            ev[k] = max(2500, lo + 2500 * rng.randint(-2, 8))
    return ev


def on_boundary(ev, rng, label, counts=None):
    """Put one integer amount on, or one step either side of, another: the cases a comparison rule
    ("elected above in force", "partial strictly between") decides.  Kept only if the step matters:
    the oracle's label must differ somewhere across the three positions.  None otherwise.  With
    `counts` (root -> how many so far), the position whose root is rarer is taken, so a boundary set
    stays balanced between accepted and rejected: an unbalanced one taught a model to over-reject."""
    keys = [k for k, v in ev.items() if isinstance(v, int) and not isinstance(v, bool)]
    if len(keys) < 2:
        return None
    a, b = rng.sample(keys, 2)
    seen = {}
    for d in (-2500, 0, 2500):
        e = copy.deepcopy(ev)
        e[a] = max(2500, ev[b] + d)
        seen[d] = (label(e), e)
    if len({json.dumps(lab, sort_keys=True) for lab, _ in seen.values()}) < 2:
        return None
    if counts is None:
        return seen[rng.choice([-2500, 0, 0, 2500])][1]
    order = sorted(seen, key=lambda d: (counts.get(seen[d][0]["root"], 0), rng.random()))
    lab, e = seen[order[0]]
    counts[lab["root"]] = counts.get(lab["root"], 0) + 1
    return e


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--usecase", required=True)
    ap.add_argument("--reader", required=True)
    ap.add_argument("--gguf", required=True)
    ap.add_argument("--round", type=int, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--dev", type=int, default=300)
    ap.add_argument("--per-failure", type=int, default=12)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--boundary", type=int, default=0,
                    help="also write this many fresh events with amounts on a comparison boundary")
    ap.add_argument("--boundary-out", help="where the boundary events go (default: with the variants)")
    ap.add_argument("--focus", type=int, default=0,
                    help="also write this many fresh events built on the cases the use case's plugin marks "
                         "as rare (its focus_events: date limits, two rejection reasons at once, ...)")
    ap.add_argument("--focus-out", help="where the focus events go (default: with the variants)")
    a = ap.parse_args()
    uc = llm_lib.UseCase(a.usecase)
    r = uc.reader(a.reader)
    g = uc.gate
    ll = Llama(model_path=a.gguf, n_ctx=4096, n_threads=a.threads, verbose=False)
    cb = llmformat.Codebook(uc, ll.metadata["ldexforge.format"])
    bos = [ll.token_bos()] if "tokenizer.ggml.bos_token_id" in ll.metadata else []      # Qwen2.5 has none

    def wrong(ev):
        ids = bos + ll.tokenize(llmformat.prompt(r.id, ev).encode("utf-8"), add_bos=False, special=False)
        out = []
        ll.reset()
        for t in ll.generate(ids, temp=0.0, top_k=1, repeat_penalty=1.0):
            if t == ll.token_eos() or len(ids) + len(out) >= 4095:
                break
            out.append(t)
        try:
            got = cb.from_text(ll.detokenize(out).decode("utf-8", errors="replace"))
        except (ValueError, KeyError):
            return True
        return xmlio.canon(got) != xmlio.canon(forge.map_event(uc, r, ev))

    # a fresh dev draw each round (as forge draws fresh dev batches), never the holdout or exam
    dev = uc.plugin.corpus(g["devSeed"] + 7919 * (100 + a.round), a.dev, "DEVL%02d" % a.round)
    tests = [t.event for t in uc.tests if t.expect_for(r.id) is not None]
    failed_tests = [e for e in tests if wrong(e)]
    failed_dev = [e for e in dev if wrong(e)]
    print("round %d: tests wrong %d/%d, dev wrong %d/%d" % (a.round, len(failed_tests), len(tests),
                                                           len(failed_dev), len(dev)), flush=True)
    rng = random.Random(1000 + a.round)
    new = []
    for ev in failed_tests + failed_dev:
        new.extend(jitter(v, rng) if i % 2 else v
                   for i, v in enumerate(uc.plugin.variants(ev, a.per_failure, rng, "V%02d" % a.round)))
    bnd = []
    if a.boundary:                    # fresh draws, never scored events, moved onto a boundary
        fresh = llm_lib.varied_corpus(uc, 50000 + a.round, 20 * a.boundary)
        counts = {}
        for ev in fresh:
            if len(bnd) >= a.boundary:
                break
            ev = on_boundary(ev, rng, lambda e: forge.map_event(uc, r, e), counts)
            if ev is not None:
                bnd.append(ev)
        print("boundary events: %d %s" % (len(bnd), counts))
    foc = []
    if a.focus:                       # fresh draws in chunks, each with its own ID prefix (as varied_corpus)
        if not hasattr(uc.plugin, "focus_events"):
            raise SystemExit("--focus: this use case's plugin has no focus_events")
        prng = random.Random(70000 + a.round)
        while len(foc) < a.focus:
            while True:
                pre = "".join(prng.choice("ABCFGJKMNPQRTUVWXYZ") for _ in range(prng.randint(1, 4)))
                if not any(g.startswith(pre) or pre.startswith(g) for g in llm_lib.GATE_PREFIXES):
                    break
            foc += uc.plugin.focus_events(uc, r, prng.randint(0, 10 ** 9), min(20, a.focus - len(foc)), pre)
        print("focus events: %d" % len(foc))
    if not a.focus_out:
        new, foc = new + foc, []
    if not a.boundary_out:
        new, bnd = new + bnd, []
    new = [e for e in new if not gates.synthetic_hygiene([e])]
    scored = tests + uc.plugin.corpus(g["holdoutSeed"], g["holdout"], "HOLD") + \
        uc.plugin.corpus(g["examSeed"], g["exam"], "EXAM")
    leaked = {h.split("event ")[1].split(" ")[0] for h in gates.leakage(new, scored, "held")}
    leaked |= {h.split("event ")[1].split(" ")[0] for h in gates.leakage(bnd, scored, "held")}
    leaked |= {h.split("event ")[1].split(" ")[0] for h in gates.leakage(foc, scored, "held")}
    new = [e for e in new if e["event_id"] not in leaked]
    bnd = [e for e in bnd if e["event_id"] not in leaked and not gates.synthetic_hygiene([e])]
    foc = [e for e in foc if e["event_id"] not in leaked and not gates.synthetic_hygiene([e])]
    for path, evs in ((a.out, new), (a.boundary_out, bnd), (a.focus_out, foc)):
        if path:
            with open(path, "w", encoding="utf-8") as f:
                for e in evs:
                    f.write(json.dumps(e) + "\n")
    print("wrote %d variants to %s%s (%d dropped as overlapping a scored event)" % (
        len(new), a.out, " and %d boundary events to %s" % (len(bnd), a.boundary_out) if a.boundary_out else "",
        len(leaked)) + (" and %d focus events to %s" % (len(foc), a.focus_out) if a.focus_out else ""))


if __name__ == "__main__":
    main()
