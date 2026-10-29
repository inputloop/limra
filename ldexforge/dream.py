"""DreamReader bridge: package a trained student as a GGUF model, serve it, talk to it, and
prepare the same corpus for fine-tuning a real LLM that DreamReader can serve.

DreamReader (inputloop/dreamreader) runs local models behind an OpenAI-compatible API on
127.0.0.1:11435.  It stores models as Ollama-style manifests and blobs and starts one engine
process per model (llama.cpp's llama-server, or whatever DREAMREADER_ENGINE names).  So:

  * a student becomes a valid GGUF v3 file (no tensors; its weights in a metadata string)
    installed in DreamReader's store, and `ldexforge.engine` stands in for llama-server;
  * an LLM student is trained elsewhere from `export_sft` output, converted to GGUF, and
    served by DreamReader with the real llama-server; `eval-dream` gates it the same way.
"""
import hashlib
import json
import os
import re
import struct
import urllib.request

GGUF_MAGIC = b"GGUF"
WEIGHTS_KEY = "ldexforge.student_weights"
USECASE_KEY = "ldexforge.usecase"


# ---------------------------------------------------------------- GGUF
def _gstr(s):
    b = s.encode("utf-8")
    return struct.pack("<Q", len(b)) + b


def gguf_bytes(name, weights_json, usecase=""):
    kv = [("general.architecture", "ldexstudent"), ("general.name", name), (WEIGHTS_KEY, weights_json),
          (USECASE_KEY, usecase)]
    out = GGUF_MAGIC + struct.pack("<IQQ", 3, 0, len(kv))
    for k, v in kv:
        out += _gstr(k) + struct.pack("<I", 8) + _gstr(v)   # 8 = GGUF string
    return out


def gguf_strings(path):
    """Read the string metadata of a GGUF file (enough for our own files)."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != GGUF_MAGIC:
        raise ValueError("not a GGUF file")
    ver, _tensors, n = struct.unpack_from("<IQQ", data, 4)
    pos = 4 + 20
    out = {}
    for _ in range(n):
        (ln,) = struct.unpack_from("<Q", data, pos)
        key = data[pos + 8:pos + 8 + ln].decode("utf-8")
        pos += 8 + ln
        (typ,) = struct.unpack_from("<I", data, pos)
        pos += 4
        if typ != 8:
            raise ValueError("unexpected GGUF value type %d for %s" % (typ, key))
        (ln,) = struct.unpack_from("<Q", data, pos)
        out[key] = data[pos + 8:pos + 8 + ln].decode("utf-8")
        pos += 8 + ln
    return out


def install_student(models_dir, name, weights_json, usecase=""):
    """Install into a DreamReader store as registry.ollama.ai/library/<name>:<tag>.

    `usecase` (a usecase.xml path) is stored in the GGUF so the engine knows which model and
    profile to build payloads with."""
    base, _, tag = name.partition(":")
    tag = tag or "latest"
    blob = gguf_bytes(name, weights_json, usecase)
    digest = hashlib.sha256(blob).hexdigest()
    bdir = os.path.join(models_dir, "blobs")
    mdir = os.path.join(models_dir, "manifests", "registry.ollama.ai", "library", base)
    os.makedirs(bdir, exist_ok=True)
    os.makedirs(mdir, exist_ok=True)
    bpath = os.path.join(bdir, "sha256-" + digest)
    with open(bpath, "wb") as f:
        f.write(blob)
    manifest = {"schemaVersion": 2, "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
                "layers": [{"mediaType": "application/vnd.ollama.image.model",
                            "digest": "sha256:" + digest, "size": len(blob)}]}
    with open(os.path.join(mdir, tag), "w", encoding="utf-8") as f:
        json.dump(manifest, f)
    return bpath


def install_gguf(models_dir, name, gguf_path):
    """Install an existing GGUF file (a real language model) into a DreamReader store."""
    import shutil
    base, _, tag = name.partition(":")
    tag = tag or "latest"
    h = hashlib.sha256()
    with open(gguf_path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    digest = h.hexdigest()
    bdir = os.path.join(models_dir, "blobs")
    mdir = os.path.join(models_dir, "manifests", "registry.ollama.ai", "library", base)
    os.makedirs(bdir, exist_ok=True)
    os.makedirs(mdir, exist_ok=True)
    bpath = os.path.join(bdir, "sha256-" + digest)
    shutil.copyfile(gguf_path, bpath)
    manifest = {"schemaVersion": 2, "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
                "layers": [{"mediaType": "application/vnd.ollama.image.model",
                            "digest": "sha256:" + digest, "size": os.path.getsize(bpath)}]}
    with open(os.path.join(mdir, tag), "w", encoding="utf-8") as f:
        json.dump(manifest, f)
    return bpath, digest


# ---------------------------------------------------------------- client
class DreamClient:
    def __init__(self, base_url="http://127.0.0.1:11435", api_key=None, timeout=600):
        self.base = base_url.rstrip("/")
        self.key = api_key
        self.timeout = timeout

    def _post(self, path, body):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        if self.key:
            req.add_header("Authorization", "Bearer " + self.key)
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def health(self):
        with urllib.request.urlopen(self.base + "/health", timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))

    def chat(self, model, system, user, temperature=0):
        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": user}]
        r = self._post("/v1/chat/completions", {"model": model, "messages": msgs, "temperature": temperature})
        return r["choices"][0]["message"]["content"]


def _strip_fences(text):
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    m = re.search(r"```(?:xml|json)?\s*(.*?)```", text, flags=re.S)
    return (m.group(1) if m else text).strip()


def dream_backend(client, model, system):
    """A backend for forge.evaluate: event -> XML text, via DreamReader."""
    def run(ev):
        return _strip_fences(client.chat(model, system, json.dumps(ev, sort_keys=True)))
    return run


# ---------------------------------------------------------------- LLM side: prompt pack, SFT, proposer
def prompt_pack(uc, reader):
    """The system prompt that carries the model and the reader spec to an LLM student."""
    prof = uc.profile
    acc, rej = uc.model.schema_of(prof.accept_root), uc.model.schema_of(prof.reject_root)
    lines = [
        "You map one benefits-enrollment source event (JSON) to one XML document.",
        "Answer with the XML only. No prose, no code fences.",
        "An accepted event becomes <%s> in namespace %s; a rejected one becomes <%s> in namespace %s,"
        % (prof.accept_root, acc.namespace, prof.reject_root, rej.namespace),
        "with the reason code at %s. %s" % (prof.reason_path, "Only the root element is namespace-qualified."
                                            if not acc.qualified else ""),
        "Element order is fixed by the schema. Paths ([] = repeating; these lists repeat, everything else"
        " appears once: %s):" % ", ".join(prof.groups),
    ]
    for root in (prof.accept_root, prof.reject_root):
        used = [(p, i) for p, i in uc.model.leaves(root) if not i["optional"] or uc.config.get("prompt.all") or
                any(p.startswith(x) for x in (uc.config.get("prompt.paths") or "").split())]
        lines.append("  " + root + ": " + ", ".join(p + ("?" if i["optional"] else "") for p, i in used))
    lines.append("Code lists: " + "; ".join("%s=%s" % (k, "|".join(v)) for k, v in sorted(uc.model.enums.items())
                                            if len(v) <= 20))
    lines.append("Sender codes: " + "; ".join("%s: %s" % (k, ", ".join("%s->%s" % kv for kv in sorted(v.items())))
                                             for k, v in sorted(uc.codemaps.items())))
    lines.append("Dates MM/DD/YYYY become YYYY-MM-DD.")
    lines.append("Rules, first match wins:")
    for tag, attrs, text in uc.rules_text:
        label = attrs.get("reason") or attrs.get("code") or tag
        lines.append("  - %s %s: %s" % (tag, label, text))
    lines += uc.plugin.reader_summary(uc, reader)
    lines.append("Never copy free-text notes, answer details, or answers to questions the reader did not configure "
                 "into the output (HIPAA minimum necessary).")
    return "\n".join(lines)


def export_sft(uc, reader, corpus, path):
    """Chat-format JSONL (system, user=event, assistant=oracle XML) for LoRA/SFT trainers."""
    from . import xmlio
    system = prompt_pack(uc, reader)
    n = 0
    with open(path, "w", encoding="utf-8") as f:
        for ev in corpus:
            xml = xmlio.build(uc.model, uc.plugin.map_event(uc, reader, ev), uc.profile.groups)
            f.write(json.dumps({"messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(ev, sort_keys=True)},
                {"role": "assistant", "content": xml}]}) + "\n")
            n += 1
    return n


def llm_proposer(uc, client, model, fallback=None):
    """Ask a DreamReader-served LLM for new events like a failing one.

    Its answers are data, never trusted: they must parse, carry only known source fields, and
    pass synthetic hygiene (gates do that next); the oracle labels them.  If the model returns
    nothing usable, the deterministic variant generator fills in.
    """
    import random
    from . import synth
    rng = random.Random(7)
    fallback = fallback or (lambda ev, k, t: uc.plugin.variants(ev, k, rng, t))
    allowed = set(uc.source_fields)
    system = ("You generate synthetic test data. Reply with a JSON array only. Use only first names from %s, "
              "last names from %s, SSNs starting with 9. Keep every field the example has, keep the property "
              "that makes it interesting, change people, ids and dates."
              % (", ".join(synth.FIRST), ", ".join(synth.LAST)))

    def propose(ev, n, tag):
        got = []
        try:
            text = _strip_fences(client.chat(model, system, "Give %d events like this one:\n%s"
                                             % (n, json.dumps(ev, sort_keys=True)), temperature=0.7))
            for i, e in enumerate(json.loads(text)):
                if isinstance(e, dict) and set(e) <= allowed and all(k in e for k in uc.required):
                    e = dict(e, event_id="%sL%04d" % (tag, rng.randint(0, 9999)), synthetic=True)
                    got.append(e)
        except Exception:
            got = []
        if len(got) < n:
            got += fallback(ev, n - len(got), tag)
        return got[:n]
    return propose
