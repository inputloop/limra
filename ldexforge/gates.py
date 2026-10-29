"""Gates: every check a payload or a corpus must pass.  Each returns a list of problems (empty = pass)."""
import re

from . import xmlio
from .model import xsd_validate
from .synth import FIRST, LAST

# what counts as one token of a PHI-only field: 4+ characters, dots and dashes kept, so short
# clinical strings such as ICD-10 codes ("E66.01") and "A1C" values are caught, not split away
TOKEN = re.compile(r"[a-z0-9][a-z0-9.\-]{3,}")


def schema(uc, xml_text, root=None):
    """XSD validation against the schema that declares the payload's root."""
    if root is None:              # read the root tag only: schema validity must not depend on the profile
        import xml.etree.ElementTree as ET
        try:
            tag = ET.fromstring(xml_text.strip().encode("utf-8")).tag
        except ET.ParseError as e:
            return ["xsd: not XML: %s" % e]
        root = next((r for r in uc.model.roots if tag == "{%s}%s" % (uc.model.schema_of(r).namespace, r)), None)
        if root is None:
            return ["xsd: no schema in this model declares root %s" % tag]
    ok, msg = xsd_validate(uc.model.schema_of(root).xsd_path, xml_text)
    lines = [l for l in msg.splitlines() if "validates" not in l and "fails to validate" not in l]
    return [] if ok else ["xsd: " + (lines[0] if lines else "invalid")]


def _prohibited_tokens(uc, ev):
    """Strings from PHI-only source fields that must never appear in a payload.  Words that are
    code-list values of the model ("Employee", "Coverage") carry no PHI and are not counted."""
    allowed = {v.lower() for vals in uc.model.enums.values() for v in vals}
    for k, v in ev.items():
        if k not in uc.prohibited and isinstance(v, str):
            allowed.update(TOKEN.findall(v.lower()))
    for d in ev.get("dependents") or []:
        for v in d.values():
            if isinstance(v, str):
                allowed.update(TOKEN.findall(v.lower()))
    toks = set()

    def walk(v):
        if isinstance(v, str):
            toks.update(TOKEN.findall(v.lower()))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    for k in uc.prohibited:
        if k in ev:
            walk(ev[k])
    return sorted(toks - allowed)


def phi_leak(uc, ev, xml_text, reader=None):
    """F1: no token from a PHI-classed source field may reach the payload, except what the
    reader's own configuration asks for (for example the IDs of underwriting questions it set up)."""
    sent = set()
    for text in re.findall(r">([^<]+)<", xml_text):
        sent.update(TOKEN.findall(text.lower()))
    allowed = {t.lower() for t in uc.plugin.allowed_phi_tokens(uc, reader, ev)} if reader is not None else set()
    return ["phi-leak: %r from a PHI-only source field is in the payload" % t
            for t in _prohibited_tokens(uc, ev) if t in sent and t not in allowed]


def conformance(uc, reader, record):
    """Reader scope and minimum necessary, as the use case's plugin defines them."""
    return uc.plugin.conformance(uc, reader, record)


def expectations(uc, tc, reader_id, record, xml_text):
    """The hand-written checks of one test case."""
    ex = tc.expect_for(reader_id)
    if ex is None:
        return []
    p = []
    prof = uc.profile
    got = prof.label(record)
    f = record["fields"]
    if ex["outcome"] == "Reject":
        if record["root"] != prof.reject_root:
            return ["expect: should be rejected (%s), was accepted" % ex["reason"]]
        if ex["reason"] and got != ex["reason"]:
            p.append("expect: reason %s, got %s" % (ex["reason"], got))
    elif record["root"] != prof.accept_root:
        return ["expect: should be accepted, was rejected (%s)" % got]
    for tag, attrs, text in ex["checks"]:
        path = attrs.get("path")
        if tag == "Equals" and f.get(path) != text:
            p.append("expect: %s = %r, got %r" % (path, text, f.get(path)))
        elif tag == "Absent" and path in f:
            p.append("expect: %s absent, got %r" % (path, f[path]))
        elif tag == "GroupCount" and len(record["groups"].get(path, [])) != int(text):
            p.append("expect: %d of %s, got %d" % (int(text), path, len(record["groups"].get(path, []))))
        elif tag == "ItemEquals":
            items = record["groups"].get(path, [])
            i = int(attrs["index"])
            got = items[i].get(attrs["field"]) if i < len(items) else None
            if got != text:
                p.append("expect: %s[%d]/%s = %r, got %r" % (path, i, attrs["field"], text, got))
        elif tag == "NotContains" and text.lower() in xml_text.lower():
            p.append("expect: payload must not contain %r" % text)
    return p


def check_payload(uc, reader, ev, xml_text, oracle_record, tc=None):
    """All per-payload gates.  Returns (problems, parsed_record_or_None)."""
    try:
        rec = xmlio.parse(uc.model, xml_text, uc.profile.groups)
    except ValueError as e:
        return ["parse: %s" % e], None
    p = schema(uc, xml_text, rec["root"]) + phi_leak(uc, ev, xml_text, reader) + conformance(uc, reader, rec)
    if tc is not None:
        p += expectations(uc, tc, reader.id, rec, xml_text)
    if xmlio.canon(rec) != xmlio.canon(oracle_record):
        p.append("oracle: differs from the reference mapping (%s)" % _diff(rec, oracle_record))
    return p, rec


def _diff(a, b):
    if a["root"] != b["root"]:
        return "root %s vs %s" % (a["root"], b["root"])
    out = []
    for k in sorted(set(a["fields"]) | set(b["fields"])):
        if a["fields"].get(k) != b["fields"].get(k):
            out.append("%s: %r vs %r" % (k, a["fields"].get(k), b["fields"].get(k)))
    for k in sorted(set(a["groups"]) | set(b["groups"])):
        if a["groups"].get(k) != b["groups"].get(k):
            out.append("%s differs" % k)
    return "; ".join(out[:3])


def synthetic_hygiene(events):
    """F5: a training corpus may hold only synthetic people."""
    p = []
    for ev in events:
        tag = ev.get("event_id")
        if ev.get("synthetic") is not True:
            p.append("%s: not marked synthetic" % tag)
        people = [ev] + list(ev.get("dependents") or [])
        for person in people:
            if person.get("first") and person["first"] not in FIRST:
                p.append("%s: first name %r is not from the synthetic pool" % (tag, person["first"]))
            if person.get("last") and person["last"] not in LAST:
                p.append("%s: last name %r is not from the synthetic pool" % (tag, person["last"]))
        ssn = ev.get("ssn")
        if ssn and not re.fullmatch(r"9\d\d-\d\d-\d{4}", ssn):
            p.append("%s: SSN outside the never-issued 9xx area" % tag)
    return p


def _who(ev):
    return (ev.get("first"), ev.get("last"), ev.get("dob"), ev.get("emp_id"), ev.get("ssn"))


def leakage(train, held, label):
    """F6: no person or event id from a held-out set may appear in training."""
    seen = {_who(e) for e in train}
    ids = {e.get("event_id") for e in train}
    return ["leak: %s event %s is in training" % (label, e.get("event_id"))
            for e in held if _who(e) in seen or e.get("event_id") in ids]
