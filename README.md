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

## Two use cases

| Use case | Output | Reader specs | Needs |
|---|---|---|---|
| `usecases/ldex-bem2-vol-ci-dental/` (**official**) | LDEx BEM 2.0 `Transmission`; rejections as LDEx RSP 2.0 `TransmissionResponse` | LDEx BCM 1.0 group configurations, plus partner terms | LIMRA's free LDEx release zips, unpacked with `scripts/ldex_vendor.py` |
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

| Use case | Reader | Iterations | Corpus | Tests | Holdout | Final exam (2,000 never-seen) | Falsifiers | Through DreamReader | Weights sha256 (first 16) |
|---|---|---|---|---|---|---|---|---|---|
| **LDEx BEM 2.0** (official) | ACME-MUTUAL | 21 | 738 | 22/22 | 100% | 100% | 13/13 (F1–F12) | 22/22, 300/300 | `5fc5c87337c9bf3b` |
| **LDEx BEM 2.0** (official) | NORTHWIND-DENTAL | 10 | 646 | 22/22 | 100% | 100% | 13/13 (F1–F12) | 22/22, 300/300 | `b615feb242e8da64` |
| stand-in | ACME-MUTUAL | 11 | 674 | 20/20 | 100% | 100% | 12/12 (no F12) | 20/20, 300/300 | `c0173170380f29b3` |
| stand-in | NORTHWIND-DENTAL | 14 | 806 | 20/20 | 100% | 100% | 12/12 (no F12) | 20/20, 300/300 | `0af6448bc60da7a1` |

Iteration 0 (6 new-hire dental elections) passes 2/22 official tests and 1% of the holdout. Every
official payload, accepted or rejected, validated against LIMRA's own BEM 2.0 or RSP 2.0 XSD. The
last run used LDEx packages with `MANIFEST.sha256` = `1d67c2b3…`, dreamreader `1.5.4+corwin.6`,
Python 3.13 and libxml 2.9.14.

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

`scripts/prove.sh` runs everything for both use cases: tests, oracle check, HIPAA preflight, the
circular build, ledger verification, SFT export and the DreamReader serving proof. It writes
`proofs/PROOF-LOG.txt` and `proofs/SHA256SUMS`.

Every person in this repository is synthetic: names come from fixed pools, and SSNs are in the
never-issued 900–999 area.
