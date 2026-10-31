"""Write a trained causal LM (Llama, SmolLM2, Qwen2) as a GGUF file llama.cpp can run, then prove the file is right:
llama.cpp must cut the prompt into the same tokens and its logits for it must match torch's.

    build/llm-venv/bin/python scripts/llm/to_gguf.py --model build/llm/merged-R --tokenizer build/llm/tokenizer.model \
        --usecase U --reader R --out build/llm/R.gguf

The tokenizer is either our SentencePiece model (a `.model` file, from the base stage) or a pretrained
model's byte-level BPE tokenizer (a directory with tokenizer.json, e.g. SmolLM2; pass --pre for
llama.cpp's pre-tokenizer name, "smollm" for SmolLM2).

Written with the `gguf` library (llama.cpp's own gguf-py, from PyPI), following llama.cpp's tensor
names and its Q/K row permutation for rotary embeddings.  The use case and reader go into the
metadata, so the engine knows how to serialize what the model writes.
"""
import argparse
import json
import os
import sys

import gguf
import numpy as np
import sentencepiece as spm
import torch
from transformers import AutoModelForCausalLM

import llm_lib


def permute(w, n_head, n_head_kv=None):
    """HF rotate-half layout -> llama.cpp interleaved layout (as convert_hf_to_gguf.py does)."""
    if n_head_kv is not None and n_head != n_head_kv:
        n_head = n_head_kv
    return w.reshape(n_head, 2, w.shape[0] // n_head // 2, *w.shape[1:]).swapaxes(1, 2).reshape(w.shape)


class SPTok:
    def __init__(self, path):
        self.sp = spm.SentencePieceProcessor(model_file=path)
        self.bos, self.eos = self.sp.bos_id(), self.sp.eos_id()

    def encode(self, text):
        return self.sp.encode(text)

    def write(self, w, n_vocab=0):
        sp = self.sp
        w.add_tokenizer_model("llama")
        w.add_tokenizer_pre("default")
        toks, scores, types = [], [], []
        for i in range(sp.get_piece_size()):
            toks.append(sp.id_to_piece(i).encode("utf-8"))
            scores.append(sp.get_score(i))
            if sp.is_unknown(i):
                types.append(gguf.TokenType.UNKNOWN)
            elif sp.is_control(i):
                types.append(gguf.TokenType.CONTROL)
            elif sp.is_byte(i):
                types.append(gguf.TokenType.BYTE)
            elif sp.is_unused(i):
                types.append(gguf.TokenType.UNUSED)
            elif sp.id_to_piece(i) == "\n":
                types.append(gguf.TokenType.USER_DEFINED)
            else:
                types.append(gguf.TokenType.NORMAL)
        w.add_token_list(toks)
        w.add_token_scores(scores)
        w.add_token_types(types)
        w.add_bos_token_id(self.bos)
        w.add_eos_token_id(self.eos)
        w.add_unk_token_id(sp.unk_id())
        w.add_add_bos_token(True)
        w.add_add_eos_token(False)
        w.add_add_space_prefix(False)


class BPETok:
    """A Hugging Face byte-level BPE tokenizer (tokenizer.json), written the way llama.cpp's own
    converter writes GPT-2-style vocabularies: tokens by id, merges, special tokens as CONTROL."""

    def __init__(self, path, pre):
        from transformers import AutoTokenizer
        self.t = AutoTokenizer.from_pretrained(path)
        self.bos, self.eos = self.t.bos_token_id, self.t.eos_token_id
        self.pre = pre
        with open(os.path.join(path, "tokenizer.json"), encoding="utf-8") as f:
            self.j = json.load(f)

    def encode(self, text):
        return self.t.encode(text, add_special_tokens=False)

    def write(self, w, n_vocab=0):
        vocab = dict(self.j["model"]["vocab"])
        special = set()
        for a in self.j.get("added_tokens", []):
            vocab[a["content"]] = a["id"]
            if a.get("special"):
                special.add(a["id"])
        n = max(max(vocab.values()) + 1, n_vocab)      # Qwen2.5 pads its embedding past the tokenizer
        toks = ["[PAD%d]" % i for i in range(n)]
        types = [gguf.TokenType.UNUSED] * n
        for tok, i in vocab.items():
            toks[i] = tok
            types[i] = gguf.TokenType.CONTROL if i in special else gguf.TokenType.NORMAL
        merges = [m if isinstance(m, str) else " ".join(m) for m in self.j["model"]["merges"]]
        w.add_tokenizer_model("gpt2")
        w.add_tokenizer_pre(self.pre)
        w.add_token_list(toks)
        w.add_token_types(types)
        w.add_token_merges(merges)
        if self.bos is not None:            # Qwen2.5 has none, and is trained without one
            w.add_bos_token_id(self.bos)
        w.add_eos_token_id(self.eos)
        if self.t.unk_token_id is not None:
            w.add_unk_token_id(self.t.unk_token_id)
        w.add_add_bos_token(False)          # the engine and the trainer put BOS in themselves
        w.add_add_eos_token(False)


ARCHS = {"llama": "llama", "qwen2": "qwen2"}      # HF model_type -> llama.cpp architecture


def write(model_dir, tok, out, usecase, reader):
    m = AutoModelForCausalLM.from_pretrained(model_dir, dtype=torch.float32)
    c = m.config
    if c.model_type not in ARCHS:
        raise SystemExit("no GGUF writer for model_type %r (have %s)" % (c.model_type, ", ".join(ARCHS)))
    arch = ARCHS[c.model_type]
    w = gguf.GGUFWriter(out, arch)
    w.add_name("ldexforge-%s" % reader.lower())
    w.add_context_length(c.max_position_embeddings)
    w.add_embedding_length(c.hidden_size)
    w.add_block_count(c.num_hidden_layers)
    w.add_feed_forward_length(c.intermediate_size)
    w.add_head_count(c.num_attention_heads)
    w.add_head_count_kv(c.num_key_value_heads)
    w.add_rope_dimension_count(c.hidden_size // c.num_attention_heads)
    w.add_rope_freq_base(getattr(c, "rope_theta", None) or c.rope_parameters["rope_theta"])
    w.add_layer_norm_rms_eps(c.rms_norm_eps)
    w.add_vocab_size(c.vocab_size)
    w.add_file_type(gguf.LlamaFileType.ALL_F32)
    tok.write(w, c.vocab_size)
    w.add_string("ldexforge.usecase", os.path.relpath(os.path.abspath(usecase), llm_lib.HERE))
    w.add_string("ldexforge.reader", reader)
    w.add_string("ldexforge.format", llm_lib.model_format(model_dir))
    sd = {k: v.detach().numpy().astype(np.float32) for k, v in m.state_dict().items()}
    nh, nkv = c.num_attention_heads, c.num_key_value_heads
    w.add_tensor("token_embd.weight", sd["model.embed_tokens.weight"])
    for i in range(c.num_hidden_layers):
        p = "model.layers.%d." % i
        b = "blk.%d." % i
        w.add_tensor(b + "attn_norm.weight", sd[p + "input_layernorm.weight"])
        if arch == "llama":                 # llama.cpp's llama rope is interleaved; qwen2 uses HF's layout (NEOX)
            w.add_tensor(b + "attn_q.weight", permute(sd[p + "self_attn.q_proj.weight"], nh, nh))
            w.add_tensor(b + "attn_k.weight", permute(sd[p + "self_attn.k_proj.weight"], nh, nkv))
        else:
            w.add_tensor(b + "attn_q.weight", sd[p + "self_attn.q_proj.weight"])
            w.add_tensor(b + "attn_k.weight", sd[p + "self_attn.k_proj.weight"])
        w.add_tensor(b + "attn_v.weight", sd[p + "self_attn.v_proj.weight"])
        for x in ("q", "k", "v"):           # qwen2 has attention biases
            if p + "self_attn.%s_proj.bias" % x in sd:
                w.add_tensor(b + "attn_%s.bias" % x, sd[p + "self_attn.%s_proj.bias" % x])
        w.add_tensor(b + "attn_output.weight", sd[p + "self_attn.o_proj.weight"])
        w.add_tensor(b + "ffn_norm.weight", sd[p + "post_attention_layernorm.weight"])
        w.add_tensor(b + "ffn_gate.weight", sd[p + "mlp.gate_proj.weight"])
        w.add_tensor(b + "ffn_up.weight", sd[p + "mlp.up_proj.weight"])
        w.add_tensor(b + "ffn_down.weight", sd[p + "mlp.down_proj.weight"])
    w.add_tensor("output_norm.weight", sd["model.norm.weight"])
    w.add_tensor("output.weight", sd.get("lm_head.weight", sd["model.embed_tokens.weight"]))  # tied in SmolLM2 and Qwen2.5
    w.write_header_to_file()
    w.write_kv_data_to_file()
    w.write_tensors_to_file()
    w.close()
    return m


def verify(m, tok, out, prompt_text):
    """llama.cpp and torch must agree on the next-token distribution for a real prompt."""
    from llama_cpp import Llama
    head = [tok.bos] if tok.bos is not None else []
    ids = head + tok.encode(prompt_text)
    with torch.no_grad():
        ref = m(torch.tensor([ids])).logits[0].numpy()
    # an f32 KV cache: the default f16 cache rounds keys and values, which is serving noise, not a writer bug
    ll = Llama(model_path=out, n_ctx=len(ids) + 8, logits_all=True, verbose=False, n_threads=4, type_k=0, type_v=0)
    ll.eval(ids)
    got = np.array(ll.scores[:len(ids)])
    diff = float(np.max(np.abs(got - ref)))
    scale = float(np.max(np.abs(ref)))
    same_argmax = float(np.mean(got.argmax(-1) == ref.argmax(-1)))
    # a differing top token is a float tie only if torch itself scores llama.cpp's pick within the error
    rows = np.arange(len(ids))
    margin = ref[rows, ref.argmax(-1)] - ref[rows, got.argmax(-1)]
    ties_only = bool(np.all(margin <= 2 * diff))
    # tokenizer agreement too: llama.cpp must cut the text exactly as SentencePiece does
    tok_same = head + ll.tokenize(prompt_text.encode("utf-8"), add_bos=False, special=False) == ids
    return diff, scale, same_argmax, tok_same, ties_only, float(margin.max())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--tokenizer", required=True)
    ap.add_argument("--usecase", required=True)
    ap.add_argument("--reader", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--pre", default=None, help="llama.cpp pre-tokenizer name for a BPE tokenizer "
                    "(default from the model type: smollm for llama, qwen2 for qwen2)")
    a = ap.parse_args()
    if a.pre is None:
        with open(os.path.join(a.model, "config.json")) as f:
            a.pre = {"qwen2": "qwen2"}.get(json.load(f).get("model_type"), "smollm")
    tok = SPTok(a.tokenizer) if a.tokenizer.endswith(".model") else BPETok(a.tokenizer, a.pre)
    m = write(a.model, tok, a.out, a.usecase, a.reader)
    uc = llm_lib.UseCase(a.usecase)
    ev = next((t.event for t in uc.tests if t.id == "T03"), uc.tests[0].event)   # any real prompt will do
    diff, scale, agree, tok_same, ties_only, worst = verify(m, tok, a.out, llm_lib.llmformat.prompt(a.reader, ev))
    rel = diff / max(scale, 1e-9)
    ok = rel < 1e-4 and ties_only and tok_same       # f32 cache: measured 3e-6 on SmolLM2 and Qwen2.5
    print("wrote %s (%.1f MB); max |logit diff| llama.cpp vs torch = %.2e (%.4f%% of max |logit| %.1f); "
          "argmax agreement %.1f%% (largest torch margin at a disagreement %.2e: %s); tokenizer %s; %s"
          % (a.out, os.path.getsize(a.out) / 1e6, diff, 100 * rel, scale, 100 * agree, worst,
             "float ties only" if ties_only else "REAL DISAGREEMENT", "identical" if tok_same else "DIFFERS", "MATCH" if ok else "MISMATCH"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
