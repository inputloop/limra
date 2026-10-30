"""Write a trained LlamaForCausalLM + SentencePiece tokenizer as a GGUF file llama.cpp can run, then
prove the file is right: llama.cpp's logits for a real prompt must match torch's.

    build/llm-venv/bin/python scripts/llm/to_gguf.py --model build/llm/merged-R --tokenizer build/llm/tokenizer.model \
        --usecase U --reader R --out build/llm/R.gguf

Written with the `gguf` library (llama.cpp's own gguf-py, from PyPI), following llama.cpp's tensor
names and its Q/K row permutation for rotary embeddings.  The use case and reader go into the
metadata, so the engine knows how to serialize what the model writes.
"""
import argparse
import os
import sys

import gguf
import numpy as np
import sentencepiece as spm
import torch
from transformers import LlamaForCausalLM

import llm_lib


def permute(w, n_head, n_head_kv=None):
    """HF rotate-half layout -> llama.cpp interleaved layout (as convert_hf_to_gguf.py does)."""
    if n_head_kv is not None and n_head != n_head_kv:
        n_head = n_head_kv
    return w.reshape(n_head, 2, w.shape[0] // n_head // 2, *w.shape[1:]).swapaxes(1, 2).reshape(w.shape)


def write(model_dir, tok_path, out, usecase, reader):
    m = LlamaForCausalLM.from_pretrained(model_dir, torch_dtype=torch.float32)
    c = m.config
    sp = spm.SentencePieceProcessor(model_file=tok_path)
    w = gguf.GGUFWriter(out, "llama")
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
    w.add_bos_token_id(sp.bos_id())
    w.add_eos_token_id(sp.eos_id())
    w.add_unk_token_id(sp.unk_id())
    w.add_add_bos_token(True)
    w.add_add_eos_token(False)
    w.add_add_space_prefix(False)
    w.add_string("ldexforge.usecase", os.path.relpath(os.path.abspath(usecase), llm_lib.HERE))
    w.add_string("ldexforge.reader", reader)
    w.add_string("ldexforge.format", "llmformat-v1")
    sd = {k: v.detach().numpy().astype(np.float32) for k, v in m.state_dict().items()}
    nh, nkv = c.num_attention_heads, c.num_key_value_heads
    w.add_tensor("token_embd.weight", sd["model.embed_tokens.weight"])
    for i in range(c.num_hidden_layers):
        p = "model.layers.%d." % i
        b = "blk.%d." % i
        w.add_tensor(b + "attn_norm.weight", sd[p + "input_layernorm.weight"])
        w.add_tensor(b + "attn_q.weight", permute(sd[p + "self_attn.q_proj.weight"], nh, nh))
        w.add_tensor(b + "attn_k.weight", permute(sd[p + "self_attn.k_proj.weight"], nh, nkv))
        w.add_tensor(b + "attn_v.weight", sd[p + "self_attn.v_proj.weight"])
        w.add_tensor(b + "attn_output.weight", sd[p + "self_attn.o_proj.weight"])
        w.add_tensor(b + "ffn_norm.weight", sd[p + "post_attention_layernorm.weight"])
        w.add_tensor(b + "ffn_gate.weight", sd[p + "mlp.gate_proj.weight"])
        w.add_tensor(b + "ffn_up.weight", sd[p + "mlp.up_proj.weight"])
        w.add_tensor(b + "ffn_down.weight", sd[p + "mlp.down_proj.weight"])
    w.add_tensor("output_norm.weight", sd["model.norm.weight"])
    w.add_tensor("output.weight", sd["lm_head.weight"])
    w.write_header_to_file()
    w.write_kv_data_to_file()
    w.write_tensors_to_file()
    w.close()
    return m, sp


def verify(m, sp, out, prompt_text):
    """llama.cpp and torch must agree on the next-token distribution for a real prompt."""
    from llama_cpp import Llama
    ids = [sp.bos_id()] + sp.encode(prompt_text)
    with torch.no_grad():
        ref = m(torch.tensor([ids])).logits[0].numpy()
    ll = Llama(model_path=out, n_ctx=len(ids) + 8, logits_all=True, verbose=False, n_threads=4)
    ll.eval(ids)
    got = np.array(ll.scores[:len(ids)])
    diff = float(np.max(np.abs(got - ref)))
    scale = float(np.max(np.abs(ref)))
    same_argmax = float(np.mean(got.argmax(-1) == ref.argmax(-1)))
    # tokenizer agreement too: llama.cpp must cut the text exactly as SentencePiece does
    tok_same = ll.tokenize(prompt_text.encode("utf-8"), add_bos=True, special=False) == ids
    return diff, scale, same_argmax, tok_same


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--tokenizer", required=True)
    ap.add_argument("--usecase", required=True)
    ap.add_argument("--reader", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    m, sp = write(a.model, a.tokenizer, a.out, a.usecase, a.reader)
    uc = llm_lib.UseCase(a.usecase)
    ev = next(t.event for t in uc.tests if t.id == "T03")
    diff, scale, agree, tok_same = verify(m, sp, a.out, llm_lib.llmformat.prompt(a.reader, ev))
    rel = diff / max(scale, 1e-9)
    ok = rel < 2e-3 and agree == 1.0 and tok_same       # float32 kernels differ in summation order
    print("wrote %s (%.1f MB); max |logit diff| llama.cpp vs torch = %.2e (%.3f%% of max |logit| %.1f); "
          "argmax agreement %.1f%%; tokenizer %s; %s"
          % (a.out, os.path.getsize(a.out) / 1e6, diff, 100 * rel, scale, 100 * agree,
             "identical" if tok_same else "DIFFERS", "MATCH" if ok else "MISMATCH"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
