#!/bin/sh
# train-all.sh -- the LLM student recipe, start to finish, for one use case.
#   sh scripts/llm/train-all.sh [usecase.xml] [base-minutes] [lora-minutes]
# Writes build/llm/<USE CASE ID>/: tokenizer, base model, one LoRA adapter and one merged model per
# reader.  Then `sh scripts/llm/prove-llm.sh <usecase.xml> build/llm/<ID>` serves and gates them.
#
# Needs the ML venv (CPU is enough; the default sizes train in about 2.5 hours on 4 cores):
#   python3 -m venv build/llm-venv
#   build/llm-venv/bin/pip install torch transformers peft sentencepiece safetensors numpy "protobuf<6" \
#       "llama-cpp-python[server]==0.3.16" gguf
#
# With a pretrained base model (when the network allows Hugging Face): skip the base stage and pass
# --base-model /path/to/checkpoint to the lora stage; it uses that model's own tokenizer.  The GGUF
# step then needs llama.cpp's convert_hf_to_gguf.py, because scripts/llm/to_gguf.py writes only
# SentencePiece Llama models (the kind the base stage makes).
set -eu
HERE=$(cd "$(dirname "$0")/../.." && pwd)
cd "$HERE"
UCX=${1:-usecases/ldex-bem2-vol-ci-dental/usecase.xml}
BASE_MIN=${2:-110}
LORA_MIN=${3:-25}
VPY=build/llm-venv/bin/python
UCID=$(python3 -c 'import sys;from ldexforge.spec import UseCase;print(UseCase(sys.argv[1]).id)' "$UCX")
READERS=$(python3 -c 'import sys;from ldexforge.spec import UseCase;print(" ".join(r.id for r in UseCase(sys.argv[1]).readers))' "$UCX")
OUT=build/llm/$UCID
mkdir -p "$OUT"
"$VPY" scripts/llm/train.py base --usecase "$UCX" --out "$OUT" --examples 6000 --epochs 6 --minutes "$BASE_MIN" \
  --hidden 320 --layers 6 --heads 8 --kv-heads 4 --ffn 960 --ctx 1536 --tokens-per-batch 12288
for r in $READERS; do
  "$VPY" scripts/llm/train.py lora --usecase "$UCX" --out "$OUT" --reader "$r" --examples 3000 --epochs 2 \
    --minutes "$LORA_MIN" --ctx 1536 --tokens-per-batch 12288 --rank 16
done
echo "trained: $(ls -d "$OUT"/merged-* | tr '\n' ' ')"
