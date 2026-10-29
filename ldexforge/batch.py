"""Batch transmissions: many employers, employees and coverages in one LDEx file.

The student and the oracle map one source event to one record.  A real LDEx file carries many:
the BEM companion guide's Transmission holds Carrier[], Employer[] (each with Employee[]), and an
Audit of record counts.  This module folds per-event payloads into such files, generically:

  * merge keys come from the use case (<Batch><Key path=... by=... policy=merge|replace/>):
    employers and employees with the same ID are merged; a coverage with the same CoverageID is
    replaced by the later record ("a given Transmission will send only the latest coverage record");
  * children are re-sorted into schema order after every merge;
  * Audit counts are recomputed from the merged tree (<Audit path=... counts=.../>);
  * the header gets the batch's own GUID, time and TransmissionTypeCode;
  * a partner's maxEmployees splits a batch into several transmissions;
  * rejected events become one LDEx Response for the batch (Failure, Partial or Success).

EnrollmentBook keeps the latest record per coverage so ActivesOnly and FullFile snapshots can be
cut, with each termination reported once, as the companion guide (2.2) asks.
"""
import copy
import hashlib
import xml.etree.ElementTree as ET

from . import xmlio


class BatchSpec:
    def __init__(self, el):
        self.keys = {}        # repeating path -> (key leaf, policy)
        self.audit = {}       # audit leaf path -> counted repeating path
        self.header = {}      # role -> header leaf path
        self.response = {}
        self.attrs = {}
        if el is None:
            return
        self.attrs = dict(el.attrib)
        for k in el.findall("Key"):
            self.keys[k.get("path")] = (k.get("by"), k.get("policy", "merge"))
        for a in el.findall("Audit"):
            self.audit[a.get("path")] = a.get("counts")
        for h in el.findall("Header"):
            self.header[h.get("role")] = h.get("path")
        r = el.find("Response")
        if r is not None:
            self.response = dict(r.attrib)
            self.response["append"] = [x.get("path") for x in r.findall("Append")]


# ---------------------------------------------------------------- tree helpers
def _order(model, root):
    """path (relative, with []) -> position in its parent's xs:sequence."""
    out = {}
    for i, (p, _) in enumerate(model.paths[root]):
        out[p[len(root) + 1:]] = i
    return out


def _known(model, root):
    return {p[len(root) + 1:]: i for p, i in model.paths[root]}


def _child_path(known, parent, el):
    p = (parent + "/" if parent else "") + el.tag
    return p + "[]" if p + "[]" in known else p


def _sort(el, path, known, order):
    kids = list(el)
    if not kids:
        return
    for ch in kids:
        _sort(ch, _child_path(known, path, ch), known, order)
    kids.sort(key=lambda ch: order.get(_child_path(known, path, ch), 10 ** 6))   # stable
    for ch in list(el):
        el.remove(ch)
    el.extend(kids)


def _key(el, leaf):
    k = el.find(leaf)
    return None if k is None else (k.text or "").strip()


def _merge(dst, src, path, spec, known):
    """Fold src's children into dst, by the use case's keys and policies."""
    for ch in list(src):
        cp = _child_path(known, path, ch)
        info = known.get(cp)
        if info is None:
            raise ValueError("element %s is not in the model" % cp)
        if info["repeats"]:
            key = spec.keys.get(cp)
            if key is None:
                dst.append(copy.deepcopy(ch))
                continue
            leaf, policy = key
            kv = _key(ch, leaf)
            same = [d for d in dst.findall(ch.tag) if _key(d, leaf) == kv]
            if not same:
                dst.append(copy.deepcopy(ch))
            elif policy == "replace":
                i = list(dst).index(same[0])
                dst.remove(same[0])
                dst.insert(i, copy.deepcopy(ch))
            else:
                _merge(same[0], ch, cp, spec, known)
        elif len(ch):
            mine = dst.find(ch.tag)
            if mine is None:
                dst.append(copy.deepcopy(ch))
            else:
                _merge(mine, ch, cp, spec, known)
        else:
            mine = dst.find(ch.tag)
            if mine is None:
                dst.append(copy.deepcopy(ch))
            else:
                mine.text = ch.text           # later event wins for scalar values


def _count(el, path, known):
    """How many elements sit at a repeating path below el."""
    parts = path.split("/")
    nodes = [el]
    for p in parts:
        tag = p.replace("[]", "")
        nodes = [c for n in nodes for c in n.findall(tag)]
    return len(nodes)


def _set(el, path, value, known, order):
    """Create or overwrite a leaf below el (creating parents), then the caller re-sorts."""
    cur = el
    for part in path.split("/"):
        tag = part.replace("[]", "")
        nxt = cur.find(tag)
        if nxt is None:
            nxt = ET.SubElement(cur, tag)
        cur = nxt
    cur.text = value


def _parse(model, xml):
    top = ET.fromstring(xml.strip().encode("utf-8"))
    root = top.tag.split("}")[-1]
    return top, root


def _serialize(top):
    ET.indent(top, "  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(top, encoding="unicode") + "\n"


# ---------------------------------------------------------------- assembly
def batch_id(event_ids, prefix="B"):
    h = hashlib.sha256("\n".join(sorted(event_ids)).encode("utf-8")).hexdigest()[:16]
    return "%s-%s" % (prefix, h)


def assemble(uc, records, transmission_type="ChangesOnly", guid=None, created=None, max_employees=None):
    """Accepted per-event records -> one or more Transmission XML strings (schema-ordered)."""
    spec, model, prof = uc.batch, uc.model, uc.profile
    root = prof.accept_root
    if model.schema_of(root).qualified:
        raise ValueError("batching supports unqualified schemas (as LDEx's are) only")
    known, order = _known(model, root), _order(model, root)
    if not records:
        return []
    ids = [r["fields"][spec.header["guid"]] for r in records]
    guid = guid or batch_id(ids)
    created = created or max(r["fields"][spec.header["created"]] for r in records)
    top = None
    for r in records:
        el, _ = _parse(model, xmlio.build(model, r, prof.groups))
        if top is None:
            top = el
        else:
            _merge(top, el, "", spec, known)
    files = [top]
    emp_path = spec.attrs.get("employees")
    if max_employees and emp_path:
        files = _split(top, emp_path, max_employees)
    out = []
    for n, t in enumerate(files, 1):
        g = guid if len(files) == 1 else "%s-%d" % (guid, n)
        _set(t, spec.header["guid"], g, known, order)
        _set(t, spec.header["created"], created, known, order)
        if "type" in spec.header:
            _set(t, spec.header["type"], transmission_type, known, order)
        if "audit_id" in spec.header:
            _set(t, spec.header["audit_id"], "AUD-" + g, known, order)
        for leaf, counted in spec.audit.items():
            _set(t, leaf, str(_count(t, counted, known)), known, order)
        _sort(t, "", known, order)
        out.append(_serialize(t))
    return out


def _split(top, emp_path, n):
    """Spread employees over transmissions of at most n employees, keeping employer context."""
    parent_path, emp_tag = emp_path.rsplit("/", 1)
    emp_tag = emp_tag.replace("[]", "")
    ptag = parent_path.replace("[]", "")
    slots = []           # (employer element, employee element)
    for er in top.findall(ptag):
        for e in er.findall(emp_tag):
            slots.append((er, e))
    chunks = [slots[i:i + n] for i in range(0, len(slots), n)] or [[]]
    files = []
    for chunk in chunks:
        t = copy.deepcopy(top)
        for er in t.findall(ptag):
            t.remove(er)
        made = {}
        for er, e in chunk:
            k = id(er)
            if k not in made:
                shell = copy.deepcopy(er)
                for x in shell.findall(emp_tag):
                    shell.remove(x)
                made[k] = shell
                t.append(shell)
            made[k].append(copy.deepcopy(e))
        files.append(t)
    return files


def response(uc, rejected, source_guid, accepted_count, created):
    """Rejected per-event records -> one LDEx Response for the batch."""
    spec, model, prof = uc.batch, uc.model, uc.profile
    root = prof.reject_root
    known, order = _known(model, root), _order(model, root)
    total = accepted_count + len(rejected)
    status = "Success" if not rejected else ("Failure" if accepted_count == 0 else "Partial")
    top = None
    for r in rejected:
        el, _ = _parse(model, xmlio.build(model, r, prof.groups))
        if top is None:
            top = el
        else:
            for path in spec.response.get("append", []):
                for ch in el.findall(path.replace("[]", "")):
                    top.append(copy.deepcopy(ch))
    if top is None:
        s = model.schema_of(root)
        ET.register_namespace(xmlio._prefix_for(s.namespace), s.namespace)
        top = ET.Element("{%s}%s" % (s.namespace, root))
    for role, value in (("guid", "RSP-" + source_guid), ("source", source_guid), ("status", status),
                        ("created", created)):          # RSP 1.3 has no SourceTransmissionGUID: no "source" role
        path = spec.response.get(role)
        if path:
            _set(top, path, value, known, order)
    _sort(top, "", known, order)
    return _serialize(top), status, total


# ---------------------------------------------------------------- checks on a whole file
def check_file(uc, reader, xml_text):
    """Problems with one batch file: schema, Audit counts, unique IDs, references (CE.1 #2, #9)."""
    from . import gates
    p = gates.schema(uc, xml_text, uc.profile.accept_root)
    top, _ = _parse(uc.model, xml_text)
    known = _known(uc.model, uc.profile.accept_root)
    for leaf, counted in uc.batch.audit.items():
        el = top.find(leaf)
        if el is None or el.text != str(_count(top, counted, known)):
            p.append("batch: %s is %s, actual %d" % (leaf, None if el is None else el.text, _count(top, counted, known)))
    p += uc.plugin.batch_integrity(uc, reader, top) if hasattr(uc.plugin, "batch_integrity") else []
    return p


def extract(uc, xml_text, coverage_id):
    """Pull one coverage's per-event payload back out of a batch file (for round-trip proofs)."""
    return uc.plugin.extract(uc, xml_text, coverage_id)


# ---------------------------------------------------------------- enrollment state
class EnrollmentBook:
    """Latest accepted record per coverage, so snapshots can be cut (companion guide 2.2)."""

    def __init__(self, uc):
        self.uc = uc
        self.latest = {}          # coverage id -> record
        self.term_reported = set()

    def apply(self, records):
        cov = self.uc.batch.attrs["coverageId"]
        for r in records:
            self.latest[r["fields"][cov]] = r

    def _terminated(self, r):
        return self.uc.batch.attrs["termination"] in r["fields"]

    def snapshot(self, kind):
        """ActivesOnly: in-force coverages, no terminations.  FullFile: in-force coverages plus
        terminations not yet reported in a full file, each reported once."""
        recs = []
        for cid, r in sorted(self.latest.items()):
            if not self._terminated(r):
                recs.append(r)
            elif kind == "FullFile" and cid not in self.term_reported:
                recs.append(r)
                self.term_reported.add(cid)
        return recs
