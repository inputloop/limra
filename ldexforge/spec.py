"""Load a use case, its readers and its test cases from XML."""
import json
import os
import xml.etree.ElementTree as ET

from .model import Model


def _strip(root):
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def _load(path):
    return _strip(ET.parse(path).getroot())


class Reader:
    def __init__(self, path):
        r = _load(path)
        self.path = path
        self.id = r.get("id")
        self.name = r.get("name")
        h = r.find("Hipaa")
        self.hipaa = dict(h.attrib) if h is not None else {}
        t = r.find("Transport")
        self.transport = dict(t.attrib) if t is not None else {}
        ret = r.find("Retention")
        self.retention = dict(ret.attrib) if ret is not None else {}
        self.products = {}      # ProductTypeCode -> {"gi": int|None, "plans": {source: planId}}
        for p in r.findall("Products/Product"):
            gi = p.get("guaranteedIssue")
            self.products[p.get("code")] = {
                "gi": int(gi) if gi else None,
                "plans": {pl.get("sourceCode"): pl.get("planId") for pl in p.findall("Plan")}}
        d = r.find("Dependents")
        self.child_age_limit = int(d.get("childAgeLimit"))
        self.permitted_optional = [e.text.strip() for e in r.findall("PermittedOptional/Path")]

    def plan_ids(self):
        return {pid for p in self.products.values() for pid in p["plans"].values()}


class TestCase:
    def __init__(self, el):
        self.id = el.get("id")
        self.category = el.get("category")
        self.falsifier = el.get("falsifier")
        self.description = (el.findtext("Description") or "").strip()
        self.event = json.loads(el.findtext("Event"))
        self.expects = {}
        for ex in el.findall("Expect"):
            checks = []
            for c in ex:
                checks.append((c.tag, dict(c.attrib), (c.text or "").strip()))
            self.expects[ex.get("reader", "*")] = {
                "outcome": ex.get("outcome"), "reason": ex.get("reason"), "checks": checks}

    def expect_for(self, reader_id):
        """Merged expectation for one reader: the reader's own Expect overrides outcome, checks add up."""
        base = self.expects.get("*")
        own = self.expects.get(reader_id)
        if base is None and own is None:
            return None
        if own is None:
            return base
        if base is None or own["outcome"] != base["outcome"]:
            return own
        return {"outcome": own["outcome"], "reason": own["reason"] or base["reason"],
                "checks": base["checks"] + own["checks"]}


class UseCase:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.dir = os.path.dirname(self.path)
        u = _load(self.path)
        self.id = u.get("id")
        self.title = u.findtext("Title")
        self.model = Model(os.path.join(self.dir, u.get("model")))
        s = u.find("Sender")
        self.sender = dict(s.attrib)
        self.source_fields = {f.get("name"): dict(f.attrib) for f in u.findall("SourceFormat/Field")}
        self.required = [n for n, f in self.source_fields.items() if f.get("required") == "true"]
        self.prohibited = [n for n, f in self.source_fields.items()
                           if f.get("class", "").startswith("PHI-")]
        self.codemaps = {}
        for cm in u.findall("SourceCodeMap"):
            self.codemaps[cm.get("source")] = {m.get("from"): m.get("to") for m in cm.findall("Map")}
        self.readers = [Reader(os.path.join(self.dir, r.get("ref"))) for r in u.findall("Readers/Reader")]
        tc = _load(os.path.join(self.dir, u.find("TestCases").get("ref")))
        self.tests = [TestCase(e) for e in tc.findall("TestCase")]
        g = u.find("Gate")
        self.gate = {k: (float(v) if "." in v else int(v)) for k, v in g.attrib.items()}
        self.rules_text = [(r.tag, dict(r.attrib), (r.text or "").strip()) for r in u.find("Rules")]

    def reader(self, rid):
        for r in self.readers:
            if r.id == rid:
                return r
        raise KeyError(rid)
