"""Train the LLM student: a SentencePiece tokenizer, a Llama-architecture base model, then a LoRA
fine-tune per reader, merged.  Runs in the ML venv:

    build/llm-venv/bin/python scripts/llm/train.py base --usecase U --out build/llm
    build/llm-venv/bin/python scripts/llm/train.py lora --usecase U --out build/llm --reader R

`base` trains from scratch on every reader's data (the reader is the first prompt line).  With a
pretrained Hugging Face base model instead, skip `base` and pass --base-model to `lora`: the LoRA
step takes any causal LM checkpoint (Llama, SmolLM2 and Qwen2.5 are tested) with its tokenizer.

The loss covers target tokens only; the prompt is context.  Everything is seeded.
"""
import argparse
import json
import math
import os
import random
import time

import sentencepiece as spm
import torch
from transformers import AutoModelForCausalLM, LlamaConfig, LlamaForCausalLM

import llm_lib

BOS, EOS = 1, 2


def tokenizer(out, texts, vocab):
    path = os.path.join(out, "tokenizer")
    os.makedirs(out, exist_ok=True)
    with open(path + ".txt", "w", encoding="utf-8") as f:
        for t in texts:
            f.write(t.replace("\n", " ") + "\n")
    spm.SentencePieceTrainer.train(
        input=path + ".txt", model_prefix=path, vocab_size=vocab, model_type="bpe", character_coverage=1.0,
        split_digits=True, byte_fallback=True, unk_id=0, bos_id=BOS, eos_id=EOS, pad_id=-1,
        user_defined_symbols=["\n"], remove_extra_whitespaces=False, add_dummy_prefix=False,
        normalization_rule_name="identity", num_threads=4, seed_sentencepiece_size=200000,
        input_sentence_size=200000, shuffle_input_sentence=True)
    os.unlink(path + ".txt")
    return spm.SentencePieceProcessor(model_file=path + ".model")


class HFTok:
    """A pretrained base model's own tokenizer (any Hugging Face tokenizer), for the LoRA stage."""

    def __init__(self, path):
        from transformers import AutoTokenizer
        self.t = AutoTokenizer.from_pretrained(path)
        self.bos = self.t.bos_token_id
        self.eos = self.t.eos_token_id

    def encode(self, text):
        return self.t.encode(text, add_special_tokens=False)


def encode(sp, pairs, max_len, bos=BOS, eos=EOS):
    """Rows of (ids, prompt length, decision position).  The decision is the first token of the first
    target line that is not a '#' note: the A/R line.  The notes and the rest are encoded apart so
    that position is exact (a newline is its own token in these tokenizers)."""
    rows = []
    for p, t in pairs:
        a = ([bos] if bos is not None else []) + sp.encode(p)
        lines = t.split("\n")
        k = next((i for i, l in enumerate(lines) if not l.startswith("#")), 0)
        notes = sp.encode("\n".join(lines[:k]) + "\n") if k else []
        b = notes + sp.encode("\n".join(lines[k:])) + [eos]
        ids = a + b
        if len(ids) > max_len:
            continue
        rows.append((ids, len(a), len(a) + len(notes)))
    return rows


def batches(rows, tokens_per_batch, rng):
    rows = sorted(rows, key=lambda r: len(r[0]))
    groups, cur, longest = [], [], 0
    for r in rows:
        longest2 = max(longest, len(r[0]))
        if cur and longest2 * (len(cur) + 1) > tokens_per_batch:
            groups.append(cur)
            cur, longest2 = [], len(r[0])
        cur.append(r)
        longest = longest2
    if cur:
        groups.append(cur)
    rng.shuffle(groups)
    return groups


def collate(group, decision_weight=1.0):
    n = max(len(r[0]) for r in group)
    x = torch.zeros((len(group), n), dtype=torch.long)
    y = torch.full((len(group), n), -100, dtype=torch.long)
    w = torch.zeros((len(group), n))
    att = torch.zeros((len(group), n), dtype=torch.long)
    for i, (ids, plen, dpos) in enumerate(group):
        t = torch.tensor(ids)
        x[i, :len(ids)] = t
        att[i, :len(ids)] = 1
        y[i, plen:len(ids)] = t[plen:]          # loss on the target only
        w[i, plen:len(ids)] = 1.0
        w[i, dpos] = decision_weight            # the A/R token: one per example, however long the rest
    return x, y, att, w


def weighted_loss(model, x, y, att, w):
    """Token cross-entropy, weighted.  With every weight 1 it equals the model's own loss."""
    logits = model(input_ids=x, attention_mask=att).logits[:, :-1]
    ce = torch.nn.functional.cross_entropy(logits.reshape(-1, logits.size(-1)), y[:, 1:].reshape(-1),
                                           ignore_index=-100, reduction="none")
    wt = w[:, 1:].reshape(-1)
    return (ce * wt).sum() / wt.sum()


def run(model, rows, epochs, lr, tokens_per_batch, seed, log, minutes=None, params=None, save=None, save_every=15,
        decision_weight=1.0):
    """Train; `save` (a callable) runs every `save_every` minutes so a killed run keeps its progress."""
    rng = random.Random(seed)
    params = params if params is not None else [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=lr, betas=(0.9, 0.95), weight_decay=0.01)
    steps_per_epoch = len(batches(rows, tokens_per_batch, random.Random(0)))
    total = max(1, steps_per_epoch * epochs)
    warm = min(200, total // 10 + 1)
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min(1.0, (s + 1) / warm) * (0.1 + 0.9 * 0.5 * (1 + math.cos(math.pi * min(1.0, s / total)))))
    model.train()
    t0, step = time.time(), 0
    last_save = t0
    for ep in range(epochs):
        tot, n = 0.0, 0
        for g in batches(rows, tokens_per_batch, rng):
            x, y, att, w = collate(g, decision_weight)
            loss = weighted_loss(model, x, y, att, w)
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            opt.step()
            sched.step()
            tot += loss.item()
            n += 1
            step += 1
            if step % 50 == 0:
                log("  step %d epoch %d loss %.4f lr %.2e %.0fs" % (step, ep, tot / n, sched.get_last_lr()[0], time.time() - t0))
            if save and time.time() - last_save > save_every * 60:
                save()
                last_save = time.time()
                log("  checkpoint at step %d" % step)
            if minutes and time.time() - t0 > minutes * 60:
                log("  time budget reached at step %d (epoch %d)" % (step, ep))
                return step
        log("epoch %d mean loss %.4f (%.0fs)" % (ep, tot / max(1, n), time.time() - t0))
    return step


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["base", "lora"])
    ap.add_argument("--usecase", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--reader")
    ap.add_argument("--base-model", help="for lora: a HF checkpoint dir (default: OUT/base)")
    ap.add_argument("--init-from", help="for base: continue from this checkpoint (fresh data, same tokenizer)")
    ap.add_argument("--extra-events", action="append", default=[],
                    help="for lora: JSONL of extra source events (circle.py variants of the model's failures)")
    ap.add_argument("--resume-adapter", help="for lora: keep training this adapter (pass a new --seed for fresh data)")
    ap.add_argument("--examples", type=int, default=6000, help="fresh events per reader")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--minutes", type=float, default=None, help="stop after this much training time")
    ap.add_argument("--lr", type=float, default=None)
    ap.add_argument("--tokens-per-batch", type=int, default=8192)
    ap.add_argument("--vocab", type=int, default=1024)
    ap.add_argument("--hidden", type=int, default=256)
    ap.add_argument("--layers", type=int, default=6)
    ap.add_argument("--heads", type=int, default=8)
    ap.add_argument("--kv-heads", type=int, default=4)
    ap.add_argument("--ffn", type=int, default=768)
    ap.add_argument("--ctx", type=int, default=1024)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--seed", type=int, default=9001)
    ap.add_argument("--format", default="llmformat-v2", choices=llm_lib.llmformat.FORMATS)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--decision-weight", type=float, default=1.0,
                    help="loss weight of the A/R token (the decision) against 1 for every other target token; "
                         "long accepts otherwise dilute it (enrollment)")
    ap.add_argument("--grad-checkpoint", action="store_true",
                    help="recompute activations in backward: far less memory, about a third more time "
                         "(needed for 360M+ bases on a 16 GB machine)")
    a = ap.parse_args()
    torch.manual_seed(a.seed)
    torch.set_num_threads(a.threads)
    uc = llm_lib.UseCase(a.usecase)
    os.makedirs(a.out, exist_ok=True)
    logf = open(os.path.join(a.out, "train-%s%s.log" % (a.stage, "-" + a.reader if a.reader else "")), "a")

    def log(msg):
        print(msg, flush=True)
        logf.write(msg + "\n")
        logf.flush()

    if a.stage == "base":
        readers = [r.id for r in uc.readers]
        pairs = llm_lib.make_examples(uc, readers, a.examples, a.seed, fmt=a.format)
        if a.init_from:              # continue an earlier base run on fresh data, same tokenizer
            sp = spm.SentencePieceProcessor(model_file=os.path.join(a.out, "tokenizer.model"))
            rows = encode(sp, pairs, a.ctx)
            model = LlamaForCausalLM.from_pretrained(a.init_from)
            log("base (continued from %s): %d fresh examples" % (a.init_from, len(rows)))
            ckpt = lambda: model.save_pretrained(os.path.join(a.out, "base"), safe_serialization=True)  # noqa: E731
            run(model, rows, a.epochs, a.lr or 1e-3, a.tokens_per_batch, a.seed, log, a.minutes, save=ckpt)
            ckpt()
            log("saved %s" % os.path.join(a.out, "base"))
            return
        llm_lib.write_jsonl(os.path.join(a.out, "base-train.jsonl"), pairs[:200])   # a sample, for the record
        sp = tokenizer(a.out, [p + t for p, t in pairs[:20000]], a.vocab)
        rows = encode(sp, pairs, a.ctx)
        lens = sorted(len(r[0]) for r in rows)
        log("base: %d examples (%d dropped as too long), tokens/example median %d max %d" % (
            len(rows), len(pairs) - len(rows), lens[len(lens) // 2], lens[-1]))
        cfg = LlamaConfig(vocab_size=sp.get_piece_size(), hidden_size=a.hidden, intermediate_size=a.ffn,
                          num_hidden_layers=a.layers, num_attention_heads=a.heads, num_key_value_heads=a.kv_heads,
                          max_position_embeddings=a.ctx, rms_norm_eps=1e-5, rope_theta=10000.0,
                          bos_token_id=BOS, eos_token_id=EOS, tie_word_embeddings=False)
        model = LlamaForCausalLM(cfg)
        log("model: %.2fM parameters" % (sum(p.numel() for p in model.parameters()) / 1e6))
        ckpt = lambda: model.save_pretrained(os.path.join(a.out, "base"), safe_serialization=True)  # noqa: E731
        run(model, rows, a.epochs, a.lr or 2e-3, a.tokens_per_batch, a.seed, log, a.minutes, save=ckpt)
        ckpt()
        log("saved %s" % os.path.join(a.out, "base"))
        return

    from peft import LoraConfig, get_peft_model
    base = a.base_model or os.path.join(a.out, "base")
    if a.base_model and any(os.path.exists(os.path.join(base, f)) for f in ("tokenizer.json", "tokenizer_config.json")):
        sp = HFTok(base)              # a pretrained base brings its own tokenizer
        bos, eos = sp.bos, sp.eos
    else:
        sp = spm.SentencePieceProcessor(model_file=os.path.join(a.out, "tokenizer.model"))
        bos, eos = BOS, EOS
    proofs = os.path.join(llm_lib.HERE, "proofs", uc.id, a.reader, "corpus.jsonl")
    extra = {}
    if os.path.exists(proofs):        # the hard cases the circular build found for this reader
        with open(proofs) as f:
            extra[a.reader] = [json.loads(l) for l in f]
    for path in a.extra_events:       # variants of what the served model got wrong, labelled by the oracle
        with open(path) as f:
            extra.setdefault(a.reader, []).extend(json.loads(l) for l in f)
    log("extra events: %d" % len(extra.get(a.reader, [])))
    pairs = llm_lib.make_examples(uc, [a.reader], a.examples, a.seed + 17, extra, a.format)
    rows = encode(sp, pairs, a.ctx, bos, eos)
    log("lora %s: %d examples from %s" % (a.reader, len(rows), base))
    model = AutoModelForCausalLM.from_pretrained(base, dtype=torch.float32)      # Llama, SmolLM2, Qwen2.5
    lcfg = LoraConfig(r=a.rank, lora_alpha=2 * a.rank, lora_dropout=0.0, bias="none", task_type="CAUSAL_LM",
                      target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"])
    if a.resume_adapter:
        from peft import PeftModel
        model = PeftModel.from_pretrained(model, a.resume_adapter, is_trainable=True)
        log("resuming adapter %s" % a.resume_adapter)
    else:
        model = get_peft_model(model, lcfg)
    if a.grad_checkpoint:
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        model.enable_input_require_grads()
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    log("LoRA r=%d: %d trainable parameters" % (a.rank, trainable))
    adapter = os.path.join(a.out, "adapter-" + a.reader)
    ckpt = lambda: model.save_pretrained(adapter)  # noqa: E731
    log("decision weight %g" % a.decision_weight)
    run(model, rows, a.epochs, a.lr or 1e-3, a.tokens_per_batch, a.seed, log, a.minutes, save=ckpt,
        decision_weight=a.decision_weight)
    ckpt()
    merged = model.merge_and_unload()
    dest = os.path.join(a.out, "merged-" + a.reader)
    merged.save_pretrained(dest, safe_serialization=True)
    with open(os.path.join(dest, "ldexforge-format.txt"), "w") as f:
        f.write(a.format + "\n")
    if isinstance(sp, HFTok):         # the merged model ships with its tokenizer (for the GGUF writer)
        sp.t.save_pretrained(dest)
    log("saved %s (merged) and the adapter" % dest)


if __name__ == "__main__":
    main()
