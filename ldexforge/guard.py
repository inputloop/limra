"""A serving-time guard for an LLM student: its answer goes out only if the reference student agrees.

A model that passes the gate still gets 1 to 3 fresh events in 1,000 wrong (README, "A pass on the
gate is not zero errors").  The reference student for the same reader (proofs/<UC>/<READER>/student.json,
the one the circular build trained and every falsifier tested) maps the same event, and the two
records are compared field for field.  Agreement: the LLM's payload is released.  Any difference, an
answer that does not parse, or notes that differ from what the event calls for: the event is HELD
for a person, and no payload is returned.

The guard decides nothing about content and repairs nothing.  It never substitutes the reference
student's record: a disagreement is a fact someone should see, and can become training data.
Reasons name fields, never values, so a hold log carries no PHI.

The gate does not use the guard: it judges the model alone.
"""
import json
import os

from . import xmlio
from .student import Student

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def student_path(uc, reader_id, proofs=None):
    return os.path.join(proofs or os.path.join(HERE, "proofs"), uc.id, reader_id, "student.json")


def load(uc, reader_id, path=None):
    """The reference student for a reader.  Raises if there is none: a guard that cannot check must
    not pass anything."""
    path = path or student_path(uc, reader_id)
    with open(path, encoding="utf-8") as f:
        return Student.loads(f.read())


def differences(a, b):
    """Where two records differ, as field and group paths (no values)."""
    if a["root"] != b["root"]:
        return ["root"]
    out = [k for k in sorted(set(a["fields"]) | set(b["fields"])) if a["fields"].get(k) != b["fields"].get(k)]
    ga, gb = a.get("groups", {}), b.get("groups", {})
    out += [k for k in sorted(set(ga) | set(gb)) if (ga.get(k) or []) != (gb.get(k) or [])]
    return out


def check(uc, student, ev, record, notes_ok=True):
    """record: what the LLM student wrote, parsed (None if it did not parse).  notes_ok: whether its
    "#" lines were the ones the event calls for (Codebook.notes_for).
    Returns {"status": "released" | "held", "reasons": [...]}."""
    reasons = []
    if record is None:
        reasons.append("unparseable")
    else:
        try:
            ref = student.predict(uc.model, uc.profile, ev)
        except Exception as e:                      # the reference student could not map the event
            ref = None
            reasons.append("reference student failed (%s)" % type(e).__name__)
        if ref is not None and xmlio.canon(record) != xmlio.canon(ref):
            reasons += ["differs from the reference student: " + d for d in differences(record, ref)]
    if not notes_ok:
        reasons.append("notes differ from what the event calls for")
    return {"status": "held" if reasons else "released", "reasons": reasons}


def held_text(ev, verdict):
    """What a held event returns in place of a payload: not XML, so nothing downstream can send it."""
    return "HELD for review (event %s): %s" % (ev.get("event_id", "?"), "; ".join(verdict["reasons"]))


def log(path, ev, verdict, model):
    """Append one line per held event (id, model, reasons: no values)."""
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"event_id": ev.get("event_id"), "model": model, "reasons": verdict["reasons"]}) + "\n")
