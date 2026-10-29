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


# ---------------------------------------------------------------- GGUF
def _gstr(s):
    b = s.encode("utf-8")
    return struct.pack("<Q", len(b)) + b


def gguf_bytes(name, weights_json):
    kv = [("general.architecture", "ldexstudent"), ("general.name", name), (WEIGHTS_KEY, weights_json)]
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


def install_student(models_dir, name, weights_json):
    """Install into a DreamReader store as registry.ollama.ai/library/<name>:<tag>."""
    base, _, tag = name.partition(":")
    tag = tag or "latest"
    blob = gguf_bytes(name, weights_json)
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
    lines = [
        "You map one benefits-enrollment source event (JSON) to one XML document in the namespace %s." % uc.model.namespace,
        "Answer with the XML only. No prose, no code fences.",
        "Root <BenefitsEnrollment schemaVersion=\"1.0\"> for an accepted event, or <MappingException> with",
        "<TransactionID> and <ReasonCode> when a rule rejects it. Element order is fixed by the schema:",
    ]
    for root in ("BenefitsEnrollment", "MappingException"):
        lines.append("  " + root + ": " + ", ".join(p + (" (optional)" if i["optional"] else "")
                                                    for p, i in uc.model.leaves(root)))
    lines.append("Code lists: " + "; ".join("%s=%s" % (k, "|".join(v)) for k, v in sorted(uc.model.enums.items())))
    lines.append("Sender codes: " + "; ".join("%s: %s" % (k, ", ".join("%s->%s" % kv for kv in sorted(v.items())))
                                             for k, v in sorted(uc.codemaps.items())))
    lines.append("Dates MM/DD/YYYY become YYYY-MM-DD. SenderID %s, ReceiverID %s, UseCaseID %s, TestIndicator true."
                 % (uc.sender["id"], reader.id, uc.id))
    lines.append("Rules, first match wins:")
    for tag, attrs, text in uc.rules_text:
        label = attrs.get("reason") or attrs.get("code") or tag
        lines.append("  - %s %s: %s" % (tag, label, text))
    lines.append("Reader %s:" % reader.id)
    for code, p in sorted(reader.products.items()):
        lines.append("  product %s plans %s%s" % (code, ", ".join("%s->%s" % kv for kv in sorted(p["plans"].items())),
                                                  "; guaranteed issue %d" % p["gi"] if p["gi"] else ""))
    lines.append("  childAgeLimit %d. Optional elements allowed: %s. Every other optional element is withheld."
                 % (reader.child_age_limit, ", ".join(reader.permitted_optional)))
    lines.append("Never copy health_answers or notes into the output (HIPAA minimum necessary).")
    return "\n".join(lines)


def export_sft(uc, reader, corpus, path):
    """Chat-format JSONL (system, user=event, assistant=oracle XML) for LoRA/SFT trainers."""
    from . import oracle, xmlio
    system = prompt_pack(uc, reader)
    n = 0
    with open(path, "w", encoding="utf-8") as f:
        for ev in corpus:
            xml = xmlio.build(uc.model, oracle.map_event(uc, reader, ev))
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
            got += (fallback or (lambda ev, k, t: synth.variants(ev, k, rng, t)))(ev, n - len(got), tag)
        return got[:n]
    return propose
