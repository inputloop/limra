# Trained models

The language-model students whose gate reports are in `proofs/<USE CASE>/<READER>/llm/`, as the GGUF
files DreamReader served for those reports. They are stored with Git LFS (`git lfs pull` after
cloning; `GIT_LFS_SKIP_SMUDGE=1 git clone ...` skips the 2.6 GB download).

| File | Base | Format | Gate result |
|---|---|---|---|
| `LDEX-EOIS-CI/ORBIT-BENEFITS.gguf` | SmolLM2-135M | llmformat-v3 | PASS, 300/300 holdout |
| `LDEX-EOIS-CI/BEACON-HR.gguf` | SmolLM2-135M | llmformat-v3 | PASS, 300/300 holdout |
| `LDEX-BEM2-VOL-CI-DENTAL/ACME-MUTUAL.gguf` | SmolLM2-135M | llmformat-v7 | PASS, 300/300 holdout (round 25) |
| `LDEX-BEM2-VOL-CI-DENTAL/NORTHWIND-DENTAL.gguf` | SmolLM2-135M | llmformat-v7 | PASS, 300/300 holdout (round 14) |

All four pass their use case's gate: every test and all 300 holdout events, with no schema, PHI,
minimum-necessary or conformance problem.

The two EOI Status models were gated again from these files on 2026-11-10 and gave the results above;
the two enrollment models' figures are from their passing gates on 2026-11-14. Time per event
through DreamReader, one request at a time, llama.cpp on 4 CPU threads, no GPU:

| Model | Events | Seconds | Per event |
|---|---|---|---|
| Orbit Benefits | 320 | 1,782 | 5.6 s |
| Beacon HR | 320 | 1,617 | 5.1 s |
| Acme Mutual | 322 | 3,640 | 11.3 s |
| Northwind Dental | 322 | 1,884 | 5.9 s |

Acme Mutual takes longer than Northwind Dental on the same events: it accepts more of them (it sells
critical illness as well as dental), and an accepted enrollment is a much longer document than a
rejection. `prove-llm.sh` writes the figure for each run to `timing.txt` beside the report.

Each file is float32, fine-tuned from SmolLM2-135M (Apache-2.0) on synthetic events only, and carries
its use case, reader and text format in its GGUF metadata. The models are released under GPL-3.0-or-later,
like the rest of the repository (see `LICENSE`). `SHA256SUMS` lists the checksums:

    (cd models && sha256sum -c SHA256SUMS)

Gate a stored model again, without training anything (needs `build/llm-venv` for llama.cpp and a
DreamReader checkout; reports go to the directory named by `LLM_REPORTS`):

    LLM_REPORTS=build/regate DREAMREADER_SRC=../dreamreader/go \
      sh scripts/llm/prove-llm.sh usecases/ldex-eois-ci/usecase.xml models/LDEX-EOIS-CI 300
