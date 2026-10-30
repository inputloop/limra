# Compliance mapping

The table below says how each obligation is met in the toolchain and where the proof is. "Preflight"
means `python3 -m ldexforge compliance`. F-numbers are falsifiers in `ldexforge/forge.py`, run on
every gate attempt and recorded in each reader's `ledger.jsonl`.

This maps engineering controls to rules. It is not a legal opinion, a risk analysis (164.308(a)(1))
or a certification. A real deployment still needs its own risk analysis, policies, workforce
training and signed BAAs.

| Obligation | Cite | Mechanism | Evidence |
|---|---|---|---|
| LDEx structure, element order, code lists | LDEx BEM 2.0 / RSP 2.0 (official use case); stand-in XSD otherwise | Every payload is built from the XSD's own order and validated by `xmllint --schema` against LIMRA's schema | F3; `payload_problems.xsd` in every ledger entry |
| The schema gate is the real one | LDEx release packages | Accepts LIMRA's 2.0 reference instances, rejects all 69 defective 2.0-package samples | F12 |
| LDEx companion-guide security: SFTP or HTTPS with CA certificates, authenticated, PHI encrypted at rest, OAuth 2.0 + JWT for REST, transmission logs | LDEx BEM 2.0 companion guide 1.2, 2.3 | Partner terms declare transport, auth and encryption; the preflight fails without them; the ledger is the transmission log for the build | Preflight; F10 |
| Health answers under LDEx's "send everything available" | LDEx BEM 2.0 guiding principles vs 164.502(b) | Only answers to questions in the plan's BCM `BenefitPlanQuestionID`, as `AnswerIndicator`; never detail; partner `Withhold` list | F1, F2; T07 |
| Reader companion-guide rules (products, plan crosswalk, age limits, guaranteed issue) | Trading-partner agreement | Reader spec XML; `gates.conformance`; hand-written test cases per reader | tests 20/20 per reader; F2 |
| Minimum necessary | 164.502(b), 164.514(d) | Optional elements are sent only if the reader's `PermittedOptional` lists them. PHI-only source fields (`health_answers`, `notes`) never reach a payload | F1, F2; test cases T07, T08; T01 for SSN by reader |
| No PHI in training data | 164.502(a), 164.514(b) | Synthetic people only: pooled names, SSNs in 900–999, `synthetic: true` | F5 |
| Train/test separation (an honest score) | Good practice | Held-out sets never feed the generator; leakage check on people and IDs | F6 |
| Gates have teeth | Good practice | Planted defects (PHI in a name, an extra element, a bad code, a foreign plan, a wrong date) must each be caught; an untrained student and a leaky student must fail | F7, F8a, F8b |
| Integrity and reproducibility | 164.312(c)(1) | Training is deterministic; weights are hashed; retraining from the corpus must give the same hash | F9; `weights_sha256` |
| Audit controls | 164.312(b) | Append-only, sha256-chained ledger of every iteration, fresh-dev batch, falsifier and verdict | F10; `verify-ledger` |
| Business associate agreement | 164.502(e), 164.504(e), 164.314(a) | Each covered-entity or business-associate reader must carry `baaRef` (EOIS readers are business associates) | Preflight |
| Underwriting information (EOI) | 164.502(b) | Decisions and amounts only; `uw_notes`, `medical_codes` and decline detail are PHI-only fields; Beacon's terms also withhold SSN and names | F1, F2; EOIS E01, E03, E18, E20 |
| Whole-file integrity of batch transmissions | LDEx BEM guide 2.2, 2.3; CE.1 #2, #9 | Audit counts recomputed and checked; unique IDs; every CoverageEventID and InsuredPartyID resolves within its employee; the latest record per coverage wins; terminations reported once | Batch B1–B8 |
| Transmission security | 164.312(e)(1) | Reader spec must require TLS ≥ 1.2 | Preflight |
| Encryption at rest | 164.312(a)(2)(iv) (addressable today; required in the 2025 NPRM) | Reader spec must declare it | Preflight |
| MFA | Proposed in the 2025 NPRM | Reader spec must declare it | Preflight |
| Retention and disposal | 164.310(d)(2)(i) | Reader spec must declare days and a disposal method | Preflight |
| Access control for the local model server | 164.312(a)(1), (d) | DreamReader on loopback, or `DREAMREADER_API_KEY` set; the proof run uses both | Preflight; `scripts/prove-dreamreader.sh` |
| X12 834 interplay | 162.925 | Flagged as INFO per reader: a health plan must accept 834 if a party asks for it | Preflight |
| Model weights as ePHI | Security Rule | Not triggered (synthetic only). If real PHI is ever used, treat weights, corpora and SFT files as ePHI | Preflight INFO |

## Data flow (who sees what)

```
BenAdmin event (PHI, incl. EOI answers)                       Carrier (covered entity)
   │                                                             ▲
   ▼                                                             │ TLS 1.2+, BAA
 student / LLM on DreamReader (127.0.0.1, API key) ──> gates ──> LDEx payload: minimum necessary,
   (trained on synthetic data only)                     │         no health answers, no notes
                                                        └──> MappingException (no PHI) on a rule hit
EOI answers ──> carrier EOI underwriting channel only (out of scope here, never in the enrollment feed)
```
