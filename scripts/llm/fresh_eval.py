"""fresh_eval.py -- a trained model's error rate on events nobody has looked at.

    build/llm-venv/bin/python scripts/llm/fresh_eval.py --usecase U --reader R --gguf FILE --out DIR \\
        [--n 1000] [--focus 300] [--seed 424242] [--threads 4]

The gate's holdout is a fixed 300 events, and rounds of training were steered by reading the misses on
it.  This draws fresh events from a seed no gate or training run uses (the gate's own distribution,
plus --focus events from the plugin's focus_events when it has them), runs the GGUF with llama.cpp
exactly as llm_engine.py does, and judges each answer with the gate's own check_payload.

It also measures the note check: Codebook.notes_for gives the "#" lines a correct answer starts with;
an answer whose notes differ is flagged.  The report says how many wrong answers the flag catches and
how many right answers it flags.

Results go to DIR/events.jsonl as they come (a rerun skips events already there) and DIR/report.json.
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, HERE)

from llama_cpp import Llama  # noqa: E402

from ldexforge import forge, gates, guard, llmformat, xmlio  # noqa: E402
from ldexforge.spec import UseCase  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--usecase", required=True)
    ap.add_argument("--reader", required=True)
    ap.add_argument("--gguf", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--n", type=int, default=1000)
    ap.add_argument("--focus", type=int, default=300)
    ap.add_argument("--seed", type=int, default=424242)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--guard", help="a reference student.json, or 'auto' for the reader's own in proofs/: "
                                    "also report what the serving guard (ldexforge/guard.py) would hold")
    a = ap.parse_args()
    uc = UseCase(a.usecase)
    if a.seed in {uc.gate[k] for k in ("devSeed", "holdoutSeed", "seedSeed", "examSeed") if k in uc.gate}:
        raise SystemExit("--seed is one of the gate's seeds")
    r = uc.reader(a.reader)
    sets = [("fresh", uc.plugin.corpus(a.seed, a.n, "FR"))]
    if a.focus and hasattr(uc.plugin, "focus_events"):
        sets.append(("focus", uc.plugin.focus_events(uc, r, a.seed + 1, a.focus, "FQ")))
    bad = gates.synthetic_hygiene([e for _, evs in sets for e in evs])
    if bad:
        raise SystemExit("events fail synthetic hygiene: %s" % bad[:3])
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, "events.jsonl")
    done = {}
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            d = json.loads(line)
            done[(d["set"], d["event_id"])] = d
    llm = Llama(model_path=a.gguf, n_ctx=4096, n_threads=a.threads, verbose=False)
    cb = llmformat.Codebook(uc, llm.metadata["ldexforge.format"])
    bos = [llm.token_bos()] if "tokenizer.ggml.bos_token_id" in llm.metadata else []
    with open(path, "a", encoding="utf-8") as f:
        for name, evs in sets:
            for ev in evs:
                if (name, ev["event_id"]) in done:
                    continue
                t0 = time.time()
                ids = bos + llm.tokenize(cb.prompt(r, ev).encode("utf-8"), add_bos=False, special=False)
                out = []
                llm.reset()
                for tok in llm.generate(ids, temp=0.0, top_k=1, repeat_penalty=1.0):
                    if tok == llm.token_eos() or len(ids) + len(out) >= llm.n_ctx() - 1:
                        break
                    out.append(tok)
                raw = llm.detokenize(out).decode("utf-8", errors="replace")
                want = forge.map_event(uc, r, ev)
                try:
                    xml = xmlio.build(uc.model, cb.from_text(raw), uc.profile.groups)
                except (ValueError, KeyError) as e:
                    xml = "unparseable model output (%s)" % e
                problems = gates.check_payload(uc, r, ev, xml, want)[0]
                d = {"set": name, "event_id": ev["event_id"], "problems": problems,
                     "flagged": cb.notes_in(raw) != cb.notes_for(ev, r), "seconds": round(time.time() - t0, 1),
                     "accept": want["root"] == uc.profile.accept_root}
                if problems:
                    d["raw"] = raw
                f.write(json.dumps(d) + "\n")
                f.flush()
                done[(name, ev["event_id"])] = d
    report = {"use_case": uc.id, "reader": r.id, "format": cb.version, "seed": a.seed, "gguf": os.path.basename(a.gguf)}
    ref = guard.load(uc, r.id, None if a.guard == "auto" else a.guard) if a.guard else None
    for name, evs in sets:
        rows = [done[(name, e["event_id"])] for e in evs]
        if ref is not None:           # a right answer is the oracle's record; a wrong one kept its raw text
            for d, ev in zip(rows, evs):
                rec = forge.map_event(uc, r, ev)
                if d["problems"]:
                    try:
                        rec = cb.from_text(d["raw"])
                    except (ValueError, KeyError):
                        rec = None
                d["held"] = guard.check(uc, ref, ev, rec, not d["flagged"])["status"] == "held"
        wrong = [d for d in rows if d["problems"]]
        kinds = {}
        for d in wrong:
            for p in d["problems"]:
                kinds[p.split(":")[0]] = kinds.get(p.split(":")[0], 0) + 1
        report[name] = {"events": len(rows), "wrong": len(wrong), "right_rate": round(1 - len(wrong) / len(rows), 4),
                        "problem_kinds": kinds, "wrong_ids": [d["event_id"] for d in wrong],
                        "flagged": sum(d["flagged"] for d in rows),
                        "wrong_and_flagged": sum(d["flagged"] for d in wrong),
                        "right_but_flagged": sum(d["flagged"] for d in rows if not d["problems"]),
                        "wrong_not_flagged": [d["event_id"] for d in wrong if not d["flagged"]],
                        "seconds_per_event": round(sum(d["seconds"] for d in rows) / len(rows), 1)}
        if ref is not None:
            report[name]["guard"] = {"held": sum(d["held"] for d in rows),
                                     "wrong_and_held": sum(d["held"] for d in wrong),
                                     "wrong_released": [d["event_id"] for d in wrong if not d["held"]],
                                     "right_but_held": [d["event_id"] for d in rows if d["held"] and not d["problems"]],
                                     "released": sum(not d["held"] for d in rows)}
    json.dump(report, open(os.path.join(a.out, "report.json"), "w"), indent=1)
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
