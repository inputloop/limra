# limra: ldexforge

`ldexforge` is a toolchain that trains a local model to turn benefits-enrollment events into
**official LIMRA LDEx** payloads for a named receiving party (a **reader**). The model keeps LDEx's
structure and HIPAA's minimum-necessary rule as part of what it learns. Training runs through a
circular, test-driven process, and the result is served through **DreamReader**.

- **Hand-back for an agent:** [`agent.md`](agent.md)
- **How to test, in detail (every check, how to run it, how to read it):** [`docs/HOW-TO-TEST.md`](docs/HOW-TO-TEST.md)
- **The LDEx standard as read from LIMRA's packages, with the defects we measured:** [`docs/LDEX-STANDARD.md`](docs/LDEX-STANDARD.md)
- **Research (LIMRA, HIPAA, DreamReader, with sources):** [`docs/RESEARCH.md`](docs/RESEARCH.md)
- **Compliance mapping:** [`docs/COMPLIANCE.md`](docs/COMPLIANCE.md)
- **Proof log from the last full run:** [`proofs/PROOF-LOG.txt`](proofs/PROOF-LOG.txt)

## Three use cases

| Use case | Output | Reader specs | Needs |
|---|---|---|---|
| `usecases/ldex-bem2-vol-ci-dental/`: enrollment, administrator to carriers | LDEx BEM 2.0 `Transmission` (single events or batch files); rejections as LDEx RSP 2.0 | LDEx BCM 1.0 group configurations, plus partner terms | LIMRA's free LDEx release zips, unpacked with `scripts/ldex_vendor.py` |
| `usecases/ldex-eois-ci/`: EOI decisions and status, carrier to administrators | LDEx EOIS 1.1 `Transmission`; rejections as LDEx RSP 1.3 with LIMRA's error codes | LDEx BCM 1.0, plus partner terms | the same |
| `usecases/vol-ci-dental/` (stand-in) | LDEx-shaped XML (`model/ldex-shaped-bem.xsd`) | custom XML | nothing |

LIMRA's license forbids redistributing the LDEx files, so they are never committed. `vendor/` is
git-ignored.

## The process

```
 LDEx XSDs (BEM, RSP) ── readers (LDEx BCM XML + partner terms) ── test cases (XML, traced to LDEx test plans)
        │                                                              │
        ▼                                                              ▼
 oracle (reference rules) ◄─────────── checked by ─────────────── expectations
        │ labels
        ▼
 seed corpus (6 synthetic events) ─► fit student ─► tests + dev pool + holdout ─► gate? ──no──┐
        ▲                                                                       │yes         │
        └──── label (oracle) ◄── generate variants of every failure ◄─────────────┼────────────┘
              (deterministic, or a DreamReader LLM)                              ▼
                                         3 fresh clean dev batches ─► falsifiers F1–F12 ─► PASS
                                                                                  │
                         GGUF ─► DreamReader store ─► served on 127.0.0.1 ─► gated again over its API
```

## Results (last run, `proofs/`)

| Use case | Reader | Iterations | Tests | Final exam (2,000 never-seen) | Falsifiers | Batch | Through DreamReader |
|---|---|---|---|---|---|---|---|
| LDEx BEM 2.0 | ACME-MUTUAL | 26 | 22/22 | 100% | 13/13 | 8/8 | 22/22, 300/300 |
| LDEx BEM 2.0 | NORTHWIND-DENTAL | 10 | 22/22 | 100% | 13/13 | 8/8 | 22/22, 300/300 |
| LDEx EOIS 1.1 | ORBIT-BENEFITS | 6 | 20/20 | 100% | 13/13 | 7/7 | 20/20, 300/300 |
| LDEx EOIS 1.1 | BEACON-HR | 8 | 20/20 | 100% | 13/13 | 7/7 | 20/20, 300/300 |
| stand-in | ACME-MUTUAL | 11 | 20/20 | 100% | 12/12 | n/a | 20/20, 300/300 |
| stand-in | NORTHWIND-DENTAL | 12 | 20/20 | 100% | 12/12 | n/a | 20/20, 300/300 |

## The LLM student

The reference student above is a rule learner. The **LLM student** is a real language model trained
through the same circular process. It writes each payload as text, which the schema builder turns
into LDEx XML, and it is served by DreamReader through llama.cpp. The gate is the same as for the
reference student: every hand-written test and every holdout event exactly right, with no schema,
PHI or minimum-necessary problem.

**Orbit Benefits (EOI Status) passes** (`proofs/LDEX-EOIS-CI/ORBIT-BENEFITS/llm/`): SmolLM2-135M with
comparison notes, served by DreamReader through llama.cpp, gets **all 20 tests and all 300 holdout
events exactly right**, with no schema, conformance, PHI or minimum-necessary problem. That is the use
case's own gate, the same one the reference student meets.

**Acme Mutual (enrollment)** took the longest and passes as of round 25 (see below); through round 19
it stood at all 22 tests and 99% of the holdout. Enrollment payloads are about five times longer than EOI ones and their rules turn on
dates, so it uses date notes as well (llmformat-v4) and a heavier loss weight on the accept/reject
token. Its latest report also shows the gate doing its job: on one holdout event the model copied
an answer to a health question the plan does not ask, and the gate failed it for both a PHI leak and
minimum necessary. **Beacon HR (EOI Status) passes too** (`proofs/LDEX-EOIS-CI/BEACON-HR/llm/`): trained from Orbit's
passing model, it got 20/20 tests and 99% of the holdout in its first round and **20/20 and 300/300**
in its second, through DreamReader. Starting from a passing reader of the same standard made a new
reader a two-round job. **Northwind Dental (enrollment)**, trained from Acme Mutual's best model, gets **all 22 tests right and 99%** of the
holdout after five rounds, with no schema, PHI or minimum-necessary problem; its one holdout miss is an
accept/reject decision. **Acme Mutual** gets **all 22 tests right and 98%** after four longer-budget rounds
(330 minutes, 10,000 fresh events each), up from 19/22 and 79%; its two misses are one accept/reject
decision and one rejection that names the wrong one of two reasons that apply. Neither passed at that point; three further
rounds (lower learning rate, a four-times-wider failure search) held both at 97-99%, so they are
stopped there. What is left is rare cases: accept/reject decisions at a date or amount limit, which of
two rejection reasons comes first, and (Acme) health-question answer lists. A round trained on 1,500
events built on exactly those cases (`ldex_bem2.focus_events`, `FOCUS=` in `round.sh`) did not move
either one (Acme 21/22, 97%; Northwind 20/22, 99%): the misses that remain turn on each carrier's
dependent age limit, which the model must remember because no input states it, and on telling a
spouse from a child in a list. **llmformat-v5** therefore puts those facts in the prompt: the plan's
child age limit and health questions, and each dependent's relationship and age on the effective date
(`docs/HOW-TO-TEST.md` 10.1). After two v5 rounds **Acme Mutual gets all 22 tests and 99%** of the
holdout with no schema, PHI or minimum-necessary problem, its best result and the one now published;
its one miss is a rejection that names the second of two reasons that apply. Northwind Dental's v5
rounds reached 22/22 with 98% and 97%, no better than its published v4 model (99%), so that one
stays. Neither passed the gate at that point. The misses that remain are decisions that go against facts stated in
the model's own prompt, which points at the size of a 135M model, not at missing information; the
next step tried was a larger base. SmolLM2-360M on v5 for Acme Mutual got 14/22 tests and 58% in its
first round and 12/22 and 53% in its second, with a training loss that stopped falling; at about
eight hours a round on a CPU it is not a practical route here, so the 135M models stay published.
**llmformat-v6 and v7** changed that: the model writes each rule check in order, ending at the
first that fails, before its accept/reject line; v7 drops the older note lines and states the plan's
guaranteed-issue amount in the prompt (`docs/HOW-TO-TEST.md` 10.1). **Northwind Dental (enrollment)
now passes** on v7 (`proofs/LDEX-BEM2-VOL-CI-DENTAL/NORTHWIND-DENTAL/llm/`): **22/22 tests and
300/300 holdout events** through DreamReader, with no schema, PHI, minimum-necessary or conformance
problem. Getting there took reading what the served model wrote on each miss and adding the cases
the training data lacked (hyphenated IDs, every spouse-and-children mix against each tier, hire
dates months away). **Acme Mutual (enrollment) passes too** (`proofs/LDEX-BEM2-VOL-CI-DENTAL/ACME-MUTUAL/llm/`): **22/22 tests
and 300/300 holdout events**, no payload problem, after one more round on hire dates later in the
same month as the effective date (the two events it missed at 298/300). All four LLM students now
pass their use case's own gate through DreamReader. `agent.md` has the details.

| Model | Text format | Tests | Holdout |
|---|---|---|---|
| Llama-style, 8M parameters, trained from scratch | opaque codes | 0/22 | 0% |
| SmolLM2-135M + LoRA | LDEx element names, varied IDs | 17/20 | 83% |
| SmolLM2-135M, rank-64 LoRA, circular rounds, boundary events | the same | 19/20 | 97% |
| SmolLM2-360M, 9 rounds | the same | 17/20 | 94% |
| SmolLM2-135M, comparison notes (llmformat-v3), rounds 0-3 | the same, plus one `#a 20000 < b 25000` line per pair of amounts | 20/20 | 99% |
| **the same, round 4 (110 minutes, 6,000 fresh events)** | the same | **20/20** | **300/300: PASS** |
| Qwen2.5-0.5B, comparison notes, best of 6 rounds (stopped) | the same | 17/20 | 93% |

All of it runs on a 4-core CPU with no GPU: five v3 rounds of about 2 hours each on SmolLM2-135M. The
comparison notes made the difference: the model writes the relevant amounts and their order before
it decides. It writes them itself and the parser ignores them, so the decision stays the model's
own. `agent.md` §4 has every round, what each change bought, and what failed.

## Run it

Requirements: Python 3.9 or later (standard library only) and `xmllint`. The official use case also
needs the LDEx release zips, and the serving proof needs Go plus a DreamReader checkout.

```bash
python3 scripts/ldex_vendor.py /path/to/LDEx/zips
```

```bash
python3 -m unittest discover -s tests
```

```bash
python3 -m ldexforge --usecase usecases/ldex-bem2-vol-ci-dental/usecase.xml forge --out proofs
```

```bash
DREAMREADER_SRC=../dreamreader/go sh scripts/prove.sh
```

GitHub Actions (`.github/workflows/ci.yml`) runs the unit tests and the circular build of the
self-contained use case on every push. LIMRA's packages cannot be in the repository, so the steps
that need them run only locally, through `scripts/prove.sh`. The DreamReader steps were last run
against `inputloop/dreamreader` at commit `23302df`.

**A pass on the gate is not zero errors in service.** The gate's holdout is a fixed 300 events, and
training rounds were steered by the misses on it. `scripts/llm/fresh_eval.py` runs each stored model on
1,000 events from a seed no gate or training run used (and, for enrollment, 300 events built on the
hard cases), judged by the gate's own checks (`proofs/<USE CASE>/<READER>/llm/fresh-report.json`):

| Model | Fresh events right | Hard-case events right | Wrong answers the note check flags | Right answers it flags |
|---|---|---|---|---|
| Orbit Benefits (v7) | 1,000 of 1,000 | 296 of 300 | 0 of 4 | 0 |
| Beacon HR (v7) | 1,000 of 1,000 | 298 of 300 | 0 of 2 | 0 |
| Acme Mutual (v7) | 1,000 of 1,000 | 300 of 300 | none wrong | 0 |
| Northwind Dental (v7) | 1,000 of 1,000 | 300 of 300 | none wrong | 0 |

(Northwind Dental's row is its round 15 model, published 2026-11-20: round 14 got 997 of 1,000 fresh
and 295 of 300 hard-case events. All seven of its wrong decisions compared an October effective date
with a hire date the next year in an earlier month and called it on or after; round 15, trained on
hire dates months either side, got every event right.)

(Orbit Benefits' row is its llmformat-v7 model, published 2026-11-19: its v3 model got 999 of 1,000
fresh and 269 of 300 hard-case events; the v7 model's four hard-case misses are all long dependent
lists. All four published models are now on llmformat-v7.)

(Beacon HR's row is its v7 round 4 model, published 2026-11-20. Its v3 model got 997 of 1,000 fresh
and 251 of 300 hard-case events; v7 round 3 got 999 and 264, with 32 misses on partial approvals a
few hundred dollars outside the allowed range; round 4, trained on about 800 such events, got 1,000
and 298, with none of those. Its two misses are long dependent lists.)

(Acme Mutual's row is its round 27 model, published 2026-11-18: round 25 got 999 of 1,000 fresh and
296 of 300 hard-case events, three of the misses a health answer written with its neighbour's yes or
no. Round 27 shows each kept answer's value in its check line and got every event right. Its
hard-case set is the current generator's, which has more three- and four-answer events than the one
round 25 was run on; the 1,000 fresh events are the same.)

The four models published first got 1 to 3 fresh events in 1,000 wrong while passing the gate; the
current four got none wrong in 4,000 fresh events and 6 wrong in 1,200 hard cases, all long dependent
lists in the two EOI Status models. That is the effect of training on what each earlier model got
wrong, and it is not a proof of zero errors: serve them with the guard on. No
wrong answer broke the schema or leaked PHI. The wrong answers are of two kinds. Decisions: an
enrollment accepted that should be rejected (Northwind, 7 of its 8), an EOI status accepted for an
employer the administrator does not handle (Beacon, 2). Copying: a dependent or insured list with an
item wrong (4), an ID with an extra digit (1), and, on events with four health answers, a kept answer
written with its neighbour's yes or no (Acme, 3).

**The note check.** Every answer starts with lines the model writes itself, and
`Codebook.notes_for` gives what those lines should be; an answer whose lines differ is flagged. It
never flagged a right answer in 4,600 events, and it caught all 8 enrollment decision errors, but none
of the 9 other errors: the model's working was right and the slip came after it. For the v7 models the
expected lines come from the carrier's rules, so the check is the rules applied to the model's
working. It flags an answer; it does not correct one. A serving path that must not send a wrong
record therefore needs the full comparison with the reference student's record, with a disagreement
(1 to 3 per 1,000) held for a person.

**The guard.** `ldexforge/guard.py` is that comparison. With `LDEXFORGE_GUARD=auto` the serving
engine (`scripts/llm/llm_engine.py`) releases an answer only if the reader's reference student
(`proofs/<USE CASE>/<READER>/student.json`) maps the event to the same record and the model's notes
are the ones the event calls for. Otherwise the reply is `HELD for review (...)` in place of a
payload, with the reasons (field names, never values) in the response and, with
`LDEXFORGE_GUARD_LOG`, in a log. It never substitutes the reference student's record, and it stops
the engine if it cannot load one. Replayed over the 4,600 evaluated events it **held all 17 wrong
answers and released none**; it also held 1 right answer, a hard-case event where the reference
student itself was wrong. The gate does not use the guard: it judges the model alone.

```bash
LDEXFORGE_GUARD=auto LDEXFORGE_GUARD_LOG=build/holds.jsonl DREAMREADER_ENGINE=<engine wrapper> dreamreader serve
```

The trained LLM students behind the published reports are stored in `models/` with Git LFS
(`models/README.md` lists them, their gate results and their speed: 5-6 seconds an event for EOI
Status and 11-14 for enrollment on a 4-thread CPU). All four reproduce their published results when
gated from the stored files. Gate a stored model again without training:

```bash
LLM_REPORTS=build/regate DREAMREADER_SRC=../dreamreader/go sh scripts/llm/prove-llm.sh usecases/ldex-eois-ci/usecase.xml models/LDEX-EOIS-CI 300
```

Train and gate an LLM student (needs `build/llm-venv` from `requirements-llm.txt`, see `agent.md` §4, and a Hugging Face base in
`build/hf/`). Round 0 trains a first adapter. Each later round finds the served model's failures,
trains on variants of them, and gates again through DreamReader:

```bash
BASE=build/hf/SmolLM2-135M FORMAT=llmformat-v3 RANK=64 GC=1 sh scripts/llm/round.sh usecases/ldex-eois-ci/usecase.xml ORBIT-BENEFITS build/llm-v3/ORBIT-BENEFITS 0
```

```bash
FORMAT=llmformat-v3 RANK=64 GC=1 sh scripts/llm/round.sh usecases/ldex-eois-ci/usecase.xml ORBIT-BENEFITS build/llm-v3/ORBIT-BENEFITS 1
```

To train two readers at once, `scripts/llm/run-round.sh` wraps a round with the published defaults
and marks its end in the log, and `scripts/llm/gate-rounds.sh` waits for the listed rounds and gates
them one at a time:

```bash
NO_GATE=1 THREADS=2 TPB=2048 sh scripts/llm/run-round.sh usecases/ldex-bem2-vol-ci-dental/usecase.xml ACME-MUTUAL build/llm-v3/ACME-MUTUAL 19
```

```bash
DREAMREADER_SRC=../dreamreader/go sh scripts/llm/gate-rounds.sh usecases/ldex-bem2-vol-ci-dental/usecase.xml 100 build/llm-v3/ACME-MUTUAL:19 build/llm-v3/NORTHWIND-DENTAL:10
```

`scripts/prove.sh` runs everything for all three use cases: tests, oracle check, HIPAA preflight,
the circular build, ledger verification, SFT export, batch proofs and the DreamReader serving proof.
With `LLM_PROVE=1` it also gates the trained LLM students. It writes
`proofs/PROOF-LOG.txt` and `proofs/SHA256SUMS`.

Every person in this repository is synthetic: names come from fixed pools, and SSNs are in the
never-issued 900–999 area.

## License

Copyright (C) 2026 the ldexforge authors.

This program is free software: you can redistribute it and/or modify it under the terms of the GNU
General Public License as published by the Free Software Foundation, either version 3 of the License,
or (at your option) any later version. It is distributed in the hope that it will be useful, but
WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR
PURPOSE. See `LICENSE` for the full text (SPDX: `GPL-3.0-or-later`).

That covers everything in this repository: the code, the use cases, the documentation, the proofs
and the trained models in `models/`. The models are fine-tuned from SmolLM2-135M, which Hugging Face
publishes under the Apache License 2.0.

LIMRA's LDEx schemas and guides are not part of this repository and are not covered by this license.
They stay under LIMRA's own terms, and you need your own copy from LIMRA to run the official use cases.
