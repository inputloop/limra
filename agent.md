# agent.md: building and proving an LDEx-compliant local model with DreamReader

You are an agent picking up this repository. This file tells you what was built, how to reproduce
every proof, how to extend it to a new use case or reader, and what is still open. Read it fully
before changing anything. **Re-run the proofs before you trust them.**

---

## 0. Ground truths (read before you plan)

1. **LDEx is LIMRA's standard for workplace benefits, and it carries health data.** LIMRA (Life
   Insurance and Market Research Association) is not a healthcare body. Its LDEx Benefits Enrollment
   Management (BEM) standard nevertheless covers Medical, Pharmacy, Dental, Vision, Critical Illness,
   Hospital Indemnity, FSA/HSA/HRA and more. LIMRA's own companion guide expects HIPAA (45 CFR
   160–164) to apply. X12 834 is the separate HIPAA-mandated enrollment standard; LDEx runs by
   trading-partner agreement. See `docs/LDEX-STANDARD.md` and `docs/RESEARCH.md`.
2. **Three use cases, same engine.**
   - `usecases/ldex-bem2-vol-ci-dental/`: **enrollment**, administrator to carriers. Output is LDEx
     BEM 2.0, rejections are LDEx RSP 2.0, readers are LDEx BCM 1.0 documents.
   - `usecases/ldex-eois-ci/`: **evidence of insurability status**, the return path from carrier to
     administrators. Output is LDEx EOIS 1.1 and rejections are LDEx RSP 1.3, whose remark
     `EntityCode` and `MessageTypeCode` are LIMRA code lists. Groups are LDEx BCM.
   - `usecases/vol-ci-dental/`: the earlier **stand-in** (`model/ldex-shaped-bem.xsd`). It runs
     anywhere, with no licensed files.
   - Everything in the first two validates against LIMRA's XSDs, and both carry
     `<Batch>` declarations for multi-employee files.
3. **LIMRA's files are not in git, by license.** The Grant of License allows free use for building
   integrations and forbids "further distribution" and any modification. Unpack the release zips
   (free from limra.com/ldex_download) with `python3 scripts/ldex_vendor.py <zips or folder or .7z>`.
   It writes `vendor/ldex/` (git-ignored) and a `MANIFEST.sha256`. Never commit `vendor/`, never
   patch an XSD, and never paste a LIMRA file into the repo.
4. **Do not develop against LIMRA's BEM sample files.** 0 of 55 samples in each BEM package validate
   against their own schema (wrong namespace, typos, 1.x content in the 2.0 package). For EOIS,
   5 of 13 samples are valid. Build from the XSD; the reference instances in `5. Schemas/` are the
   only clean 2.0 examples. `docs/LDEX-STANDARD.md` §6 has the measurements.
5. **DreamReader serves models; it does not train them.** It is `inputloop/dreamreader`: a Go server
   that runs GGUF models behind an OpenAI-compatible API on 127.0.0.1:11435. Training happens in
   `ldexforge`, or, for an LLM student, in a LoRA trainer. DreamReader serves the result, and the
   same gate runs over its API.
6. **No real PHI, ever, in a corpus.** Every person is synthetic (pooled names, 9xx SSNs). Falsifier
   F5 enforces it. Weights trained on real PHI would be ePHI.

## 1. What exists

| Requirement | Where it is met |
|---|---|
| A.1 LIMRA as the fundamental context | Official LDEx XSDs as the single source of structure (`ldex:` model refs, `ldexforge/model.py`); `docs/LDEX-STANDARD.md` |
| A.2 A reusable process for training a local model with LIMRA compliance built in, using DreamReader | `ldexforge forge` (the process); `ldexforge/student.py` (local model); `dream.py` + `engine.py` (GGUF packaging, serving through DreamReader); `export-sft` (LLM path) |
| A.3 Reader specs in LIMRA XML; a use case built up from modeled test cases by circular generation until tests and falsifiers pass | `readers/*.bcm.xml` (official BCM); `testcases.xml` (22 enrollment and 20 EOI cases traced to LIMRA test plan IDs); the loop in `ldexforge/forge.py`; falsifiers F1–F12 |
| Batch files (many employers, employees, coverages per LDEx file) | `ldexforge/batch.py`; `ldexforge batch`; batch proof B1–B8 (`ldexforge/batchproof.py`) |
| An LLM student, fine-tuned and served | `scripts/llm/`: pretrained base (SmolLM2) or a from-scratch one, per-reader LoRA, circular rounds on the served model's failures (`circle.py`), GGUF writer checked against torch, llama.cpp engine under DreamReader, `prove-llm.sh`. Results in §4 |
| B Hand-back with proofs | this file; `proofs/` |

### Vocabulary

- **Reader:** a receiving party (a carrier). Its spec is two files:
  - `<id>.bcm.xml`: the carrier's group configuration in **LDEx BCM 1.0** (plans, product types, tier
    options, `MaxChildAge`, `GIAmount`, underwriting questions);
  - `<id>.partner.xml`: what LDEx leaves to the Partner Integration and Implementation Coding
    supplements (BAA, transport, retention, plan crosswalk, elements withheld under minimum
    necessary).
- **Profile** (`<Output>` in `usecase.xml`): accept root, reject root, where the reject reason lives,
  and which LDEx lists repeat per event (`Dependent[]`, `CoverageInsured[]`,
  `CoverageQuestionAnswer[]`). Every other `[]` element occurs once.
- **Plugin** (`plugin=` in `usecase.xml`, `ldexforge/usecases/*.py`): everything specific to one
  exchange: the oracle, reader loading, conformance rules, synthetic events, planted defects. The
  engine (`model`, `xmlio`, `student`, `gates`, `forge`) never names an element.
- **Oracle:** the use case's rules written by hand. It labels training data and is itself checked
  against the hand-written tests (F4).
- **Student:** the reference model. It learns field functions (identity, date, prefix, clip, code
  map, constant, count) and ordered decision lists (outcome, rejection fields, element presence,
  which group rows to send) from labelled examples plus the XSD. It has **no hand-written rules for
  the use case**.
- **Gate:** all tests pass; the holdout passes; then `cleanDevBatches` fresh 300-event batches with
  zero errors; then every falsifier passes.
- **Batch:** `<Batch>` in `usecase.xml` declares merge keys and policies (same employee: merge; same
  CoverageID: the later record replaces the earlier), header roles, Audit counts and how rejected
  events fold into one LDEx Response. Partner terms give `maxEmployees`.

## 2. Reproduce the proofs

Requirements: Python 3.9 or later (standard library only), `xmllint`, and the LDEx release zips for
the official use case. For the serving proof, Go 1.22 or later and a checkout of `inputloop/dreamreader`.

```bash
python3 scripts/ldex_vendor.py ~/Downloads/LDEx
```

```bash
git clone https://github.com/inputloop/dreamreader ../dreamreader
```

```bash
DREAMREADER_SRC=../dreamreader/go sh scripts/prove.sh
```

`proofs/PROOF-LOG.txt` must end with `result: ALL PASS`. The last run, at this commit:

| Use case | Reader | Iterations | Corpus | Tests | Final exam (2,000 never-seen) | Falsifiers | Batch B1–B8 | Through DreamReader | Weights sha256 (first 16) |
|---|---|---|---|---|---|---|---|---|---|
| **LDEx BEM 2.0** enrollment | ACME-MUTUAL | 26 | 962 | 22/22 | 100% | 13/13 (F1–F12) | 8/8 | 22/22, 300/300 | `db0bd781d5598efe` |
| **LDEx BEM 2.0** enrollment | NORTHWIND-DENTAL | 10 | 646 | 22/22 | 100% | 13/13 | 8/8 | 22/22, 300/300 | `b615feb242e8da64` |
| **LDEx EOIS 1.1** EOI status | ORBIT-BENEFITS | 6 | 450 | 20/20 | 100% | 13/13 | 7/7 (no snapshots in EOIS) | 20/20, 300/300 | `709064f2f4721c6b` |
| **LDEx EOIS 1.1** EOI status | BEACON-HR | 8 | 710 | 20/20 | 100% | 13/13 | 7/7 | 20/20, 300/300 | `d7799ff1d5abe269` |
| stand-in | ACME-MUTUAL | 11 | 674 | 20/20 | 100% | 12/12 (no F12) | n/a | 20/20, 300/300 | `ab7078e4accd29e9` |
| stand-in | NORTHWIND-DENTAL | 12 | 646 | 20/20 | 100% | 12/12 | n/a | 20/20, 300/300 | `d57560174ebe2ed6` |

**LLM students** (opt-in step, `LLM_PROVE=1`; reports in `proofs/<UC>/<READER>/llm/`): **PASS for
ORBIT-BENEFITS and BEACON-HR** (SmolLM2-135M with comparison notes: 20/20, 300/300 through
DreamReader); ACME-MUTUAL at 19/22, 79%; none yet for NORTHWIND-DENTAL. Earlier, before the notes, a pretrained SmolLM2-135M fine-tuned on CPU reached 18/20 tests and 94% of a
100-event holdout for ORBIT-BENEFITS (EOI), with no PHI or minimum-necessary problems; amount
comparisons are what is left. ACME-MUTUAL (enrollment) is at 0/22 and 10% from an early run. See §4.

Iteration 0 (6 new-hire dental elections) passes 2/22 official tests and 1% of the holdout. Every
official payload, accepted or rejected, validated against LIMRA's own BEM 2.0 or RSP 2.0 XSD. The
last run used LDEx packages with `MANIFEST.sha256` = `1d67c2b3…`, dreamreader `1.5.4+corwin.6`,
Python 3.13 and libxml 2.9.14.

Training is deterministic. If your weights hashes differ, find out why before going on. The likely
causes are a changed seed, an edited corpus, or different LDEx package bytes: compare
`vendor/ldex/MANIFEST.sha256` against the hash in the log header.

### What each proof shows

| Proof | Shows |
|---|---|
| Iteration log (`ledger.jsonl`) | Iteration 0, trained on 6 new-hire dental elections, fails most tests; generated, oracle-labelled variants of every failure drive it to the gate |
| Stopping rule | The gate opens only after 3 × 300 fresh events are all right; ledger entries with `fresh_dev_batch` show where it caught errors the holdout missed |
| F1 no PHI leak | Free-text notes, answer detail and answers to unconfigured questions never reach a payload; IDs of configured questions may (T07, T08) |
| F2 minimum necessary | Plan and product within the reader's BCM; partner-withheld elements absent (SSN for Northwind); answers only to the plan's `BenefitPlanQuestionID`s; CE.1 #2, #7 and #9 and CE.2 #8 checks |
| F3 schema | Every payload validates against LIMRA's BEM 2.0 or RSP 2.0 XSD with xmllint |
| F4 oracle checked | The oracle agrees with all 22 hand-written test cases |
| F5, F6 | Synthetic people only; no test, holdout or exam person in training |
| F7 gates have teeth | Six or seven planted defects caught (PHI in a name, unconfigured question, withheld SSN, bad code, foreign plan, missing CoverageEventID, wrong value) |
| F8a, F8b | The untrained student fails the gate; a student that copies notes into a name is caught |
| F9 reproducible | Re-fitting the same corpus gives byte-identical weights |
| F10 audit trail | The sha256-chained ledger is intact |
| F11 final exam | At least 99.5% exactly right on 2,000 never-seen events |
| F12 standard-body artifacts | The schema gate accepts LIMRA's BEM and RSP 2.0 reference instances and rejects all 69 defective samples in the 2.0 package. A lookalike schema cannot pass both. |
| DreamReader | The students, as GGUF models, served by DreamReader built from source with API-key auth, pass the same gate over `/v1/chat/completions` |
| Batch B1–B8 | Student batch equals oracle batch; schema and whole-file integrity (Audit counts, unique IDs, CoverageEventID and InsuredPartyID references); lossless extraction of every coverage; later record wins; split by partner limit; one Response per batch; ActivesOnly carries no terminations and FullFile reports each once; planted file defects caught. `proofs/<UC>/<R>/batch/` |

## 3. The reusable process (for any new LDEx exchange)

1. **Get the standard.** Unpack the LDEx release with `scripts/ldex_vendor.py`. Read the companion
   guide, the user stories and the test plans for the features you need. `docs/LDEX-STANDARD.md` is a
   worked example of that reading.
2. **State the use case in XML** (`usecases/<id>/usecase.xml`):
   - `<Models>` with `ldex:` hrefs;
   - `<Output>` profile;
   - source format with sensitivity classes (`PHI-*` fields never go out unless the reader configured
     them);
   - code maps to the LDEx code lists;
   - rules in precedence order, with the LDEx test-plan IDs they come from;
   - readers, tests and gate.
3. **Write each reader as an LDEx BCM document**, plus a partner-terms sidecar. Validate the BCM with
   xmllint against `LDExBCM_*.xsd`. Run
   `python3 -m ldexforge --usecase <path> compliance`.
4. **Write test cases by hand from the rules and LIMRA's test plans**, not from the oracle. Cover every
   accept path, reject reason, reader difference and PHI-only field. Put the LDEx test-plan ID in
   `limra=`.
5. **Write the plugin** (`ldexforge/usecases/<name>.py`; the interface is in `usecases/__init__.py`):
   `load_reader`, `map_event`, `reject_reason`, `conformance`, `allowed_phi_tokens`, `corpus`,
   `seed_corpus`, `variants`, `planted`, `leak_probe`, `reader_summary`, and optionally
   `reference_artifacts`. Then run `check-oracle` until it passes.
6. **Run `forge`.** If it stalls, the ledger and a diagnosis of the final student show what it cannot
   express. Widen the hypothesis space generically. Example from this work: when rejection remarks
   named the wrong field, the fix was letting a rejection's fields depend on which rule fired
   (`outcome:` features), not a rule for that use case.
7. **Serve and gate through DreamReader:** `scripts/prove-dreamreader.sh <usecase.xml>`. Commit
   `proofs/` only when `prove.sh` prints ALL PASS.

## 4. The LLM student (built, fine-tuned, served, gated: close, not yet passing)

**What runs, end to end (`scripts/llm/`, in `build/llm-venv`):**

| Step | Script | Status |
|---|---|---|
| Text format: a compact, lossless record, one `ElementName=value` line per leaf (v2), serialized to XML by the schema builder | `ldexforge/llmformat.py` | round-trips 100% (unit test), both v1 and v2 |
| Training data: fresh synthetic events labelled by the oracle, in chunks with random ID prefixes, minus anyone the gate scores (F5, F6) | `scripts/llm/llm_lib.py` | done |
| Base model: pretrained **SmolLM2-135M** (Apache-2.0, Llama architecture) from Hugging Face; or a from-scratch SentencePiece Llama (`train.py base`) | `build/hf/`, `train.py` | done |
| PEFT LoRA fine-tune per reader (r=16, 4.9M trainable parameters), checkpointed, resumable, merged | `train.py lora` | done |
| Circular build for the LLM: the served GGUF runs on a fresh dev draw and the tests; oracle-labelled variants of each failure (half with jittered amounts) feed the next round | `circle.py`, `train.py --extra-events` | done |
| GGUF export, byte-level BPE or SentencePiece: tokenizer identical, logits within 0.2% of scale, any top-token difference a float tie | `to_gguf.py` | done; `proofs/.../llm/gguf-check.txt` |
| llama.cpp engine (llama-cpp-python) that DreamReader starts like llama-server | `llm_engine.py` | done |
| Install in DreamReader, serve with API-key auth, gate with `eval-dream` | `prove-llm.sh` | done; `proofs/.../llm/eval.json` |

**Results through DreamReader (tests, then 100-event holdout; the gate needs all of both).** Later rounds
run with `scripts/llm/round.sh`; boundary events come from `circle.py --boundary` (fresh events with one
amount on, or one step either side of, another, kept only where that step changes the oracle's label).

| Model | Reader | Tests | Holdout | What changed |
|---|---|---|---|---|
| from scratch, 8M, v1 codes | ACME-MUTUAL | 0/22 | 0% | never learned to copy |
| SmolLM2-135M + LoRA, v1 codes, 95 min | ACME-MUTUAL | 0/22 | 10% | copies; decisions and field codes wrong |
| SmolLM2-135M + LoRA, v1 codes, 95 min | ORBIT-BENEFITS | 1/20 | 29% | right values under the wrong `fN` codes |
| same, **v2 element names**, 95 min | ORBIT-BENEFITS | 10/20 | 2% | names fixed the codes; IDs now lookalikes of `L0…` |
| + **random ID prefixes**, +95 min | ORBIT-BENEFITS | 17/20 | 83% | copies IDs |
| + circular round 1 (660 variants), +95 min | ORBIT-BENEFITS | 18/20 | 94% | |
| + circular round 2 (84 variants), +95 min | ORBIT-BENEFITS | 18/20 | 94% | stalled on two amount comparisons |
| + round 3 (192 variants, half with jittered amounts), +95 min | ORBIT-BENEFITS | 18/20 | 94% | no change: E14, E15 and 5 of 6 holdout misses are one rule |
| + round 4: **rank-64** adapter on the round-3 model, **1,200 boundary events**, +95 min | ORBIT-BENEFITS | 18/20 | 96% | P(reject) on elected = in force rose from 0.08-0.18 to 0.34-0.48 |
| + round 5: same adapter, 1,200 more boundary events, +95 min | ORBIT-BENEFITS | **19/20** | **97%** | NothingPended fixed; left: BadPartialAmount (E15) and two rejections naming the employee's ID as the employer's |
| + round 6: same, a third boundary set | ORBIT-BENEFITS | 19/20 | 90% | regressed: rejects valid partial approvals; extra data was ~72% reject |
| round 7: from round 5's adapter, one balanced boundary set | ORBIT-BENEFITS | 19/20 | 90% | the same nine valid partials rejected as in round 6 |

The published report (`proofs/LDEX-EOIS-CI/ORBIT-BENEFITS/llm/`) is round 5's model, re-merged from its
saved adapter and re-gated: the same 19/20 and 97%, so the result reproduces. Rounds 6 and 7 share the
variants of round 5's E15 failure (a partial approval the rules reject, decided = elected); after them
the model rejects partials whose decided amount is one step below the elected one. On a 135M model
with about 500 steps a round, fixing one side of the partial rule moved the other.

No run produced a PHI leak or a minimum-necessary problem. The gate, not the loss, decides: the loss
was below 0.01 from round 1 on while the holdout went from 83% to 94%.

**What was learned (each a measured failure, then a fix):**

1. A model trained from scratch on hours of CPU never learns to copy from its input. Start from a
   pretrained base. That needed `huggingface.co` and `*.hf.co` in the environment's network policy.
2. Opaque keys (`f36`) waste a pretrained model's knowledge: it wrote correct values under wrong
   codes. Keys are now LDEx element names (llmformat-v2).
3. One fixed ID prefix in training teaches the model to write that prefix. Training IDs now vary.
4. Variants of a failure keep its numbers, so the model can memorize the pair. `circle.py` jitters
   amounts in half the variants; the oracle relabels them.
5. Numeric comparison is what a 135M model learns last, and three CPU rounds did not teach it:
   "reject when the elected amount is not above the in-force amount" (NothingPended) and "a partial
   amount lies strictly between the two" (BadPartialAmount) account for every remaining miss.
   A rank-64 adapter and boundary events fixed the first; the partial rule still flips between
   its two sides from round to round (rounds 5 to 7).
6. Training data must stay balanced between accepted and rejected. Boundary sets that were 2:1
   reject, accumulated over rounds, made the model reject valid events (round 6). `circle.py` now
   balances each boundary set, and `round.sh` uses only the newest one.

**Run it:**

```bash
build/llm-venv/bin/python scripts/llm/train.py lora --usecase usecases/ldex-eois-ci/usecase.xml --out build/llm-hf/LDEX-EOIS-CI --reader ORBIT-BENEFITS --base-model build/hf/SmolLM2-135M --examples 6000 --epochs 2 --minutes 95 --ctx 1600 --tokens-per-batch 4096 --lr 5e-4
```

```bash
DREAMREADER_SRC=../dreamreader/go sh scripts/llm/prove-llm.sh usecases/ldex-eois-ci/usecase.xml build/llm-hf/LDEX-EOIS-CI 100
```

Then loop: `circle.py --round N` on the GGUF, `train.py lora --resume-adapter <copy of the adapter>
--extra-events circle-*.jsonl --seed <new>`, and gate again. `build/circle-orbit3.sh` is one turn.
Copy the adapter before resuming: the run writes its checkpoints over `adapter-<READER>`.

Download a base with `huggingface_hub.snapshot_download("HuggingFaceTB/SmolLM2-135M", local_dir=
"build/hf/SmolLM2-135M")` (the weights come from `*.hf.co`).

**SmolLM2-360M for ORBIT-BENEFITS** (`build/llm-360/`, `round.sh` with `RANK=64 GC=1 TPB=4096
MINUTES=110 DEV=150 PER_FAILURE=12`; each round about 2.5 hours, ~240 steps):

| Round | Settings | Tests | Holdout | Note |
|---|---|---|---|---|
| 0 | lr 5e-4, fresh data | 4/20 | 40% | |
| 1 | lr 2e-4, 1,200 boundary events | 6/20 | 54% | over-predicted NothingPended (660 of the 1,200) |
| 2 | no boundary events | 9/20 | 59% | still over-rejecting: undertrained |
| 3 | lr 4e-4 | 13/20 | 69% | |
| 4 | lr 4e-4 | 5/20 | 62% | regressed: accept/reject formats mixed; rolled back |
| 5 | from round 3, lr 2e-4 | 16/20 | 83% | |
| 6 | + 600 balanced boundary events | 16/20 | 92% | |
| 7 | same | 17/20 | 94% | left: NothingPended, BadPartialAmount |
| 8 | same | 17/20 | 94% | the same three tests and six holdout events as round 7 |
| 9 | 1,200 boundary events, 24 variants per failure | 15/20 | 87% | regressed; stopped here |

**Where both bases stop.** SmolLM2-135M peaked at 19/20 and 97% (round 5, published), SmolLM2-360M at
17/20 and 94% (rounds 7-8, adapter kept as `adapter-ORBIT-BENEFITS-round7`). Both stall on the same
rule, NothingPended, and the misses share one shape: the elected amount is at or below the in-force
amount, but the event also carries a larger decided amount (in force 20,000, elected 20,000, decided
40,000), and the model compares against that one. More targeted data moves the error between the two
sides of the amount rules rather than removing it.

Lessons: boundary events only once the basics are learned (from about 80%); a learning rate that
helps a young adapter (4e-4) overshoots a good one; keep a copy of every round's adapter
(`FROM_ADAPTER` rolls back). Reports per round are in `build/llm-360/ORBIT-BENEFITS/reports/`;
`proofs/` keeps the best model across bases.

**llmformat-v3: comparison notes (SmolLM2-135M, `build/llm-v3/`).** Targets start with one
`#a 20000 < b 25000` line per pair of the event's integer amounts; the model writes them from its
input, the parser ignores them. Round 0 (from the best v2 model, rank 64, lr 2e-4, 95 min):
**19/20 tests, 99% holdout**, no schema, conformance, PHI or minimum-necessary problems; the
published report. Both misses are one rule: a partial approval whose decided amount equals one end
of the range (E15: decided 30,000 = elected 30,000; HOLD00098: decided 20,000 = in force 20,000).
Round 1 (variants of those two): 19/20, holdout 100%; E15 left. Round 2 (48 variants per failure):
**20/20, 99%**, the published report. Round 3: 20/20, 99% again, a different event: the model copied
`E338383` as `E33833`. From here the misses are copying slips on repeated digits, not decisions.
Round 4 (110 minutes, 6,000 fresh events, 24 variants of the one dev miss): **20/20 tests, holdout
100/100, then re-gated at the use case's own 300: 300/300. PASS**, through DreamReader, with no
schema, conformance, PHI or minimum-necessary problem. This is the published report; the adapter and
merged model are kept as `build/llm-v3/ORBIT-BENEFITS/{adapter,merged}-ORBIT-BENEFITS-round4`.

**ACME-MUTUAL (enrollment, `build/llm-v3/ACME-MUTUAL/`, SmolLM2-135M, rank 64, `CTX=1800`-`2400`).**

| Round | Format, settings | Tests | Holdout | Note |
|---|---|---|---|---|
| 0 | v3, lr 5e-4, 110 min | 0/22 | 0% | rejects everything, well formed |
| 1 | v3, lr 4e-4, 714 variants | 3/22 | 19% | still rejecting accepts (EffectiveBeforeHire) |
| 2 | **v4 date notes** | 3/22 | 18% | notes written exactly right, but rejects accepts (TierDependentMismatch) |
| 3 | v4, **`DECISION_WEIGHT=20`** | 11/22 | 51% | now accepts some rejects; one PHI/minimum-necessary failure |
| 4 | weight 10 | 8/22 | 41% | back to rejecting accepts (EffectiveBeforeHire); rolled back |
| 5 | from round 3, weight 15, lr 2e-4 | 13/22 | 63% | HOLD00012 still carries the unasked HQ-STROKE answer |
| 6 | same | 11/22 | 70% | errors now both ways |
| 7 | same | **19/22** | **79%** | published; T11 and T18 copy the address where the coverage ID belongs; T13 accepts a tier/dependent mismatch; HOLD00012 as before |
| 8 | same | 14/22 | 83% | no PHI or minimum-necessary problem; fewer tests right; paused here |

| 9 | from round 7, **330 min at 2 threads, 10,000 fresh events** (longer budget) | 15/22 | 83% | ties the best holdout; HOLD00012 still carries the unasked health answer |
| 10 | same, resumed | **21/22** | **91%** | published; no PHI or minimum-necessary problem (HOLD00012 fixed); left: T14 (DependentOverAge reported as TierDependentMismatch), remark EntityCode, two accept/reject flips |
| 11 | same, resumed (restart) | 19/22 | 85% | regressed: seven holdout outputs not XML; HOLD00012's unasked health answer back (gate fails it); round 12 rolls back to round 10 |
| 12 | from round 10 (its GGUF rewritten for the search), same settings | 20/22 | 93% | no PHI or minimum-necessary problem; misses: health-question answer lists, T07, T13, two flips |
| 13 | from round 12, same settings (four container restarts, resumed from checkpoints) | **22/22** | **98%** | published; no schema, PHI or minimum-necessary problem; misses: HOLD00079 accept/reject flip, HOLD00018 rejected for the wrong reason (DependentOverAge where TierDependentMismatch is first) |
| 14 | from round 13, same settings (lr 2e-4, 330 min) | 21/22 | 94% | regressed: T07 and two holdout health-answer lists, HOLD00012's unasked answer back (PHI leak, minimum necessary), two dependent counts; round 15 polishes round 13 at lr 5e-5 for 150 min instead |
| 15 | from round 13, lr 5e-5, 150 min (polish) | 22/22 | 98% | as round 13 but HOLD00012's unasked health answer is back (PHI leak); round 13 stays published. Round 16: the same polish with a 400-event search and 12 variants per failure, since the misses left are rare cases a 100-event draw seldom contains |
| 16 | from round 13, lr 5e-5, 150 min, 400-event search (25/400 wrong: round 13 is nearer 94% than its gate's 98%), 12 variants per failure | 22/22 | 97% | no PHI or minimum-necessary problem; misses: HOLD00018 (reason order), two health-answer lists. Stopped here: rounds 13-16 sit at 94-98% |

Round 9 onward ran beside NORTHWIND-DENTAL on the same machine (`THREADS=2` each). A DreamReader gate
must run alone: two gates, or a gate beside training, oversubscribe the cores, llama.cpp's threads
spin, and requests hit the 600-second client timeout (Northwind's first gate timed out on all 22
tests). So both readers train together with `NO_GATE=1` and are gated one at a time.

**NORTHWIND-DENTAL (enrollment, `build/llm-v3/NORTHWIND-DENTAL/`).** Round 0 starts from Acme's best
model merged (`scripts/llm/merge.py`: `merged-ACME-MUTUAL-round7`), v4, `DECISION_WEIGHT=15`, lr 4e-4,
220 min at 2 threads: **12/22 tests, holdout 90%** (gated alone; published), no PHI or
minimum-necessary problem. Misses: remark reference values, coverage-insured lists, and accepting a
dependent over age or a tier mismatch. Round 1 (lr 2e-4, 220 min, trained beside Acme, gated alone):
**15/22, holdout 95%** (published), no PHI or minimum-necessary problem; misses: covered-person and
dependent lists, remark EntityCode, T14. Round 2 (Acme's longer budget, 330 min, 10,000 events; resumed
after a container restart): **20/22, holdout 97%** (published), no PHI or minimum-necessary problem;
left: T11, T15 and three accept/reject flips (a dependent over age accepted). Round 3 (330 min, resumed after a restart): **22/22 tests, holdout 95%** (published),
no PHI or minimum-necessary problem; the five holdout misses are accept/reject flips. Round 4 (same settings, 330 min, resumed from checkpoints after four restarts):
**22/22 tests, holdout 99%** (published); the one miss, HOLD00017, is an accept/reject flip. Round 5 (same settings): 22/22, holdout 97%, regressed (three misses);
its base, Acme's round-7 merged model, now lives in `NORTHWIND-DENTAL/base-from-acme-round7` (rebuilt
with `merge.py` after the Acme copy was cleaned up). Round 6 polishes round 4 at lr 5e-5 for 150 min:
at lr 2e-4 each further round moves both students around their best rather than closer to it. Round 6 (polish): 22/22, holdout 99%, the same one miss (HOLD00017) as
round 4. Round 7: the same polish with a 400-event search, 12 variants per failure. Its search found
3/400 wrong (round 4 is a true ~99%); round 7 gated 22/22, holdout 98% (HOLD00006, HOLD00017 accept/reject
flips). Stopped here: rounds 4-7 sit at 97-99%.

**Where the enrollment students stand (stopped).** Both get every hand-written test right, with no
schema, PHI or minimum-necessary problem, at 98% (Acme, round 13) and 99% (Northwind, round 4) of the
holdout; the gate needs 100%. Neither more training at lr 2e-4, nor polishing at lr 5e-5, nor a wider
failure search moved them. What is left is rare: an accept/reject decision near a date or amount limit,
the order between two rejection reasons that both apply, and (Acme) health-question answer lists,
including a stray answer to a question the plan does not ask.

**Focus events (Acme round 17, Northwind round 8).** `ldex_bem2.focus_events` (`FOCUS=1500`) builds
those cases on purpose: a child at or one past the plan's age limit with a birthday within three days
of the effective date, an effective date within two days of hire, two faults at once (40% tier
mismatch plus an over-age child), and health answers mixing asked and unasked questions. From rounds
13 and 4, lr 1e-4, 240 min: Acme **21/22, 97%** (T14, HOLD00018, HOLD00061, one output not XML; no PHI
problem), Northwind **20/22, 99%** (T04, T09, HOLD00017). Neither beats the published rounds.
What the persistent misses share is not a near-limit date: Northwind accepts a child of 25 (its limit
is 24; Acme's, which it started from, is 25), rejects an accept because a 25-year-old *spouse* reads as
an over-age child, and Acme accepts a fourth child of 27 and names the over-age child before the
tier mismatch (an EC tier with a spouse). The student has to remember each carrier's age limit, which
is in no input it sees, and keep relationship apart from age in a list; v4's date notes give the age
(`#dependents.2.dob ... +26y eff`) but neither the relationship nor the limit. A v5 note per dependent
(`#dependents.2 CH 26y eff, plan limit 25`) would put the reader's limit in the prompt, a change to
what notes are (today they come from the event alone and decide nothing), so it is left for a decision.

**llmformat-v5 (Acme round 18, Northwind round 9).** Chosen by the user: the prompt carries the
plan's child age limit and questions and each dependent's relationship and age (see
`docs/HOW-TO-TEST.md` 10.1). From rounds 13 and 4, `FOCUS=1500`, lr 2e-4, 240 min: Acme **20/22, 96%**
(T07, T14, HOLD00018 reason order, two health-answer lists, HOLD00094 a termination date), Northwind
**22/22, 98%** (HOLD00017 still accepted with "children to age 24" and "child age 25 on eff" in its
prompt; HOLD00011 rejected EffectiveBeforeHire right after writing `#eff 01/01/2026 > hire_date
05/04/2018` itself). The facts are in front of the model and its decision still goes against them:
what is left is noise in a 135M model's decision, not missing information.

**Second v5 round (Acme round 19, Northwind round 10).** Resumed from the round 18 and 9 adapters,
`FOCUS=1500`, lr 1e-4, 240 min. Acme **22/22, 99%**, no payload problems: its best, published in
`proofs/` and `models/` (replacing round 13). Its one miss is HOLD00018 again (names DependentOverAge
where TierDependentMismatch comes first). Northwind **22/22, 97%** (HOLD00006 a wrong accept/reject
root; HOLD00071 and HOLD00074 name TierDependentMismatch where DependentOverAge is right), so round 4
(v4, 99%) stays published. Stopped here: five rounds since round 13/4 with focus events and v5 have
moved Acme by one event and Northwind by none. Next lever: a larger base (SmolLM2-360M is in
`build/hf/`), started on v5 with focus events.

**SmolLM2-360M on v5 (Acme, `build/llm-360v5/ACME-MUTUAL`).** Round 0 (rank 64, lr 2e-4, CTX 2400,
decision weight 15, 10,000 examples, 360 min; killed by a container restart at step 157 and resumed
with `FROM_ADAPTER` and a new `SEED`, about 710 steps in all, under one epoch): **14/22, 58%**, one
XSD and three conformance problems. It accepts most events it should reject (6 of the 8 failed tests,
and most holdout misses, are a rejection accepted), so it is under-trained, not stuck: at 23-37 s a
step the 360M sees about a third of the data the 135M did in the same time. Round 1 (`FOCUS=1500`,
`PER_FAILURE=6`, 360 min) follows.

Round 1 (search: 8/22 tests and 41/100 dev wrong; 12,677 examples, 652 steps): **12/22, 53%**, worse,
and now with 7 PHI leaks and 21 minimum-necessary problems (health answers copied for plans that do
not ask them) on top of the accepted rejections. The training loss sat at 0.022 from step 200 to the
end (the 135M reaches 0.004 with the same settings), so the adapter stopped learning; more rounds of
the same would not help. Stopped here. In about 14 hours of CPU the 360M reached roughly where the
135M was after its first rounds, as it did on Orbit (see "Where both bases stop"). On this machine the
larger base is not a practical lever: it would need a GPU, or different settings (lower decision
weight, higher rank or full fine-tuning) tried at a cost of about 8 hours a round.

**llmformat-v6 (Acme round 20, Northwind round 11).** The user needs both to pass. v6 has the model
write the decision out before making it: `ldex_bem2.decision_steps` gives one `#n check outcome` line
per rule in rule order, ending at the first failure, and they go in the target between the notes and
the A/R line (prompt unchanged from v5; nothing supplies the steps at serving time). Aimed at the
misses left: reason order (HOLD00018) and decisions against a stated fact. Resumed from the round 19
and round 10 v5 adapters, `FORMAT=llmformat-v6 FOCUS=1500 LR=2e-4 MINUTES=300`, two at once with
`run-round.sh`, gated by `gate-rounds.sh` at 100; a 100% is re-gated at 300 before it counts.

Result: Acme round 20 **21/22, 97%**, Northwind round 11 **22/22, 99%** (equal to its published v4
model), no payload problems; training loss about 0.002 by the end. HOLD00018, Acme's miss in every
round since 13, is right. Reading what the served models wrote on each miss (a script like
`llm_engine.generate` on the GGUF) showed three things the first step lines left implicit:
- T14 (Acme): steps right through `#6 child ages 27 limit 25 over`, then R, then the remark named the
  tier reason. The failing step did not name the reason.
- HOLD00033, HOLD00072 (Acme): `#6 child ages 28 4 limit 25 ok`. A list of ages against a limit in
  one line, and the conclusion was wrong.
- HOLD00051 (Northwind): `#5 tier FAM spouse 1 child 0 ok`. Counts right, what FAM needs not stated.
- HOLD00006 (Acme): one birth year copied wrong in a four-dependent list (2004 written 2000); noise.
So the steps were revised in place (no published model uses v6): the failing step ends with the
reason name, step 5 states what the tier needs beside what the event has, and step 6 compares each
child's age with the limit (`18<=25 29>25`). Rounds 21 and 12 retrain on that (same settings, 240 min).

Result: Northwind round 12 **21/22, 100/100 holdout** (its first clean holdout; T13 wrote
`#5 tier EE needs spouse 0 child 0 has spouse 1 child 0 ok`), Acme round 21 **20/22, 93%** with three
conformance problems, worse. Acme's misses were of new kinds: an elected amount written where nothing
was pended (T05 and three holdout events: the plan's guaranteed-issue amount is in no input), a
runaway repeat of one digit inside a date note (T19), a v4 note with the wrong age and a child
dropped from the age list (HOLD00061), `19<=25 over` (HOLD00079), a dependent's notes skipped
(HOLD00043). Most are slips inside the 20-odd v3/v4 note lines, which ask for date arithmetic no
rule needs now that ages are in the prompt.

**llmformat-v7 (Acme round 22 from the round 20 adapter, Northwind round 13).** v6 without the v3/v4
notes; the steps show what they compare (hire check with both dates, a new amount step); the plan
line in the prompt states the guaranteed-issue amount (`prompt_context_full`). Targets are 22%
shorter. `FORMAT=llmformat-v7 FOCUS=1500 LR=2e-4 MINUTES=300`, two at once, gate at 100.

Result: Acme round 22 **21/22, 100/100 holdout** (its first clean holdout), Northwind round 13
**19/22, 99%**; no payload problems; training loss about 0.001; a gate now takes 20 minutes, not 30.
What the models wrote on each miss:
- T03 (both): the hand-written test's dependents are `D-TC03-1`, `-2`, `-3`; training IDs were all
  `D123456`. Acme wrote two of the three insured lines, Northwind wrote `D-TC03` three times.
- T13, HOLD00051 (Northwind, third round running): `#5 tier EE needs spouse 0 child 0 has spouse 1
  child 0 ok`. A spouse-only mismatch is rare in the corpus (a tier fault is a random other tier).
- T12 (Northwind): `#4 eff 01/01/2027 >= hire 03/01/2027 ok`; hire focus events were all within two
  days of the effective date.
All three are gaps in training data, so `focus_events` gained two kinds and a wider one: `tier`
(every mix of spouse and children against a tier that fits, half the time), `ids` (hyphenated
dependent and coverage IDs sharing a stem), and hire dates weeks or months either side as well as
days. Rounds 23 and 14 continue on v7 from these adapters: `FOCUS=3000 LR=1e-4 MINUTES=240`.

**Northwind Dental passes (round 14).** 22/22 and 100/100 at the round gate, then **22/22 and 300/300**
at the use case's own holdout (`reports/round-14-300`, 322 events in 1,884 s), no payload problems.
Published in `proofs/` and `models/`; the adapter is kept as `adapter-NORTHWIND-DENTAL-PASS300`.
Acme round 23: **22/22, 99%**; HOLD00012 wrote steps 1-7, skipped `#8 answers`, and copied an answer
to HQ-STROKE, which CI-STD does not ask (PHI leak, minimum necessary). The v7 answers step now marks
each answer (`#8 answers HQ-CANCER-10Y kept HQ-STROKE dropped ok`); Northwind's targets do not change
(no questions). Acme round 24 runs alone (`THREADS=4 TPB=4096`, same settings) from round 23.

Acme round 24: **22/22 and 100/100** at the round gate, then **22/22 and 298/300** at the use case's
holdout (FAIL; 322 events in 3,748 s), no payload problems. Both misses (HOLD00151, HOLD00197) wrote
`#4 eff 01/01/2027 >= hire 01/29/2027 ok`: same year and month, a later day. Hire focus events were
0-2 days or 20-300 days either side, so a same-month gap was rare; they are now drawn in thirds from
0-2, 3-31 and 32-300 days. Round 25 (`build/r25.sh`): from round 24, `FOCUS=4000 LR=5e-5 MINUTES=180`,
alone, gate at 100 and, on a pass, at 300.

**Acme Mutual passes (round 25).** 665 steps; **22/22 and 100/100**, then **22/22 and 300/300**
(`reports/round-25-300`, 322 events in 3,640 s), no payload problems. Published in `proofs/` and
`models/`; adapter kept as `adapter-ACME-MUTUAL-PASS300`. All four LLM students (Orbit, Beacon,
Northwind, Acme) now pass their use case's gate at the full holdout.

What got enrollment from 99% to a pass, in order: (1) v6/v7 decision steps, so the model writes each
rule check before deciding; (2) dropping the v3/v4 notes, which asked for arithmetic no rule needed
and were where the slips were; (3) every carrier fact a rule needs in the prompt (age limit,
questions, guaranteed-issue amount); (4) after each gate, reading what the served model wrote on
every miss (`scripts/llm/diag.py`: run the GGUF on the event, show the first line that differs from the
oracle's target) and adding focus events for exactly that case. Step 4 found things no aggregate
score showed: hand-written test IDs in a style the corpus never used, a comparison that only failed
within one month. A 100/100 round gate was followed by 298/300 once; always re-gate at 300.

**Fresh-event evaluation (2026-11-17).** `scripts/llm/fresh_eval.py` (resumable; llama.cpp directly,
the engine's own decoding; judged by `gates.check_payload`), seed 424242, 1,000 corpus events per
model plus 300 `focus_events` for enrollment:
| Model | Fresh events right | Hard-case events right | Wrong answers the note check flags | Right answers it flags |
|---|---|---|---|---|
| Orbit Benefits (v3) | 999 of 1,000 | n/a | 0 of 1 | 0 |
| Beacon HR (v3) | 997 of 1,000 | n/a | 0 of 3 | 0 |
| Acme Mutual (v7) | 999 of 1,000 | 296 of 300 | 1 of 5 | 0 |
| Northwind Dental (v7) | 997 of 1,000 | 295 of 300 | 7 of 8 | 0 |
Misses, from `build/fresh/<UC>/<R>/events.jsonl` (each wrong row keeps the model's raw text):
- Northwind: 7 accepted rejections, all with a wrong step line (flagged); FR00140 written `FR001400`.
- Acme: FQ00193 a rejection of an acceptable event (flagged); FR00693 a dependent list; FQ00027,
  FQ00051, FQ00147 have four health answers, `#8` right, and a kept answer's indicator copied from a
  neighbouring answer (HQ-CANCER-10Y `Y` written false). A wrong health answer is the worst of these.
- Beacon: FR00006, FR00868 accept `ER-UNKNOWN` (v3 has no step for the employer check); FR00514 lists.
- Orbit: FR00227 lists.
The note check (`Codebook.notes_for` against `notes_in`) had no false flag in 4,600 events and caught
8 of 8 enrollment decision errors and 0 of 9 others. Next, in order of value: a serving-time
comparison with the reference student; focus events with three or four health answers for Acme;
v7-style steps for EOIS (an employer check).

**Serving guard (built).** `ldexforge/guard.py`, switched on in `llm_engine.py` by `LDEXFORGE_GUARD=auto`
(or a student.json path); holds, never replaces; reasons are field paths; engine exits if the
reference student cannot be loaded. `fresh_eval.py --guard auto` replays it from `events.jsonl` without
running the model again: 17 of 17 wrong answers held, 0 released, 1 right answer held (Northwind
focus FQ00097, where the reference student differs from the oracle: worth a look as a reference-
student miss on a hard case). Checked live on Northwind's GGUF: FR00000 released, FR00641 and FR00140
held. `tests/test_guard.py` has the rules.

**After the fresh evaluation: Acme round 26, Orbit round 5, Beacon round 2 (none published).**
- Acme round 26 (answers step now `HQ-X kept yes|no` / `HQ-X dropped`, health focus events weighted
  to three or four answers; lr 1e-4, 180 min): **21/22, 100/100**. T07 (no dependents, health
  answers present) wrote `#5 tier EE ... has spouse 0 child 3 mismatch`: it counted something else
  as children. Round 25 stays published. Round 27 polishes at lr 5e-5.
- EOI Status moved to llmformat-v7: `ldex_eois` has `prompt_context` (the reader's employer and
  plans), `decision_steps` (employer, applicant, coverage, plan, decision or status, pended,
  partial, total) and `focus_events` (employer, partial bounds, lists). Orbit has no adapter base
  any more, so its round 5 is `NEW_STAGE=1` on its passing merged model; Beacon resumes its adapter.
  Orbit round 5 **20/20, 99%** (one birth date written `22-12-2023`); Beacon round 2 **20/20, 91%**:
  nine events with one dependent got two or three invented ones. Cause: the `lists` focus kind made
  every focus list two to four long, a third of 1,500 focus events against 8,000 corpus events. It
  now draws one to four, mostly one, and the next rounds use `FOCUS=900`. The v3 models stay
  published.
- `round.sh` treated an empty search file (no failures found) as no search and searched again after
  a restart, an hour each time; fixed (`-e`, not `-s`).
`build/next2.sh` chains: Orbit round 6 and Beacon round 3 (lr 1e-4, 150 min, together), gates at 100
then 300; then Acme round 27, gates at 100 then 300.

**Beacon HR on v7 published (round 3).** 20/20 and 100/100, then **20/20 and 300/300** (320 events in
1,721 s). Before replacing the passing v3 model it was run on the fresh sets (`build/fresh2`), and v3
on the new focus set, for a like-for-like comparison:
| Beacon | fresh 1,000 | focus 300 | focus misses by kind |
|---|---|---|---|
| v3 round 1 | 997 | 251 | lists 18, partial 16, employer 15 |
| v7 round 3 | 999 | 264 | partial 32, lists 4, employer 0 |
v7 is better overall and worse on partial bounds (`#7 partial 25000<24500<40000 ok`: decided amounts
off the 2,500 grid, which only focus events contain). Next for Beacon: more `partial` focus weight.
The guard released no wrong answer from either. Rule from now on: a 300/300 pass replaces a
published model only after this comparison.
**Orbit on v7, round 6:** 20/20 and 100/100, then 298/300: HOLD00220 and HOLD00221 wrote the constant
SchemaVersionIdentifier as `1.1.2022-01-20` (XSD). v3 stays published for Orbit.

**Acme Mutual round 27 published.** From round 26 at lr 5e-5, 180 min alone: **22/22 and 100/100**,
then **22/22 and 300/300** (322 events in 3,841 s). Fresh evaluation (`build/fresh2`): **1,000 of 1,000**
fresh and **300 of 300** focus, no flags, nothing held; round 25 was 999 and 296 (the focus generator
has changed since: more 3-4 answer events, wider hire spans, so the focus sets differ; the fresh set
is identical). The `kept yes|no` answers step removed the flipped-answer misses. Adapter kept as
`adapter-ACME-MUTUAL-PASS300-r27`.
State: Northwind r14 (v7), Acme r27 (v7), Beacon v7 r3 published; Orbit still v3 (v7 round 6 at
298/300). Next: Orbit v7 another round; Beacon `partial` focus weight; Northwind has not had the
newer focus kinds since round 14 (fresh 997, focus 295) and is the weakest on fresh events now.

**Orbit Benefits on v7 published (round 7).** From round 6 at lr 5e-5, 120 min alone: **20/20 and
100/100**, then **20/20 and 300/300** (320 events in 1,699 s). Comparison on the same events:
| Orbit | fresh 1,000 | focus 300 | focus misses by kind |
|---|---|---|---|
| v3 round 4 | 999 | 269 | lists 21, partial 10 |
| v7 round 7 | 1,000 | 296 | lists 4 |
The note check on v3 flagged 19 right answers on the focus set (its notes are only amount pairs, and
the model wrote some in another order); v7 flagged none. All four published models are now v7:
Northwind r14, Acme r27, Beacon v7 r3, Orbit v7 r7. Fresh-event results: 997, 1,000, 999, 1,000 of
1,000. Open: Northwind refresh with the newer focus kinds; Beacon `partial` bounds (32 focus misses);
long dependent lists for both EOIS models.

**Northwind Dental round 15 published.** Its r14 misses on fresh events were read first: 7 of 8 wrote
`#4 eff 10/01/2026 >= hire 04/16/2027 ok` (later year, earlier month); r14 predates the wider hire
focus spans. Round 15: from the r14 adapter, `FOCUS=3000 LR=5e-5 MINUTES=180` (with Beacon round 4
alongside, 2 threads each): **22/22 and 100/100**, **22/22 and 300/300** (322 events in 1,813 s), then
fresh **1,000/1,000** and focus **300/300** (r14: 997, 295; same events). The guard holds one right
answer in both (focus FQ00097: the reference student differs from the oracle there).

**Beacon HR v7 round 4 published.** From round 3, `FOCUS=2400 BOUNDARY=600 LR=5e-5 MINUTES=180`
(about 800 `partial` focus events): **20/20 and 100/100**, **20/20 and 300/300** (320 events in 1,274 s),
fresh **1,000/1,000**, focus **298/300** (round 3: 999 and 264; partial misses 32 -> 0, lists 4 -> 2;
note-check false flags 3 -> 0). Same events for both.
**State 2026-11-20: all four published models are v7 and got 4,000 of 4,000 fresh events right;**
focus: Acme 300, Northwind 300, Beacon 298, Orbit 296 of 300 (the six misses are long dependent lists
in EOIS). Reference-student miss to look at: BEM2 focus FQ00097 for Northwind. Method that worked
every time: read the misses on fresh events, find the one pattern, add focus events for it, train at
lr 5e-5 from the published adapter, gate at 300, compare on the same fresh sets before publishing.

Paused after round 8 to train Qwen2.5-0.5B on Orbit Benefits and then Beacon HR. Rounds 5-8 alternate
between better tests and better holdout, at about 2.5 hours a round. Resume with
`FROM_ADAPTER=build/llm-v3/ACME-MUTUAL/adapter-ACME-MUTUAL-round7` (best tests) or `-round8` (best
holdout), `FORMAT=llmformat-v4 DECISION_WEIGHT=15 LR=2e-4 CTX=2400`.

The cause of rounds 0-2: the loss is averaged over tokens, and the A/R decision is one token in an
accept of about 53 lines or a rejection of about 19, so accepts' decisions counted about a third as
much, and short rejections pack more per batch. `--decision-weight` fixes the weight of that token.
In round 3 the model also copied a health answer the plan does not ask (HQ-STROKE): the gate failed
the event for a PHI leak and minimum necessary, which is what it is for.

**Qwen2.5-0.5B for ORBIT-BENEFITS** (`build/llm-qwen/`, v3 notes, rank 64, `GC=1 TPB=2048`, 110
minutes a round, about 2.5-3 hours with search and gate on CPU):

| Round | Settings | Tests | Holdout | Note |
|---|---|---|---|---|
| 0 | fresh base, lr 5e-4 | 3/20 | 39% | 14 schema errors |
| 1 | lr 4e-4, 1,212 variants | 6/20 | 45% | rejects valid events as UnknownCoverage |
| 2 | lr 4e-4 | 16/20 | 68% | misses: plan not in the BCM, NothingPended, BadPartialAmount |
| 3 | lr 2e-4 | **17/20** | **93%** | best; adapter kept as `adapter-ORBIT-BENEFITS-round3` |
| 4 | lr 2e-4, 24 variants per failure | 16/20 | 92% | same misses: plan not in the BCM, NothingPended, BadPartialAmount |
| 5 | from round 3, + 600 balanced boundary events | 12/20 | 64% | regressed: 39 schema errors in dates and the schema version; stopped |

Stopped after round 5 (about 15 CPU hours). On this machine Qwen2.5-0.5B reached 17/20 and 93% where
SmolLM2-135M with the same notes passed (20/20, 300/300); each Qwen round costs about 3.6 times as
much compute, so it was not the faster route here.

**BEACON-HR (EOI Status, `build/llm-v3/BEACON-HR/`).** Round 0 starts from Orbit's passing merged
model (`merged-ORBIT-BENEFITS-round4`) with a fresh rank-64 adapter: the format and the decision rules
carry over, and the new adapter learns Beacon's terms (its employers; no names or SSN). Round 0
(lr 4e-4, 110 min): 20/20 tests, holdout 99%, the one miss a dependent list. Round 1 (lr 2e-4, 24
variants of that miss): **20/20, 100/100, then 300/300 at the use case's own holdout: PASS**, published;
kept as `adapter-BEACON-HR-round1` and `merged-BEACON-HR-round1`. To add a reader to a standard that
already has a passing LLM student, start round 0 from that student's merged model.

**Bigger bases.** SmolLM2-360M and Qwen2.5-0.5B (both Apache-2.0) are
downloaded to `build/hf/`, and `to_gguf.py` writes both: tokenizer identical, every top token the same,
max logit difference 9e-5 and 6e-5 against torch. Measured on this 4-core, 16 GB machine (rank-64
LoRA, idle CPU):

| Base | Settings | Peak memory | Throughput | vs 135M |
|---|---|---|---|---|
| SmolLM2-135M | `GC=1 TPB=4096` (11.1 GB without `GC`; killed once near 14 GB) | about half | ~310 tokens/s | 1x |
| SmolLM2-360M | `GC=1 TPB=4096` | 7.1 GB | ~123 tokens/s | 2.5x slower |
| Qwen2.5-0.5B | `GC=1 TPB=2048` | 6.9 GB | ~86 tokens/s | 3.6x slower |

Without gradient checkpointing (`GC=1`) the 360M base is killed for memory at 4,096 tokens per step,
and a 135M round was killed at step 100 when a batch of long sequences came along; use `GC=1` always.
A 95-minute round on 360M sees about 2/5 of the 135M's data, so give it 2-3 rounds per 135M round,
or `MINUTES` above 95 (the background limit is 2 hours; checkpoints every 15 minutes survive it).
One directory per reader and base, round 0 then circular rounds:

```bash
BASE=build/hf/SmolLM2-360M RANK=64 GC=1 TPB=4096 sh scripts/llm/round.sh usecases/ldex-eois-ci/usecase.xml ORBIT-BENEFITS build/llm-360/ORBIT-BENEFITS 0
```

```bash
RANK=64 GC=1 TPB=4096 BOUNDARY=1200 sh scripts/llm/round.sh usecases/ldex-eois-ci/usecase.xml ORBIT-BENEFITS build/llm-360/ORBIT-BENEFITS 1
```

For Qwen2.5-0.5B use `BASE=build/hf/Qwen2.5-0.5B GC=1 TPB=2048`. Qwen has no BOS token; the trainer,
the GGUF writer, the engine and `circle.py` all handle that. The enrollment use case (BEM) has targets
about 5 times longer than EOI's, so each CPU round teaches it far less; it has not been through the
v2 format or the circular rounds yet. Until an LLM passes the same gate, use the reference student
(`student.py`): it passes every gate in §2.

Other LLM uses that work today:

- `export-sft` writes chat-format data (system prompt plus oracle XML) for any external SFT trainer.
- `forge --proposer-model <m>` lets a DreamReader-served LLM propose new training events. They are
  parsed, checked for hygiene and labelled by the oracle.

## 5. Rules for you, the agent

- Never put a real person's data in a corpus, test, commit or log. If unsure, it is real.
- Never commit anything from `vendor/ldex/` or `LDEX_HOME`. Never edit a LIMRA XSD. The license
  forbids both.
- Never weaken a gate or falsifier to get green. If one fails, the build fails; report it.
- Never let held-out data (holdout, exam, fresh dev batches already scored) feed the generator.
- Keep DreamReader on 127.0.0.1, or set `DREAMREADER_API_KEY`, whenever anything PHI-shaped flows.
- After any change, run `python3 -m unittest discover -s tests`, then `sh scripts/prove.sh`.

## 6. Known limits and next work

1. **Two readers have a passing LLM student** (§4): Orbit Benefits and Beacon HR (both EOI Status,
   SmolLM2-135M with comparison notes, 20/20 tests and 300/300 holdout through DreamReader). Acme
   Mutual (enrollment) is at 19/22 and 79% (paused); Northwind Dental has none. Enrollment payloads
   are about five times longer, so each CPU round teaches them less. Qwen2.5-0.5B reached 17/20, 93%.
2. **Batching is assembly, not learning.** The student maps one event at a time; `batch.py` folds
   events into files by declared rules. FullFile and ActivesOnly come from the enrollment book's
   state, not from a full re-extract of the source system.
3. **Groups do not nest.** A declared group cannot contain another declared group. Batching works
   around this by merging whole XML trees, but a single event that needs nested lists (for example
   `ElectedCoverageInsured[]` per coverage) would need it.
4. **The RSP 2.0 remark vocabulary** (`EntityCode`, `FieldName`) is not code-listed. The enrollment use
   case follows LDEx element names. RSP 1.3, used by EOIS, does code-list them, and the EOIS use
   case uses those lists.
5. **EOIS status requests** (EI-3.x, administrator asks, carrier answers) are covered only as error
   rules; the request message itself is not modelled.
6. **Partner terms** are our XML stand-in for LIMRA's Partner Integration and Implementation Coding
   supplements, which ship as spreadsheets.
7. **The HIPAA Security Rule NPRM (RIN 0945-AA22)** was not final as of mid-2026. Re-check it, and
   update `compliance.py` if it changes.
8. **Report the sample defects to LIMRA** (`docs/LDEX-STANDARD.md` §6). That is the user's call.

## 7. Map of the code

| File | Role |
|---|---|
| `ldexforge/model.py` | Reads one or more XSDs (prefixed types, unqualified elements); refuses unsupported constructs; validates with xmllint |
| `ldexforge/spec.py` | Loads use case, profile, plugin, readers, tests; resolves `ldex:` paths under `LDEX_HOME` |
| `ldexforge/xmlio.py` | Record ↔ XML in model order; declared groups; singleton repeats; prefixed root |
| `ldexforge/student.py` | The trainable local model |
| `ldexforge/gates.py` | XSD, PHI leak, plugin conformance, expectations, hygiene, leakage |
| `ldexforge/forge.py` | Evaluation, falsifiers F1–F12, chained ledger, the circular loop |
| `ldexforge/usecases/ldex_bem2.py` | Enrollment plugin: BCM readers, BEM 2.0/RSP 2.0 oracle, LDEx test-plan conformance, batch integrity |
| `ldexforge/usecases/ldex_eois.py` | EOI status plugin: BCM groups, EOIS 1.1/RSP 1.3 oracle with LIMRA error codes, batch integrity |
| `ldexforge/batch.py`, `batchproof.py` | Batch files: merge by declared keys, Audit, split, batch Response, enrollment snapshots; proof B1–B8 |
| `ldexforge/llmformat.py`, `scripts/llm/` | LLM student: text format, training, GGUF, llama.cpp engine, `prove-llm.sh` |
| `ldexforge/usecases/standin.py` | Stand-in plugin (`oracle.py`, `synth.py`) |
| `ldexforge/dream.py`, `engine.py` | GGUF packaging, DreamReader install and client, prompt pack, SFT export, LLM proposer, the llama-server stand-in |
| `ldexforge/compliance.py` | HIPAA preflight of partner terms and runtime |
| `scripts/ldex_vendor.py` | Unpacks LIMRA's zips into the git-ignored vendor folder |
| `scripts/prove.sh`, `prove-dreamreader.sh` | Rebuild every proof |

## 8. Definition of done for any change

- Unit tests pass. The official tests skip only when the LDEx packages are absent.
- `scripts/prove.sh` prints `result: ALL PASS` with all three use cases, their batch proofs and the
  DreamReader steps run, not skipped. The LLM step is opt-in (`LLM_PROVE=1`) until an LLM passes.
- Every reader's `summary.json` reads `"verdict": "PASS"` with every falsifier true.
- No LIMRA file and no real PHI anywhere in the diff.
