# Trained models

The language-model students whose gate reports are in `proofs/<USE CASE>/<READER>/llm/`, as the GGUF
files DreamReader served for those reports. They are stored with Git LFS (`git lfs pull` after
cloning; `GIT_LFS_SKIP_SMUDGE=1 git clone ...` skips the 2.6 GB download).

| File | Base | Format | Gate result |
|---|---|---|---|
| `LDEX-EOIS-CI/ORBIT-BENEFITS.gguf` | SmolLM2-135M | llmformat-v3 | PASS, 300/300 holdout |
| `LDEX-EOIS-CI/BEACON-HR.gguf` | SmolLM2-135M | llmformat-v3 | PASS, 300/300 holdout |
| `LDEX-BEM2-VOL-CI-DENTAL/ACME-MUTUAL.gguf` | SmolLM2-135M | llmformat-v5 | FAIL: 22/22 tests, 99% of 100 holdout (round 19) |
| `LDEX-BEM2-VOL-CI-DENTAL/NORTHWIND-DENTAL.gguf` | SmolLM2-135M | llmformat-v4 | FAIL: 22/22 tests, 99% of 100 holdout (round 4) |

The two enrollment models do not pass the gate. They are stored as the best so far, not as models to
use.

All four were gated again from these files on 2026-11-10 and gave the results above. Time per event
through DreamReader, one request at a time, llama.cpp on 4 CPU threads, no GPU:

| Model | Events | Seconds | Per event |
|---|---|---|---|
| Orbit Benefits | 320 | 1,782 | 5.6 s |
| Beacon HR | 320 | 1,617 | 5.1 s |
| Acme Mutual | 122 | 1,739 | 14.3 s |
| Northwind Dental | 122 | 1,341 | 11.0 s |

Enrollment events take longer because the payloads and the notes the model writes first are several
times longer. `prove-llm.sh` writes the figure for each run to `timing.txt` beside the report.

Each file is float32, fine-tuned from SmolLM2-135M (Apache-2.0) on synthetic events only, and carries
its use case, reader and text format in its GGUF metadata. The models are released under GPL-3.0-or-later,
like the rest of the repository (see `LICENSE`). `SHA256SUMS` lists the checksums:

    (cd models && sha256sum -c SHA256SUMS)

Gate a stored model again, without training anything (needs `build/llm-venv` for llama.cpp and a
DreamReader checkout; reports go to the directory named by `LLM_REPORTS`):

    LLM_REPORTS=build/regate DREAMREADER_SRC=../dreamreader/go \
      sh scripts/llm/prove-llm.sh usecases/ldex-eois-ci/usecase.xml models/LDEX-EOIS-CI 300
