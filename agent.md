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
| An LLM student, fine-tuned and served | `scripts/llm/`: tokenizer, Llama-architecture base, per-reader LoRA, GGUF writer checked against torch, llama.cpp engine under DreamReader, `prove-llm.sh`. Results in §4 |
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

**LLM students** (opt-in step, `LLM_PROVE=1`; reports in `proofs/<UC>/<READER>/llm/`): **FAIL**, 0/22 tests
and 0% of a 100-event holdout for both enrollment readers. Their outputs were schema-valid, free of
PHI and had no conformance problems, but the values were wrong. See §4.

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

## 4. The LLM student (built, fine-tuned, served, gated: and failing its gate)

**What runs, end to end (`scripts/llm/`, in `build/llm-venv`):**

| Step | Script | Status |
|---|---|---|
| Text format: a compact, lossless record (`code=value` lines), serialized to XML by the schema builder | `ldexforge/llmformat.py` | round-trips 100% (unit test) |
| Training data: fresh synthetic events labelled by the oracle, minus anyone the gate scores (F5, F6) | `scripts/llm/llm_lib.py` | done |
| SentencePiece tokenizer and a Llama-architecture base model trained from scratch (8.0M parameters) | `train.py base` | done; checkpoints every 15 minutes |
| PEFT LoRA fine-tune per reader (r=16, 583,680 trainable parameters), merged | `train.py lora` | done, both readers |
| GGUF export, checked against torch: tokenizer identical, top-token agreement 100%, max logit difference ≤ 0.09% of logit scale | `to_gguf.py` | done; `proofs/.../llm/gguf-check.txt` |
| llama.cpp engine (llama-cpp-python) that DreamReader starts like llama-server | `llm_engine.py` | done |
| Install in DreamReader, serve with API-key auth, gate with `eval-dream` | `prove-llm.sh` | done; `proofs/.../llm/eval.json` |

**The result:** FAIL, 0/22 tests and 0% holdout for ACME-MUTUAL and NORTHWIND-DENTAL. The model writes
well-formed records (zero schema, PHI or conformance problems) but has not learned to copy values
from its input: it emits IDs seen in training and misjudges accept versus reject. Measured on 30
held-out events after the base stage: 0 exact, 4.7% of fields right. Training loss fell from 4.3 to
0.37 in 110 CPU minutes and to 0.31 over a further 2 hours, with no sign of copying emerging.

**Why, and what fixes it.** A model trained from scratch has to discover copying from context
(induction) on its own, and that takes far more than hours of 4-core CPU. A small *pretrained* model
already copies. The build sandbox could reach PyPI only: Hugging Face, the Ollama registry and
GitHub release assets were blocked, and compiling llama.cpp from a downloaded source archive was
refused (`llama-cpp-python` from PyPI was used instead). With network access to a model host:

1. Download a small instruct model in Hugging Face format (Llama, Qwen or SmolLM family, 0.1–1.5B).
2. Run `train.py lora --base-model <dir>` per reader. It uses that model's own tokenizer. This path is
   written, but **unverified here**.
3. Convert with llama.cpp's `convert_hf_to_gguf.py`. `to_gguf.py` writes only the SentencePiece
   Llama models the base stage makes.
4. Serve and gate with `prove-llm.sh` (with a pretrained-model GGUF, `llm_engine.py` works
   unchanged), and keep the same rule: the gate, not the loss, decides.

Expect a pretrained 0.5B model to need tens of thousands of examples and a GPU to reach the
reference student's 100%. Until an LLM passes the same gate, use the reference student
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

1. **The LLM student fails its gate** (§4). The fix needs a pretrained base model, which needs
   network access to a model host.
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
