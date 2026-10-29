# limra: ldexforge

`ldexforge` is a toolchain that trains a local model to turn benefits-enrollment events into
LDEx-shaped XML payloads for a named receiving party (a **reader**). The model keeps LIMRA's
structure and HIPAA's minimum-necessary rule as part of what it learns. Training runs through a
circular, test-driven process, and the result is served through **DreamReader**.

- **Hand-back for an agent:** [`agent.md`](agent.md)
- **Research (LIMRA/LDEx, HIPAA, DreamReader, with sources):** [`docs/RESEARCH.md`](docs/RESEARCH.md)
- **Compliance mapping:** [`docs/COMPLIANCE.md`](docs/COMPLIANCE.md)
- **Swapping in LIMRA's official XSD:** [`docs/OFFICIAL-SWAP.md`](docs/OFFICIAL-SWAP.md)
- **Proof log from the last full run:** [`proofs/PROOF-LOG.txt`](proofs/PROOF-LOG.txt)

> LIMRA is the Life Insurance and Market Research Association. Its LDEx standard covers **workplace
> benefits**, not healthcare in general. Some of those products are HIPAA health plans (dental,
> vision, hospital indemnity, critical illness). The demo use case uses them so HIPAA plainly applies.
> The schema here is an **LDEx-shaped stand-in**, because the official XSD needs a limra.com login.

## The process

```
 use case (XML) ── readers (XML specs) ── test cases (XML, hand-written)
        │                                        │
        ▼                                        ▼
 oracle (reference rules) ◄── checked by ── expectations
        │ labels
        ▼
 seed corpus (6 synthetic events) ─► fit student ─► tests + dev pool + holdout ─► gate? ──no──┐
        ▲                                                                       │yes         │
        └──── label (oracle) ◄── generate variants of every failure ◄─────────────┼────────────┘
              (deterministic, or a DreamReader LLM)                              ▼
                                         3 fresh clean dev batches ─► 11 falsifiers ─► PASS
                                                                                  │
                         GGUF ─► DreamReader store ─► served on 127.0.0.1 ─► gated again over its API
```

## Results (last run, `proofs/`)

| Reader | Iterations | Corpus | Tests | Holdout | Final exam (2,000 never-seen) | Falsifiers | Through DreamReader |
|---|---|---|---|---|---|---|---|
| ACME-MUTUAL | 11 | 674 | 20/20 | 100% | 100% | 11/11 | 20/20, 300/300 |
| NORTHWIND-DENTAL | 14 | 806 | 20/20 | 100% | 100% | 11/11 | 20/20, 300/300 |

Iteration 0, trained on the seed corpus only, passed **0/20** tests with 1.7% on the holdout. That
failure is itself checked (falsifier F8a). Training is deterministic: a rebuild gives the same
weights hashes (`cd3fde1c…`, `f979a566…`).

## Run it

Requirements: Python 3.9 or later (standard library only), `xmllint` (libxml2-utils), and Go plus a
DreamReader checkout for the serving proof.

```bash
python3 -m unittest discover -s tests
```

```bash
python3 -m ldexforge check-oracle
```

```bash
python3 -m ldexforge compliance
```

```bash
python3 -m ldexforge forge --out proofs
```

```bash
DREAMREADER_SRC=../dreamreader/go sh scripts/prove.sh
```

`scripts/prove.sh` runs all of the above, plus ledger verification, SFT export and the DreamReader
serving proof. It writes `proofs/PROOF-LOG.txt` and `proofs/SHA256SUMS`.

## Layout

| Path | What |
|---|---|
| `model/ldex-shaped-bem.xsd` | The model: structure, order, code lists (stand-in for LDEx BEM) |
| `usecases/vol-ci-dental/` | The use case, two reader specs and 20 test cases, all XML |
| `ldexforge/` | The toolchain: `spec`, `model`, `xmlio`, `oracle`, `synth`, `student`, `gates`, `forge`, `dream`, `engine`, `compliance`, `cli` |
| `scripts/prove.sh`, `scripts/prove-dreamreader.sh` | Rebuild every proof |
| `proofs/<usecase>/<reader>/` | Ledger, weights, corpus, sample payloads, SFT sample, summary |
| `tests/` | Unit tests |

Every person in this repository is synthetic: names come from fixed pools, and SSNs are in the
never-issued 900–999 area.
