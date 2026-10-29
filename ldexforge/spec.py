"""Load a use case, its readers and its test cases from XML."""
import importlib
import json
import os
import xml.etree.ElementTree as ET

from .model import Model

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def ldex_home():
    """Where LIMRA's LDEx release packages are unpacked (never in git: see scripts/ldex_vendor.py)."""
    return os.environ.get("LDEX_HOME", os.path.join(REPO, "vendor", "ldex"))


def resolve(base_dir, href):
    """'ldex:<release>/<file>' -> a file under LDEX_HOME; anything else is relative to the use case."""
    if href.startswith("ldex:"):
        p = os.path.join(ldex_home(), href[5:])
        if not os.path.exists(p):
            raise FileNotFoundError("%s is not unpacked; run scripts/ldex_vendor.py on the LDEx release "
                                    "(free from limra.com/ldex_download), or set LDEX_HOME" % p)
        return p
    return os.path.join(base_dir, href)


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


class Profile:
    """What a payload looks like for this use case: the roots, the reason path, the groups."""

    def __init__(self, el):
        el = el if el is not None else ET.Element("Output")
        self.accept_root = el.get("acceptRoot", "BenefitsEnrollment")
        self.reject_root = el.get("rejectRoot", "MappingException")
        self.reason_path = el.get("reasonPath", "ReasonCode")
        self.groups = {g.get("path"): g.get("source") for g in el.findall("Group")} or \
            {"Transaction/Coverage/CoveredPerson[]": "dependents"}

    def label(self, record):
        return record["fields"].get(self.reason_path) if record["root"] == self.reject_root else "Accept"


class UseCase:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.dir = os.path.dirname(self.path)
        u = _load(self.path)
        self.id = u.get("id")
        self.title = u.findtext("Title")
        hrefs = [m.get("href") for m in u.findall("Models/Model")] or [u.get("model")]
        self.model = Model([resolve(self.dir, h) for h in hrefs])
        self.profile = Profile(u.find("Output"))
        self.plugin = importlib.import_module(u.get("plugin", "ldexforge.usecases.standin"))
        s = u.find("Sender")
        self.sender = dict(s.attrib)
        self.source_fields = {f.get("name"): dict(f.attrib) for f in u.findall("SourceFormat/Field")}
        self.required = [n for n, f in self.source_fields.items() if f.get("required") == "true"]
        self.prohibited = [n for n, f in self.source_fields.items()
                           if f.get("class", "").startswith("PHI-")]
        self.codemaps = {}
        for cm in u.findall("SourceCodeMap"):
            self.codemaps[cm.get("source")] = {m.get("from"): m.get("to") for m in cm.findall("Map")}
        load_reader = getattr(self.plugin, "load_reader", Reader)
        self.readers = [load_reader(resolve(self.dir, r.get("ref"))) for r in u.findall("Readers/Reader")]
        tc = _load(os.path.join(self.dir, u.find("TestCases").get("ref")))
        self.tests = [TestCase(e) for e in tc.findall("TestCase")]
        g = u.find("Gate")
        self.gate = {k: (float(v) if "." in v else int(v)) for k, v in g.attrib.items()}
        self.rules_text = [(r.tag, dict(r.attrib), (r.text or "").strip()) for r in u.find("Rules")]
        self.config = {c.get("name"): c.get("value") for c in u.findall("Config/Set")}
        from .batch import BatchSpec
        self.batch = BatchSpec(u.find("Batch"))

    def reader(self, rid):
        for r in self.readers:
            if r.id == rid:
                return r
        raise KeyError(rid)
