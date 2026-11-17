# How to test ldexforge

This guide explains what "tested" means in this repository, how every check works, how to run each
one, and how to read what it prints. It covers both students: the **reference student** (a rule
learner, `ldexforge/student.py`) and the **LLM student** (a fine-tuned language model,
`scripts/llm/`). Both are gated by the same code.

- [1. What is being claimed](#1-what-is-being-claimed)
- [2. Setting up](#2-setting-up)
- [3. Level 1: unit tests](#3-level-1-unit-tests)
- [4. Level 2: the full proof run](#4-level-2-the-full-proof-run)
- [5. The per-payload gate](#5-the-per-payload-gate)
- [6. The circular build and its stopping rule](#6-the-circular-build-and-its-stopping-rule)
- [7. The falsifiers, F1 to F12](#7-the-falsifiers-f1-to-f12)
- [8. Batch files, B1 to B8](#8-batch-files-b1-to-b8)
- [9. Serving through DreamReader](#9-serving-through-dreamreader)
- [10. Testing the LLM student](#10-testing-the-llm-student)
- [11. Writing a test case](#11-writing-a-test-case)
- [12. Where results go and how to read them](#12-where-results-go-and-how-to-read-them)
- [13. Troubleshooting](#13-troubleshooting)
- [14. What the tests do not prove](#14-what-the-tests-do-not-prove)

---

## 1. What is being claimed

For each **use case** (an exchange such as "EOI decisions from a carrier to benefits administrators")
and each **reader** (one receiving party, such as Orbit Benefits), the claim is:

> Given a source event, the model writes the LDEx payload this reader should receive: valid against
> LIMRA's schema, correct in every value, accepted or rejected for the right reason, and carrying no
> PHI beyond what this reader may see (HIPAA minimum necessary).

"Correct" is defined three ways, and a payload must satisfy all three:

1. **The reference rules (the oracle).** `ldexforge/oracle.py` plus the use case's plugin
   (`ldexforge/usecases/*.py`) compute the right answer for any event. Every training label comes
   from the oracle, and every model output is compared with it field by field.
2. **Hand-written test cases.** `usecases/<use case>/testcases.xml` holds events written by hand,
   each traced to a line of a LIMRA test plan (the `limra=` attribute), with the expected outcome and
   values per reader. They check the oracle as well as the model (falsifier F4).
3. **LIMRA's own schema and artifacts.** Payloads are validated with `xmllint --schema` against the
   official LDEx XSDs. The schema gate must also accept LIMRA's reference instances and reject LIMRA's
   known-bad samples (falsifier F12), so it is the real schema, enforced.

A model **passes** only when it gets every hand-written test right, every holdout event right
(`holdoutPassRate="1.0"`: all 300), and produces no schema, PHI, minimum-necessary or conformance
problem. Nothing is rounded up.

## 2. Setting up

### Always needed

- Python 3.9 or later. The toolchain (`ldexforge/`) uses the standard library only.
- `xmllint` (from libxml2), for schema validation.

### For the official use cases

LIMRA's license forbids redistributing the LDEx files, so they are never committed. Download the
release zips from LIMRA and unpack them into `vendor/ldex/` (git-ignored):

```bash
python3 scripts/ldex_vendor.py /path/to/LDEx/zips
```

This writes one folder per release and `vendor/ldex/MANIFEST.sha256`. Set `LDEX_HOME` to keep them
elsewhere. Without them, the two official use cases are skipped and the stand-in use case
(`usecases/vol-ci-dental/`, which needs nothing) still runs.

### For the DreamReader serving proofs

Go, `curl`, and a DreamReader checkout. The scripts look for `../dreamreader/go/dreamreader.go` next
to this repository; point `DREAMREADER_SRC` elsewhere if needed. DreamReader is built from source on
each run and runs in a throwaway home folder, so it never touches `~/.dreamreader`.

### For the LLM student

A separate virtual environment with the ML libraries (CPU is enough):

```bash
python3 -m venv build/llm-venv
```

```bash
build/llm-venv/bin/pip install -r requirements-llm.txt
```

`requirements-llm.txt` pins the versions the published models were trained and gated with.

And a pretrained base model from Hugging Face. The network policy must allow `huggingface.co` and
`*.hf.co` (the weights are served from the second):

```bash
build/llm-venv/bin/python -c "from huggingface_hub import snapshot_download; snapshot_download('HuggingFaceTB/SmolLM2-135M', local_dir='build/hf/SmolLM2-135M')"
```

## 3. Level 1: unit tests

```bash
python3 -m unittest discover -s tests
```

This takes a few seconds and should end with `OK`. Tests that need the LDEx packages are skipped
when they are absent. What they cover:

| File | Group | What it checks |
|---|---|---|
| `tests/test_ldexforge.py` | stand-in use case | element order and code lists come from the XSD; the oracle matches every hand-written expectation; XML round trip; a PHI leak is caught and tag names are not mistaken for one; Northwind never gets an SSN; real-looking people are refused as training data; variants keep their property but change the person; the audit ledger detects tampering; the decision list recovers rule precedence; an untrained student fails and a trained one passes |
| | DreamReader | a GGUF round trip; the prompt pack carries the reader's rules; the LLM proposer takes good answers and falls back on bad ones |
| | HIPAA preflight | passes as shipped; fails on an open bind without an API key, and on a missing BAA |
| `tests/test_ldex_official.py` | official BEM 2.0 | the model is the official schema; readers come from BCM files; the oracle matches the tests and the official XSDs; round trip with groups and singletons; minimum necessary for health answers; a rejection is an RSP document; the schema gate agrees with LIMRA's artifacts |
| `tests/test_llm_pipeline.py` | self-contained | the LLM pipeline's training examples, without the ML libraries: every target parses back to the oracle's record in all five formats; no gate event or person in the training data; same seed, same examples; malformed model output is rejected, not repaired; notes decide nothing |
| | batch files | one valid file with correct audit counts; round trip and split; a broken file is caught; snapshots report terminations once |
| | official EOIS 1.1 | the oracle matches the tests; rejections use LIMRA's error codes; Beacon gets no names or SSN; the schema gate agrees with LIMRA's artifacts |
| | LLM text format | every format (v1 to v7) round-trips losslessly; v7 has no notes but the steps, and its amount step agrees with the record; v6 decision steps end at the check that gives the reject reason and never appear in a prompt; v3 notes come from the event and decide nothing (garbage notes give the same record); v4 date notes are exact; v5 adds reader facts to the prompt and leaves earlier prompts and every target unchanged; focus events are synthetic, deterministic and balanced at each limit; malformed model output is refused |

Run one file or one test with, for example,
`python3 -m unittest tests.test_ldex_official.LLMFormat.test_round_trip -v`.

## 4. Level 2: the full proof run

```bash
DREAMREADER_SRC=../dreamreader/go sh scripts/prove.sh
```

`prove.sh` rebuilds every proof from nothing, for all three use cases, and writes
`proofs/PROOF-LOG.txt` (everything printed, step by step) and `proofs/SHA256SUMS` (a hash of every
proof file). It prints `PASS`, `FAIL` or `SKIP` per step and ends with `result: ALL PASS` or
`result: SOME FAILED`. The exit status is non-zero if anything failed. Most of its time goes to the
circular builds and the DreamReader runs.

The steps, in order, with the command each one runs (you can run any of them by hand):

| Step | Command | What it proves |
|---|---|---|
| unit tests | `python3 -m unittest discover -s tests` | section 3 |
| oracle check | `python3 -m ldexforge --usecase U check-oracle` | the reference rules agree with every hand-written expectation, for every reader |
| HIPAA preflight | `python3 -m ldexforge --usecase U compliance` | each reader spec declares the safeguards (below) |
| circular build | `python3 -m ldexforge --usecase U forge --out proofs` | trains and gates the reference student per reader (section 6), then runs the falsifiers (section 7) |
| ledger check | `python3 -m ldexforge verify-ledger proofs/UC/R/ledger.jsonl` | the hash-chained audit log was not edited |
| SFT export | `python3 -m ldexforge --usecase U export-sft --reader R --corpus ... --out ...` | the training corpus exports as chat data for an external trainer |
| batch files | `python3 -m ldexforge --usecase U prove-batch --proofs proofs` | section 8 |
| DreamReader | `sh scripts/prove-dreamreader.sh U proofs` | section 9 |
| LLM students | `sh scripts/llm/prove-llm.sh U <llm dir>` | section 10; only with `LLM_PROVE=1` |

`U` is a use case file such as `usecases/ldex-eois-ci/usecase.xml`; `UC` is its ID
(`LDEX-EOIS-CI`); `R` is a reader ID (`ORBIT-BENEFITS`).

**The LLM step is opt-in** (`LLM_PROVE=1`) because it needs the ML venv and trained models, and takes
far longer. Without it the step prints `SKIP` with the location of the last LLM reports.

### The HIPAA preflight

`compliance` reads the use case and each reader's partner terms and prints one line per safeguard:
`PASS`, `FAIL` or `INFO`, with the regulation it maps to. It fails the build if a reader lacks any
of: a declared HIPAA role for the sender; named PHI-only source fields; a BAA reference (for covered
entities and business associates); minimum necessary; TLS 1.2 or better; encryption at rest; MFA;
audit logging; retention days and a disposal method; and, for the model server, a loopback bind or
an API key. `docs/COMPLIANCE.md` maps each line to its rule. It is a configuration check, not a
legal opinion.

## 5. The per-payload gate

Everything below, for both students, comes down to one function: `gates.check_payload`
(`ldexforge/gates.py`). For one event, one reader and one payload, it returns a list of problems;
an empty list means the payload is right. Each problem starts with its kind:

| Kind | Check | Example message |
|---|---|---|
| `parse` | the text is XML and maps onto the model | `parse: not XML: syntax error` |
| `xsd` | `xmllint --schema` against the official XSD | `xsd: ... 'Employer' is not an element of the set {...}` |
| `phi-leak` | no token from a PHI-only source field (underwriting notes, medical codes, health answers) appears anywhere in the payload | `phi-leak: 'hq-stroke' from a PHI-only source field is in the payload` |
| `minimum-necessary` | only what this reader may see: no withheld field (an SSN for Northwind or Beacon), no answer to a health question the plan's BCM did not configure | `minimum-necessary: answer to HQ-STROKE, a question ACME-MUTUAL did not configure` |
| `conformance` | the reader's own rules from its BCM and partner terms: plan in the group, crosswalked plan codes, age limits, something actually pended, and so on | `conformance: plan 'ACM-CI-ELITE27' is not in the group's BCM (EI-3.1)` |
| `expect` | the hand-written expectations, when the event is a test case: accept or reject, the reason, named values, counts | `expect: should be rejected (NothingPended), was accepted` |
| `oracle` | the parsed record equals the oracle's record, field by field | `oracle: differs from the reference mapping (root Transmission vs TransmissionResponse)` |

The first four kinds are counted as `payload_problems` in every report. A model with any of them
fails even if its accuracy is otherwise perfect.

## 6. The circular build and its stopping rule

`forge` trains the reference student one reader at a time, in a loop:

1. Start from a tiny seed corpus (6 synthetic events by default).
2. Fit the student and score it on the hand-written tests, a dev pool (300 events) and a holdout
   (300 events). Holdout events never feed training.
3. If anything is wrong, make variants of every failing test and dev event (`variantsPerFailure`,
   with new people and IDs but the same property), label them with the oracle, drop any that share a
   person or ID with a scored event, add them to the corpus, and go back to step 2.
4. When the tests, the dev pool and the holdout are all right, draw **three fresh dev batches** in a
   row (`cleanDevBatches`). Each must be entirely right; a miss sends its failures back to step 3.
5. Then run the falsifiers (section 7), including a **final exam** on 2,000 never-seen events
   (`exam`, pass rate `examPassRate`).

All the numbers come from the `<Gate>` element of the use case:

```xml
<Gate seedExamples="6" devPool="300" holdout="300" holdoutPassRate="1.0" cleanDevBatches="3"
      exam="2000" examPassRate="0.995" maxIterations="30" variantsPerFailure="4"
      devSeed="1101" holdoutSeed="2202" seedSeed="3303" examSeed="4404"/>
```

The seeds make every run reproducible. `forge` prints one line per iteration, for example
`iter  3  corpus  62  tests 18/20  holdout  97.3%  dev-fail   4  fail: E14 E15`, and writes every
iteration to the reader's ledger.

## 7. The falsifiers, F1 to F12

A falsifier tries to show the claim false. It **passes when it could not**. They run after the
stopping rule and land in `proofs/UC/R/summary.json`. Every one must pass.

| Falsifier | How it tries to break the claim |
|---|---|
| F1 no PHI leak | any `phi-leak` problem on the tests or holdout |
| F2 minimum necessary | any `minimum-necessary` or `conformance` problem |
| F3 schema valid | any `xsd` problem |
| F4 oracle matches hand-written tests | builds the oracle's payload for every test and checks it against the hand-written expectations, so a wrong rule cannot hide behind a model that copies it |
| F5 training data synthetic only | every training event must be marked synthetic, use names from the fixed pools, and use SSNs in the never-issued 900-999 area |
| F6 no train/test leakage | no training event shares a person or ID with a test, holdout or exam event |
| F7 gates catch planted defects | the plugin breaks a correct payload several ways (PHI in a name, an extra element, a bad code, a foreign plan, a wrong date); every break must be caught |
| F8a untrained student fails | the seed-only student must fail the gate, so the gate is not trivially passable |
| F8b leaky student is caught | copies a PHI-only field into a correct payload; the gate must flag a `phi-leak` |
| F9 training is reproducible | retrains from the saved corpus; the weights must hash the same |
| F10 audit ledger intact | verifies the hash chain of `ledger.jsonl` |
| F11 final exam | 2,000 never-seen events at `examPassRate` or better |
| F12 schema gate agrees with LIMRA | the gate accepts LIMRA's reference instances and rejects every known-defective sample in the release packages (official use cases only) |

## 8. Batch files, B1 to B8

`prove-batch` simulates a period of enrollment activity (120 employees by default) with the trained
student, folds it into LDEx files, and tries to break every claim the batch layer
(`ldexforge/batch.py`) makes. Results land in `proofs/UC/R/batch/`.

| Check | Claim |
|---|---|
| B1 | the student's batch file equals the oracle's, byte for byte |
| B2 | every file validates against the schema and passes whole-file integrity: audit counts, unique IDs, every CoverageEventID and InsuredPartyID resolves within its employee |
| B3 | lossless: every accepted coverage can be extracted back out and matches its per-event record |
| B4 | a later record for the same CoverageID replaces the earlier one |
| B5 | the partner's `maxEmployees` splits the file; each part validates and holds every employee exactly once |
| B6 | rejected events become one valid LDEx response, with one detail per rejection and the right status (`Success` or `Partial`) |
| B7 | snapshots: ActivesOnly carries no terminations; FullFile reports each termination once (not applicable to EOIS, whose standard allows ChangesOnly only) |
| B8 | a planted break in a valid file (an audit count, a dangling CoverageEventID) is caught |

## 9. Serving through DreamReader

```bash
DREAMREADER_SRC=../dreamreader/go sh scripts/prove-dreamreader.sh usecases/ldex-eois-ci/usecase.xml proofs
```

This proves the trained student works as a real served model, not just in-process. The script:

1. Builds DreamReader from source with Go.
2. Installs each reader's student as a GGUF model in a throwaway model store.
3. Starts DreamReader on `127.0.0.1` at a random port, with a random API key, and with
   `ldexforge.engine` as its engine (in place of llama-server).
4. Runs `eval-dream` for each reader: every test and 300 holdout events go through DreamReader's
   OpenAI-compatible API, and every response goes through the same per-payload gate.

`eval-dream` prints `PASS` or `FAIL` per test, then
`tests 20/20  holdout 100.0%  problems {...}` and `verdict: PASS`. The verdict requires all tests,
the holdout pass rate, and zero payload problems.

## 10. Testing the LLM student

The LLM student is a pretrained language model (SmolLM2, or Qwen2.5) fine-tuned with LoRA, one
adapter per reader. It is tested by the same gate as the reference student, with every payload
served by DreamReader through llama.cpp.

### 10.1 What the model reads and writes

`ldexforge/llmformat.py` defines the text the model reads and writes. The prompt is the reader's ID
and the source event as JSON. The model writes a compact record, which the schema builder turns into
LDEx XML; serialization makes no decisions, so a wrong value from the model is a wrong value in the
XML.

```
#approved_amount 20000 = elected_amount 20000      <- v3 notes (amount comparisons)
#eff 07/01/2027 > hire_date 11/19/2015             <- v4 notes (date order, years)
R                                                  <- the decision: A (accept) or R (reject)
TransmissionGUID=RSP-EC14                          <- one line per LDEx element, named
TransactionRemark[]/MessageText=NothingPended
...
```

| Format | Adds | Why |
|---|---|---|
| v1 | opaque keys (`f12=`) | the first, for a model trained from scratch |
| v2 | LDEx element names as keys | a pretrained model wrote right values under wrong opaque codes |
| v3 | one `#` note per pair of the event's integer amounts | the model compared the wrong pair of amounts |
| v4 | `#` notes for date order, and years from each listed date (a dependent's birth date) | enrollment rules turn on dates |
| v5 | `#` lines in the **prompt**, after the event: the plan's child age limit and the health questions it asks (or that the reader does not offer it), and each dependent's relationship and age on the effective date | the v4 students' last misses turned on each carrier's limit, which no input stated, and on a spouse's age read as a child's |
| v6 | v5, plus the decision written out in the **target**: one `#n check outcome` line per rule, in the order the rules apply, ending at the first that fails, which names the reject reason (`#5 tier FAM needs spouse 1 child 1+ has spouse 1 child 0 mismatch TierDependentMismatch`, `#6 child ages 18<=25 29>25 over DependentOverAge`); each line spells out what it compares; for an accepted event the last line lists the health questions whose answers are kept | the v5 students' last misses were a rejection naming the second of two reasons, and a decision that went against a fact in the prompt: writing each check in order puts the first failing rule on the page before the decision |
| v7 | v6 without the v3 and v4 notes: the steps are the only notes and show the values they compare (`#4 eff 07/01/2026 >= hire 09/02/2002 ok`, `#7 amount 30000>20000 pended, benefit 20000 elected 30000 ok`); the prompt's plan line also states the plan's guaranteed-issue amount | a v6 student still wrote about 20 lines of date arithmetic that no rule needed once ages were in the prompt, and its misses were slips inside those lines; the amount limit was the last carrier fact it had to remember. Targets are about 22% shorter |

The v3 and v4 notes come from the input alone. The model writes them itself and the parser skips
them, so they decide nothing; a unit test feeds garbage notes and checks the record is unchanged.
The v6 steps are in the target only: the model is trained to write them and writes them itself when
served; nothing supplies them, and the parser skips them like any note. They are the oracle's own walk
through its rules (`decision_steps` in the plugin), so they are a label, as the decision is.

The v5 lines are different: the serving side writes them, from the event and the reader's BCM
(the plugin's `prompt_context`), before the model sees the event. They state facts; the model still
compares the age with the limit and writes every decision. For an enrollment event:

```
@NORTHWIND-DENTAL
{"dependents":[...],"eff":"01/01/2027",...}
#plan DEN-PPO-HI Dental children to age 24; asks no questions
#dependents.1 child age 25 on eff
#dependents.2 child age 14 on eff
=>
```

`Codebook.prompt` builds every prompt (training, the failure search, the serving engine), so the
served model sees exactly what it was trained on.

### 10.2 One round

```bash
FORMAT=llmformat-v3 RANK=64 GC=1 sh scripts/llm/round.sh usecases/ldex-eois-ci/usecase.xml ORBIT-BENEFITS build/llm-v3/ORBIT-BENEFITS 1
```

`scripts/llm/round.sh` runs one turn of the circular build for one reader. Round 0 (with
`BASE=<model dir>`) trains a first adapter. Each later round:

1. **Searches.** `circle.py` runs the current model (its GGUF, through llama.cpp) on the tests and a
   fresh dev draw, never the holdout or exam. It writes oracle-labelled variants of every failure,
   half with jittered amounts, plus (with `BOUNDARY=N`) fresh events with amounts set on or one step
   either side of each other, kept only where that step changes the oracle's answer and balanced
   between accept and reject, plus (with `FOCUS=N`) fresh events from the plugin's `focus_events`,
   built on the cases a model finds rare (enrollment: a child at or one past the age limit with a
   birthday within three days of the effective date, an effective date within two days of hire, two
   rejection reasons at once, health answers to questions the plan does and does not ask, every mix of
   spouse and children against a tier that fits or does not, hyphenated dependent IDs that share a
   stem, and hire dates weeks or months either side of the effective date). Both
   sets are synthetic, labelled by the oracle, and dropped where they share a person or ID with a
   scored event.
2. **Trains.** `train.py lora` resumes the adapter on fresh events plus every round's variants, for
   `MINUTES`, saving a checkpoint every 15 minutes.
3. **Gates.** `prove-llm.sh` converts to GGUF, checks the GGUF against torch, serves it through
   DreamReader with an API key, and runs `eval-dream` on the tests and `HOLDOUT` events (100 by
   default).

The log goes to `<dir>/round-N.log`; the gate report to `<dir>/reports/round-N/<reader>/`. Reports go
into `proofs/` only by hand, when a round beats the published one.

Settings (environment variables) that mattered, all measured on a 4-core, 16 GB CPU machine:

| Setting | Use |
|---|---|
| `GC=1` | gradient checkpointing; without it the 135M base was once killed for memory at 4,096 tokens per batch, and the 360M base always |
| `RANK=64` | a larger LoRA adapter; on SmolLM2-135M it took Orbit from 94% to 96-97% |
| `LR` | 5e-4 for round 0, 2e-4 after; 4e-4 overshot a model that was already good |
| `DECISION_WEIGHT` | loss weight of the A/R token; 15 for enrollment, whose long accepts otherwise dilute the decision and leave the model rejecting everything |
| `FROM_ADAPTER` | resume an earlier round's saved adapter: the way to roll back a regression |
| `CTX` | longest example in tokens; 2400 for enrollment with v4 or v5 notes |
| `FOCUS` | fresh events on the plugin's rare cases (above); 1500 for enrollment |
| `DEV`, `PER_FAILURE` | dev events searched, and variants per failure; smaller for slow bases or long outputs |

### 10.3 The GGUF check

`to_gguf.py` writes the model as GGUF (llama.cpp's format) and proves the file is right before it is
served. It runs a real prompt through both torch and llama.cpp and requires:

- **the tokenizer identical**: llama.cpp cuts the prompt into exactly the same tokens;
- **the logits within 0.01% of their scale** (with a float32 KV cache; the default f16 cache adds
  serving noise of about 0.1-0.2%, which is not a writer error);
- **every top-token disagreement a float tie**: where llama.cpp and torch pick different next
  tokens, torch's own margin between them must be within twice the measured error.

The report is `gguf-check.txt` and ends in `MATCH` or `MISMATCH`.

### 10.4 Reading an LLM gate report

`eval.json` holds `tests`, `holdout_n`, `holdout_rate`, `payload_problems`, `test_failures` (per test,
its problems) and `holdout_failures_sample` (up to 10 failing holdout events with their problems),
and `verdict`. To see the model's raw text for one event, run the GGUF with llama-cpp-python and
compare with `llmformat.Codebook(uc, fmt).to_text(forge.map_event(uc, reader, ev), ev)`.

Check a pass against the use case's own holdout size before calling it one:

```bash
LLM_REPORTS=build/llm-v3/ORBIT-BENEFITS/reports/round-4-h300 sh scripts/llm/prove-llm.sh usecases/ldex-eois-ci/usecase.xml build/llm-v3/ORBIT-BENEFITS 300
```

The Orbit Benefits student passed at 100 and was then re-gated at 300 (300/300) before it was
published.

## 11. Writing a test case

Test cases live in `usecases/<use case>/testcases.xml`. Each has an ID, a category, the LIMRA
test-plan line it traces to, a description, one source event, and one expectation per reader:

```xml
<TestCase id="E02" category="decision-partial" limra="EI-1.2 #3">
  <Description>Partial approval: part of the request is approved.</Description>
  <Event><![CDATA[{"event_id": "EC02", "kind": "DECISION", "approved_amount": 20000,
                   "elected_amount": 40000, "decided_amount": 25000, ..., "synthetic": true}]]></Event>
  <Expect reader="ORBIT-BENEFITS" outcome="Accept">
    <Equals path="Employer[]/Employee[]/Coverage[]/UnderwritingStatus/UnderwritingApprovedBenefitAmount">25000</Equals>
  </Expect>
  <Expect reader="BEACON-HR" outcome="Reject" reason="EmployerNotFound">
    <Equals path="TransactionDetail[]/TransactionRemark[]/EntityCode">Employer</Equals>
  </Expect>
</TestCase>
```

Rules for a new test:

- Use synthetic people only: names from the pools in `ldexforge/synth.py`, SSNs in 900-999, and
  `"synthetic": true`. Falsifier F5 and the hygiene check refuse anything else.
- Give it a unique ID, and an event ID that matches no generated corpus.
- Run `check-oracle` first. If the oracle disagrees with your expectation, either the rule or the
  test is wrong; decide which before training anything.
- Then rerun `forge` for the use case, and the LLM rounds if you keep an LLM student.

## 12. Where results go and how to read them

```
proofs/
  PROOF-LOG.txt                 every line prove.sh printed, PASS/FAIL per step, ALL PASS at the end
  SHA256SUMS                    hash of every proof file
  <USE CASE>/<READER>/
    summary.json                iterations, tests, holdout rate, exam rate, every falsifier, verdict
    ledger.jsonl                hash-chained record of every iteration, batch and verdict
    student.json                the trained reference student (weights)
    corpus.jsonl                the training corpus it was trained on
    samples/                    example payloads, accepted and rejected
    sft-sample.jsonl            two lines of the SFT export
    batch/                      batch proof results (B1-B8) and sample files
    llm/eval.json, gguf-check.txt   the best LLM student's gate report and GGUF check
build/                          everything regenerable: models, GGUFs, LLM rounds (git-ignored)
```

The hashes in `SHA256SUMS` are rewritten on each run. Re-run `prove.sh` rather than trusting a
committed log.

## 13. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Official use cases `SKIP` with "cannot load it" | the LDEx packages are not unpacked; run `scripts/ldex_vendor.py` or set `LDEX_HOME` |
| DreamReader step `SKIP` | no Go, or no `dreamreader.go` at `DREAMREADER_SRC` |
| A training run is `Killed`, exit 137 | out of memory; set `GC=1`, or lower `TPB` |
| `No space left on device` | the session's disk allowance is spent (`df` can show plenty free); delete old GGUFs and merged models under `build/`, keeping the adapters you need |
| A background run vanished | the container restarted; `round.sh` reuses a round's saved search when rerun, and training resumes from `adapter-<READER>` (checkpointed every 15 minutes) |
| `GGUF check failed` | read `gguf-check.txt`: a `DIFFERS` tokenizer or a `REAL DISAGREEMENT` is a converter bug; do not loosen the check |
| An LLM round got worse | roll back with `FROM_ADAPTER=<dir>/adapter-<READER>-roundN`; copy every round's adapter before the next round |
| The LLM rejects everything | a decision-token imbalance; set `DECISION_WEIGHT` (15 worked for enrollment) |
| `pkill -f pattern` kills your own shell | the pattern matches the shell's own command line; kill by process ID instead |

## 14. What the tests do not prove

- **Not a legal or compliance certification.** The preflight and gates check declared safeguards and
  payload contents; a real deployment still needs its own risk analysis, policies, training and signed
  BAAs.
- **Synthetic data only.** No real person's data has been used. A model trained on real PHI would be
  ePHI itself and need the same safeguards as the data.
- **Coverage is the tests' coverage.** The gate is exact on what it scores: the hand-written tests,
  300 holdout events and a 2,000-event exam from the same generator. Behaviour on events unlike any
  of these is not proven.
- **The LLM student passes for two readers so far** (Orbit Benefits and Beacon HR, both EOI Status).
  Acme Mutual is in progress and Northwind Dental not started; their reports say where each stands. See `agent.md` §4 for every round.

## Beyond the gate: fresh events

The gate's 300 holdout events are fixed, and once training has been steered by the misses on them a
pass says less about new events. To measure a stored model on events nothing has touched:

```bash
build/llm-venv/bin/python scripts/llm/fresh_eval.py --usecase usecases/ldex-bem2-vol-ci-dental/usecase.xml --reader ACME-MUTUAL --gguf models/LDEX-BEM2-VOL-CI-DENTAL/ACME-MUTUAL.gguf --out build/fresh/ACME-MUTUAL
```

It draws `--n` events (default 1,000) from `--seed` (default 424242; it refuses a gate seed) and
`--focus` hard-case events (default 300) where the plugin has `focus_events`, runs the GGUF with
llama.cpp as the serving engine does, and judges each answer with the gate's `check_payload`. It
writes `events.jsonl` as it goes (a rerun skips what is done; wrong rows keep the model's raw text)
and `report.json`. Expect about 3 hours for Acme Mutual and 1.5 for an EOI Status model on 4 threads.

The report also gives the note check: how many wrong answers had "#" lines that differ from
`Codebook.notes_for(event, reader)`, and how many right answers did. The README has the current
figures. A model that passes the gate gets 1 to 3 fresh events in 1,000 wrong.

### The serving guard

`fresh_eval.py --guard auto` adds what the guard (`ldexforge/guard.py`) would do with each answer:
`wrong_released` must be empty, and `right_but_held` lists right answers it would hold (the reference
student's own mistakes). To see it in the engine, start one with the guard on and post an event:

```bash
LDEXFORGE_GUARD=auto LDEXFORGE_GUARD_LOG=build/holds.jsonl build/llm-venv/bin/python scripts/llm/llm_engine.py -m models/LDEX-BEM2-VOL-CI-DENTAL/NORTHWIND-DENTAL.gguf --port 18931 -c 4096
```

A released reply is the payload XML with `"ldexforge_guard": {"status": "released"}`; a held one is
`HELD for review (event ...)` with the reasons. Fresh event `FR00641` (seed 424242) is held for
Northwind Dental: its root differs from the reference student's and its notes are wrong.
`tests/test_guard.py` covers the rules: any field, group or root difference holds; an unparseable
answer holds; reasons carry no values; a missing reference student is an error, not a pass.
