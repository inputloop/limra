"""diag.py <usecase.xml> <reader> <gguf> <id>... -- what a trained model writes for given test or holdout events
(T03, HOLD00151): the reader facts in its prompt, the first line that differs from the oracle's target,
and its decision steps.  Run in build/llm-venv from the repository root.  Read this after every failed
gate: it showed causes no score did (see agent.md)."""
import sys, os
sys.path.insert(0, "."); sys.path.insert(0, "scripts/llm")
from llama_cpp import Llama
from ldexforge import llmformat, forge
from ldexforge.spec import UseCase
uc = UseCase(sys.argv[1]); r = uc.reader(sys.argv[2])
llm = Llama(model_path=sys.argv[3], n_ctx=4096, n_threads=4, verbose=False)
cb = llmformat.Codebook(uc, llm.metadata["ldexforge.format"])
evs = {t.id: t.event for t in uc.tests}
evs.update({e["event_id"]: e for e in uc.plugin.corpus(uc.gate["holdoutSeed"], 300, "HOLD")})
for i in sys.argv[4:]:
    ev = evs[i]
    ids = [llm.token_bos()] + llm.tokenize(cb.prompt(r, ev).encode(), add_bos=False, special=False)
    out = []
    llm.reset()
    for tok in llm.generate(ids, temp=0.0, top_k=1, repeat_penalty=1.0):
        if tok == llm.token_eos() or len(ids) + len(out) >= 4000: break
        out.append(tok)
    got = llm.detokenize(out).decode("utf-8", "replace").split("\n")
    want = cb.to_text(forge.map_event(uc, r, ev), ev, r).split("\n")
    print("=====", i, "tier", ev.get("tier"), "deps", [(d.get("rel"), d.get("dob")) for d in ev.get("dependents") or []], "eff", ev.get("eff"), "hire", ev.get("hire_date"), "plan", ev.get("plan"))
    print("\n".join(l for l in cb.prompt(r, ev).split("\n") if l.startswith("#")))
    k = next((n for n, (a, b) in enumerate(zip(got, want)) if a != b), min(len(got), len(want)))
    print("first difference at line", k, "of", len(want))
    print("  WANT:", want[max(0,k-2):k+3]); print("  GOT: ", got[max(0,k-2):k+3])
    print("  got steps:", [l for l in got if l[:2] in ("#1","#2","#3","#4","#5","#6","#7")], "->", next((l for l in got if l in "AR"), None))
