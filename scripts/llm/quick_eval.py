"""Quick torch-side check of an LLM student on held-out events (greedy decoding):
exact-match rate and field-level accuracy against the oracle.  Not the gate (that runs through
DreamReader with prove-llm.sh); a fast look while training.

    build/llm-venv/bin/python scripts/llm/quick_eval.py --usecase U --model DIR --tokenizer T.model|HF-DIR --reader R [--n 40]
"""
import argparse

import sentencepiece as spm
import torch
from transformers import AutoModelForCausalLM

import llm_lib
from ldexforge import xmlio


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--usecase", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--tokenizer", required=True)
    ap.add_argument("--reader", required=True)
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--show", type=int, default=1)
    a = ap.parse_args()
    torch.set_num_threads(4)
    uc = llm_lib.UseCase(a.usecase)
    r = uc.reader(a.reader)
    cb = llm_lib.llmformat.Codebook(uc, llm_lib.model_format(a.model))
    if a.tokenizer.endswith(".model"):
        sp = spm.SentencePieceProcessor(model_file=a.tokenizer)
        bos, eos, enc, dec = sp.bos_id(), sp.eos_id(), sp.encode, sp.decode
    else:                             # a pretrained base model's own tokenizer
        from transformers import AutoTokenizer
        t = AutoTokenizer.from_pretrained(a.tokenizer)
        bos, eos, enc, dec = t.bos_token_id, t.eos_token_id, lambda s: t.encode(s, add_special_tokens=False), t.decode
    m = AutoModelForCausalLM.from_pretrained(a.model, dtype=torch.float32).eval()
    evs = uc.plugin.corpus(uc.gate["holdoutSeed"], a.n, "HOLD")
    exact = fields_ok = fields_all = parsed = 0
    shown = 0
    for ev in evs:
        want = llm_lib.forge.map_event(uc, r, ev)
        ids = ([bos] if bos is not None else []) + enc(llm_lib.llmformat.prompt(r.id, ev))
        with torch.no_grad():
            out = m.generate(torch.tensor([ids]), max_new_tokens=max(64, 1800 - len(ids)), do_sample=False,
                             eos_token_id=eos, pad_token_id=eos)
        text = dec(out[0, len(ids):].tolist(), skip_special_tokens=True) if not a.tokenizer.endswith(".model") else dec(out[0, len(ids):].tolist())
        try:
            got = cb.from_text(text)
            parsed += 1
        except ValueError:
            got = {"root": None, "fields": {}, "groups": {}}
        exact += xmlio.canon(got) == xmlio.canon(want)
        for k, v in want["fields"].items():
            fields_all += 1
            fields_ok += got["fields"].get(k) == v
        if shown < a.show and xmlio.canon(got) != xmlio.canon(want):
            shown += 1
            print("--- wanted vs got (first differing fields) for", ev["event_id"])
            for k in sorted(set(want["fields"]) | set(got["fields"])):
                if want["fields"].get(k) != got["fields"].get(k):
                    print("   %s: %r vs %r" % (k.split("/")[-1], want["fields"].get(k), got["fields"].get(k)))
    print("%s: exact %d/%d, parsed %d/%d, fields %.1f%%" % (a.reader, exact, len(evs), parsed, len(evs),
                                                          100.0 * fields_ok / max(1, fields_all)))


if __name__ == "__main__":
    main()
