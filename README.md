# limra: ldexforge

`ldexforge` is a toolchain that trains a local model to turn benefits-enrollment events into
**official LIMRA LDEx** payloads for a named receiving party (a **reader**). The model keeps LDEx's
structure and HIPAA's minimum-necessary rule as part of what it learns. Training runs through a
circular, test-driven process, and the result is served through **DreamReader**.

- **Hand-back for an agent:** [`agent.md`](agent.md)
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

The **LLM student** runs end to end: a pretrained SmolLM2-135M, LoRA-fine-tuned per reader on CPU,
improved by circular rounds on its own failures, exported to GGUF (checked against torch), served by
DreamReader through llama.cpp, and gated. It does **not pass yet**: the best reader (Orbit Benefits,
EOI) is at 19/20 tests and 99% of the holdout, after it learned to write its amount comparisons before deciding. `agent.md` §4 has every run and what each fix bought.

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

`scripts/prove.sh` runs everything for all three use cases: tests, oracle check, HIPAA preflight,
the circular build, ledger verification, SFT export, batch proofs and the DreamReader serving proof.
With `LLM_PROVE=1` it also gates the trained LLM students. It writes
`proofs/PROOF-LOG.txt` and `proofs/SHA256SUMS`.

Every person in this repository is synthetic: names come from fixed pools, and SSNs are in the
never-issued 900–999 area.
