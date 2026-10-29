# agent.md: building and proving an LDEx-compliant local model with DreamReader

You are an agent picking up this repository. This file tells you what was built, how to reproduce
every proof, how to extend it to a new use case or reader, and what is still open. Read it fully
before changing anything. **Re-run the proofs before you trust them.**

---

## 0. Ground truths (read before you plan)

1. **LIMRA is not a healthcare data standard.** LIMRA (Life Insurance and Market Research Association)
   publishes **LDEx**, the data exchange standard for **workplace benefits**: enrollment, EOI, leave,
   and more. Health-plan enrollment between covered entities has its own HIPAA-mandated standard,
   **X12 834**. LDEx still carries PHI for products that are HIPAA health plans: dental, vision,
   hospital indemnity, specified-disease and critical illness. See `docs/RESEARCH.md` §1–3.
2. **The schema here is a stand-in.** `model/ldex-shaped-bem.xsd` follows LDEx's design (UML model,
   then XSD, then everything else). It does **not** use LIMRA's element names. The official XSD needs a
   free limra.com account and could not be reached from the build sandbox. `docs/OFFICIAL-SWAP.md`
   says how to swap it in.
3. **DreamReader serves models; it does not train them.** It is `inputloop/dreamreader`: a Go server
   that runs local GGUF models behind an OpenAI-compatible API on 127.0.0.1:11435. In this toolchain,
   training happens in `ldexforge`, or, for an LLM student, in a LoRA trainer. DreamReader serves the
   result, and the same gate is applied over its API.
4. **No real PHI, ever, in a corpus.** Every training and test person is synthetic. Falsifier F5
   enforces it. If someone hands you a real feed, it may be used only at inference, behind the gates,
   on a HIPAA-safeguarded machine. Do not train on it without a documented permission or
   de-identification, and then treat the weights as ePHI.

## 1. What exists

| Requirement | Where it is met |
|---|---|
| A.1 LIMRA as the fundamental context | `model/` (LDEx-shaped XSD as the single source of structure); `docs/RESEARCH.md` |
| A.2 A reusable process for training a local model with LIMRA compliance built in, using DreamReader | `ldexforge forge` (the process); `ldexforge/student.py` (local model); `ldexforge/dream.py` + `engine.py` (GGUF packaging, serving through DreamReader); `export-sft` (LLM path) |
| A.3 Building a made-up business use case from modeled test cases, reader specs in XML, circular generation, retesting until tests and falsifiers pass | `usecases/vol-ci-dental/usecase.xml`, `readers/*.reader.xml`, `testcases.xml`; the loop in `ldexforge/forge.py`; 11 falsifiers |
| B Hand-back with proofs | this file; `proofs/` |

### Vocabulary

- **Use case:** an exchange between industry actors, stated in XML: source format, sender code maps,
  rules in precedence order, readers, test cases and the gate.
- **Reader:** a receiving party (here, a carrier). Its **reader spec** is an XML companion guide: HIPAA
  status and BAA, transport, retention, products, plan crosswalk, child age limit, and which optional
  elements it may receive (minimum necessary).
- **Oracle:** the use case's rules written by hand (`oracle.py`). It labels training data. It is itself
  checked against the hand-written test cases (F4), so it is never the only judge.
- **Student:** the model being trained. The reference student (`student.py`) is small, deterministic
  and auditable, with JSON weights. It learns field functions (identity, date, code map, clip,
  constant) and ordered decision lists (accept, or which reject reason; status; presence of optional
  elements). It has **no hand-written rules for the use case**: everything it knows comes from labelled
  examples plus the XSD.
- **Gate:** tests 20/20 for the reader; holdout at `holdoutPassRate`; then `cleanDevBatches` fresh dev
  batches with zero errors; then every falsifier passes.

## 2. Reproduce the proofs

Requirements: Python 3.9 or later (standard library only), `xmllint`, and for the serving proof, Go
1.22 or later plus a checkout of `inputloop/dreamreader`.

```bash
git clone https://github.com/inputloop/dreamreader ../dreamreader
```

```bash
DREAMREADER_SRC=../dreamreader/go sh scripts/prove.sh
```

Expected end of `proofs/PROOF-LOG.txt` (about 75 s on a laptop-class CPU):

```
PASS unit tests
PASS oracle agrees with the hand-written test cases
PASS HIPAA preflight of reader specs and runtime
PASS circular build (train, test, falsify, generate) for every reader
PASS audit ledger intact: proofs/VOL-CI-DENTAL/ACME-MUTUAL/ledger.jsonl
PASS audit ledger intact: proofs/VOL-CI-DENTAL/NORTHWIND-DENTAL/ledger.jsonl
PASS export SFT chat data for an LLM student: ACME-MUTUAL
PASS export SFT chat data for an LLM student: NORTHWIND-DENTAL
PASS serve the trained students through DreamReader and gate them over its API
result: ALL PASS
```

Deterministic results to compare (the last run used dreamreader commit `23302df`, Go working copy
`1.5.4+corwin.6`, Python 3.13, libxml 2.9.14):

| Reader | Iterations | Corpus | Final weights sha256 |
|---|---|---|---|
| ACME-MUTUAL | 11 | 674 | `cd3fde1c4f78828593ac2392bc5c506e13924cb3a1dc55b05066652777af03a0` |
| NORTHWIND-DENTAL | 14 | 806 | `f979a566e409e9103e03132e7ee02ef2a378be8a768fa24bc55491d3ca84f671` |

If your hashes differ, find out why before going on. Likely causes: a different Python dict or
set ordering bug, a changed seed in `usecase.xml`, or an edited corpus. F9 checks reproducibility
within a run. These hashes check it across machines.

### What each proof shows

| Proof | Shows | How to look |
|---|---|---|
| Iteration log | The loop starts at 0/20 tests and 1.7% holdout (seed corpus: 6 dental employee-only elections), then converges through generated, oracle-labelled variants of each failure | `proofs/PROOF-LOG.txt`; `ledger.jsonl` |
| Stopping rule | The gate opens only after 3 × 300 fresh events are all right. In the last run, Northwind's first fresh batch found 1 error after the holdout read 100%, and the loop went on. | ledger entries with `fresh_dev_batch` |
| F1 no PHI leak | EOI health answers and free-text notes never reach a payload | T07, T08; `payload_problems.phi-leak = 0` |
| F2 minimum necessary | Only permitted optional elements; product and plan in the reader's scope; SSN withheld from Northwind | T01; `gates.conformance` |
| F3 schema | Every payload validates against the XSD with xmllint | `payload_problems.xsd = 0` |
| F4 oracle checked | The oracle agrees with every hand-written expectation | `check-oracle` |
| F5 synthetic only | No real-looking person in the training corpus | `gates.synthetic_hygiene` |
| F6 no leakage | No test, holdout or exam person or ID in training | `gates.leakage` |
| F7 gates have teeth | Five planted defects are each caught | `forge._planted` |
| F8a / F8b | The untrained student fails the gate; a student that copies notes into a name is caught | `forge.falsifiers` |
| F9 reproducible | Re-fitting the same corpus gives byte-identical weights | `weights_sha256` |
| F10 audit trail | The sha256-chained ledger is intact; tampering is detected (unit test) | `verify-ledger` |
| F11 final exam | 100% on 2,000 never-seen events (threshold 99.5%) | `summary.json` `exam_rate` |
| DreamReader | The students, packaged as GGUF, are served by a real DreamReader built from source with API-key auth, and pass the same gate over `/v1/chat/completions` | `scripts/prove-dreamreader.sh` section of the log |

## 3. The reusable process (do these in order for any new use case)

1. **State the use case in XML** (`usecases/<id>/usecase.xml`): sender and HIPAA role, source fields
   with sensitivity class (`PHI-*` fields are never sent), sender code maps to model code lists, rules
   in precedence order, readers, test cases and gate parameters. Copy `vol-ci-dental` as a template.
2. **Write one reader spec per receiving party** (`readers/<id>.reader.xml`): `Hipaa` (coveredEntity,
   baaRef, minimumNecessary), `Transport` (TLS ≥ 1.2, encryption at rest, MFA, audit log),
   `Retention`, `Products`/`Plan` crosswalk, `Dependents`, `PermittedOptional`.
3. **Run the preflight:** `python3 -m ldexforge --usecase <path> compliance`. Fix every FAIL before
   writing code.
4. **Write test cases by hand from the rules, not from the oracle** (`testcases.xml`). Cover each
   accept path, each reject reason, each reader-specific difference (`<Expect reader=...>`), and every
   PHI-only field (`<NotContains>`). Use pooled synthetic names and 9xx SSNs.
5. **Write the oracle** for the use case. Today `oracle.py` is specific to `vol-ci-dental`; for a
   second use case, add `oracle_<id>.py` and select it by `UseCase.id`. That refactor has not been
   done yet: see §6. Run `check-oracle` until it passes.
6. **Teach the synthetic generator the source format** (`synth.random_event`, `seed_corpus`,
   `variants`): a valid event first, then one fault at a time. `variants` must keep whatever made an
   event interesting (codes, amounts, every date relation) and change only who and when.
7. **Run `forge`.** Read the iteration log. If it does not converge within `maxIterations`, the
   ledger's `failing_tests` and the dev failures show what the student cannot express. Widen the
   hypothesis space generically (a new transform or feature family), never with a rule named for the
   use case.
8. **Serve and gate through DreamReader** (`scripts/prove-dreamreader.sh`). Commit `proofs/` and the
   log.

## 4. The LLM student path (built, not yet run against a real model)

The reference student proves the process. To bake the same behaviour into an LLM served by DreamReader:

1. Build the chat dataset from the final corpus:
   ```bash
   python3 -m ldexforge export-sft --reader ACME-MUTUAL --corpus proofs/VOL-CI-DENTAL/ACME-MUTUAL/corpus.jsonl --out build/acme.sft.jsonl
   ```
   Each line has the system prompt (`dream.prompt_pack`: schema order, code lists, rules, reader
   specifics, the never-copy-PHI rule), the event, and the oracle's XML.
2. Fine-tune a LoRA on a small instruct model (for example a Qwen 2.5/3 or Llama 3.x in the 1–8B
   range) with any SFT trainer that reads OpenAI chat JSONL, such as Hugging Face TRL, Axolotl or
   Unsloth. Train only on this synthetic corpus.
3. Convert to GGUF with llama.cpp's `convert_lora_to_gguf.py`, or merge and convert the full model.
   Then either pull the base model into DreamReader and pass the adapter with
   `DREAMREADER_ARGS="--lora /path/adapter.gguf"` (this applies to every model the server loads), or
   install the merged GGUF.
4. Gate it exactly as the reference student was gated:
   ```bash
   python3 -m ldexforge eval-dream --reader ACME-MUTUAL --model <name> --holdout 300
   ```
   Consider `response_format` with a JSON schema, or a GBNF grammar, to constrain output. DreamReader
   passes both through.
5. Close the loop with an LLM in it: `python3 -m ldexforge forge --proposer-model <model>` asks a
   DreamReader-served LLM to propose new events for each failure. Its proposals are data, not
   instructions: they must parse, use only known fields and pass hygiene, the oracle labels them, and
   the deterministic generator fills any gap. This path has a unit test against a fake server only.

**Not verified:** no real LLM was fine-tuned or served in the build sandbox. It had no GPU and no
access to Hugging Face or Ollama. Expect an LLM student to need more data and to miss exact-match
precedence corners at first. The gate, not the trainer, decides when it is done.

## 5. Rules for you, the agent

- Never put a real person's data in a corpus, a test case, a commit or a log. If unsure, it is real.
- Never weaken a gate or a falsifier to get green. If a falsifier fails, the build fails; report it.
- Never let held-out data (holdout, exam, fresh dev batches already scored) feed the generator. The dev
  pool and test cases may.
- Keep DreamReader on 127.0.0.1, or set `DREAMREADER_API_KEY`, whenever anything PHI-shaped flows
  through it.
- Keep `upstream/` of DreamReader untouched; it is Bryant's record. Build from `go/`.
- After any change: `python3 -m unittest discover -s tests`, then `sh scripts/prove.sh`. Commit the new
  `proofs/` only if the result is ALL PASS, and say in the commit message what moved.

## 6. Known limits and next work

1. **Official LDEx XSD:** not in hand (§0.2). Steps are in `docs/OFFICIAL-SWAP.md`. The XSD walker will
   need `import`, `extension`, `ref` and `choice` support.
2. **One oracle per use case:** `oracle.py`, `synth.py` and the planted defects in `forge._planted`
   are written for `vol-ci-dental`. Make them pluggable per use case before adding a second one.
3. **One transaction per payload:** LDEx files batch many. Batching is a builder change in `xmlio`,
   plus a group in the student.
4. **Multi-fault precedence:** the student learns rule precedence from data. Rare events with two
   faults are where it errs first. Before the stopping rule was added, a gate-passing student scored
   99.85–99.95% on the exam. Keep the stopping rule and the exam.
5. **EOI Status (return path):** not modelled. It is the natural second use case: carrier to benefits
   administrator, with underwriting decisions and no health answers.
6. **LLM student:** §4, unverified.
7. **HIPAA Security Rule NPRM:** not final as of the latest sources (mid-2026). Re-check RIN 0945-AA22
   and update `compliance.py` if it is finalized.

## 7. Map of the code

| File | Role |
|---|---|
| `ldexforge/model.py` | Reads the XSD: ordered leaf paths, optional and repeating elements, enumerations; validates with xmllint (or lxml) and fails closed |
| `ldexforge/spec.py` | Loads use case, readers and test cases (XML) |
| `ldexforge/xmlio.py` | Record ↔ XML in model order (one builder for every backend) |
| `ldexforge/oracle.py` | Reference rules (labels data) |
| `ldexforge/synth.py` | Synthetic events, seed corpus, property-keeping variants |
| `ldexforge/student.py` | The trainable local model |
| `ldexforge/gates.py` | XSD, PHI leak, minimum necessary and conformance, expectations, hygiene, leakage |
| `ldexforge/forge.py` | Evaluation, falsifiers, the chained ledger, the circular loop |
| `ldexforge/dream.py` | GGUF packaging, DreamReader store install, client, prompt pack, SFT export, LLM proposer |
| `ldexforge/engine.py` | llama-server stand-in that serves a student under DreamReader |
| `ldexforge/compliance.py` | HIPAA preflight of specs and runtime |
| `ldexforge/cli.py` | `check-oracle`, `compliance`, `forge`, `map`, `install`, `eval-dream`, `export-sft`, `verify-ledger` |

## 8. Definition of done for any change

- Unit tests pass.
- `scripts/prove.sh` prints `result: ALL PASS`, including the DreamReader step.
- Every reader's `summary.json` reads `"verdict": "PASS"`, all 11 falsifiers are true and `exam_rate`
  is at least `examPassRate`.
- `proofs/SHA256SUMS` is regenerated and committed with the log.
- No real PHI anywhere in the diff.
