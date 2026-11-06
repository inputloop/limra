"""Merge a LoRA adapter into its base and save it as a standalone model a new reader can start from.

    build/llm-venv/bin/python scripts/llm/merge.py --base B --adapter A --format llmformat-v4 --out DIR

Round 0 of round.sh then takes BASE=DIR: the way a new reader starts from a passing (or best) reader
of the same standard (Beacon HR from Orbit Benefits; Northwind Dental from Acme Mutual).
"""
import argparse
import os

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--adapter", required=True)
    ap.add_argument("--format", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    m = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(a.base, dtype=torch.float32), a.adapter)
    m.merge_and_unload().save_pretrained(a.out, safe_serialization=True)
    AutoTokenizer.from_pretrained(a.base).save_pretrained(a.out)
    with open(os.path.join(a.out, "ldexforge-format.txt"), "w") as f:
        f.write(a.format + "\n")
    print("merged %s onto %s -> %s (%s)" % (a.adapter, a.base, a.out, a.format))


if __name__ == "__main__":
    main()
