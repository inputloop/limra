"""Gates: every check a payload or a corpus must pass.  Each returns a list of problems (empty = pass)."""
import re

from . import xmlio
from .model import xsd_validate
from .synth import FIRST, LAST


def schema(uc, xml_text):
    ok, msg = xsd_validate(uc.model.xsd_path, xml_text)
    return [] if ok else ["xsd: " + msg.splitlines()[0] if msg else "xsd: invalid"]


def _prohibited_tokens(uc, ev):
    """Strings from PHI-only source fields that must never appear in a payload."""
    allowed = set()
    for k, v in ev.items():
        if k not in uc.prohibited and isinstance(v, str):
            allowed.update(re.findall(r"[A-Za-z0-9\-]{4,}", v.lower()))
    for d in ev.get("dependents") or []:
        for v in d.values():
            if isinstance(v, str):
                allowed.update(re.findall(r"[A-Za-z0-9\-]{4,}", v.lower()))
    toks = set()

    def walk(v):
        if isinstance(v, str):
            toks.update(t for t in re.findall(r"[A-Za-z0-9\-]{5,}", v.lower()))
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


def phi_leak(uc, ev, xml_text):
    """F1: no token from health answers or free-text notes may reach the payload."""
    sent = set()
    for text in re.findall(r">([^<]+)<", xml_text):
        sent.update(re.findall(r"[A-Za-z0-9\-]{5,}", text.lower()))
    return ["phi-leak: %r from a PHI-only source field is in the payload" % t
            for t in _prohibited_tokens(uc, ev) if t in sent]


def conformance(uc, reader, record):
    """Reader spec + minimum necessary: optional elements only where permitted, values in scope."""
    p = []
    if record["root"] == "MappingException":
        return p
    f = record["fields"]
    model = uc.model
    permitted = set(reader.permitted_optional)
    for path, info in model.leaves("BenefitsEnrollment"):
        if info["optional"] and path in f and path not in permitted:
            p.append("minimum-necessary: %s is not permitted for %s" % (path, reader.id))
    for g, items in record.get("groups", {}).items():
        if items and g not in permitted:
            p.append("minimum-necessary: %s is not permitted for %s" % (g, reader.id))
    if f.get("Header/ReceiverID") != reader.id:
        p.append("conformance: ReceiverID %r is not %s" % (f.get("Header/ReceiverID"), reader.id))
    if f.get("Transaction/Coverage/ProductTypeCode") not in reader.products:
        p.append("conformance: product %r not insured by %s" % (f.get("Transaction/Coverage/ProductTypeCode"), reader.id))
    if f.get("Transaction/Coverage/PlanID") not in reader.plan_ids():
        p.append("conformance: PlanID %r not in %s crosswalk" % (f.get("Transaction/Coverage/PlanID"), reader.id))
    return p


def expectations(tc, reader_id, record, xml_text):
    """The hand-written checks of one test case."""
    ex = tc.expect_for(reader_id)
    if ex is None:
        return []
    p = []
    if ex["outcome"] == "Reject":
        if record["root"] != "MappingException":
            return ["expect: should be rejected (%s), was accepted" % ex["reason"]]
        if ex["reason"] and record["fields"].get("ReasonCode") != ex["reason"]:
            p.append("expect: reason %s, got %s" % (ex["reason"], record["fields"].get("ReasonCode")))
        return p
    if record["root"] != "BenefitsEnrollment":
        return ["expect: should be accepted, was rejected (%s)" % record["fields"].get("ReasonCode")]
    f = record["fields"]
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
        rec = xmlio.parse(uc.model, xml_text)
    except ValueError as e:
        return ["parse: %s" % e], None
    p = schema(uc, xml_text) + phi_leak(uc, ev, xml_text) + conformance(uc, reader, rec)
    if tc is not None:
        p += expectations(tc, reader.id, rec, xml_text)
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
    return (ev.get("first"), ev.get("last"), ev.get("dob"), ev.get("emp_id"))


def leakage(train, held, label):
    """F6: no person or event id from a held-out set may appear in training."""
    seen = {_who(e) for e in train}
    ids = {e.get("event_id") for e in train}
    return ["leak: %s event %s is in training" % (label, e.get("event_id"))
            for e in held if _who(e) in seen or e.get("event_id") in ids]
