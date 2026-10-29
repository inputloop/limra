"""Records <-> XML, in model order.

A record is the toolchain's neutral form of one payload:
    {"root": "Transmission",
     "fields": {"TransmissionGUID": "E1", "Employer[]/Employee[]/EmployeeName/FirstName": "Avery", ...},
     "groups": {"Employer[]/Employee[]/Dependent[]": [{"DependentName/FirstName": "Sage", ...}, ...]}}

Paths are relative to the root.  A repeating element ("[]") is one of two things:
  * a *group*, named by the use case: a list of items, each a dict of paths relative to it;
  * otherwise a *singleton*: exactly one instance, addressed straight through ("Employer[]/...").
The oracle and every student emit records; one builder turns them into XML, so element order
is always the model's, never a backend's.
"""
import xml.etree.ElementTree as ET


def _prefix_for(ns):
    tail = ns.rstrip("/").split("/")[-1]
    return tail[4:].lower() if tail.lower().startswith("ldex") else tail.lower()


def _attrs(root, schema):
    return {"schemaVersion": "1.0"} if root == "BenefitsEnrollment" else {}


def build(model, record, groups=None):
    root = record["root"]
    s = model.schema_of(root)
    ns = s.namespace
    if s.qualified:
        ET.register_namespace("", ns)
        tag = lambda n: "{%s}%s" % (ns, n)  # noqa: E731
    else:
        ET.register_namespace(_prefix_for(ns), ns)
        tag = lambda n: n  # noqa: E731
    top = ET.Element("{%s}%s" % (ns, root), _attrs(root, s))
    paths = [(p[len(root) + 1:], i) for p, i in model.paths[root]]
    _fill(top, "", paths, record["fields"], record.get("groups", {}), tag)
    ET.indent(top, "  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(top, encoding="unicode") + "\n"


def _children(paths, prefix):
    depth = prefix.count("/") + (1 if prefix else 0)
    pre = prefix + "/" if prefix else ""
    return [(p, i) for p, i in paths if p.startswith(pre) and p.count("/") == depth]


def _under(keys, prefix):
    pre = prefix + "/"
    return any(k == prefix or k.startswith(pre) for k in keys)


def _fill(parent, prefix, paths, fields, groups, tag):
    for p, info in _children(paths, prefix):
        name = p.rsplit("/", 1)[-1].replace("[]", "")
        if info["repeats"] and p in groups:
            sub = [(q[len(p) + 1:], j) for q, j in paths if q.startswith(p + "/")]
            for item in groups[p]:
                el = ET.SubElement(parent, tag(name))
                if info["complex"]:
                    _fill(el, "", sub, item, {}, tag)
                else:
                    el.text = str(item)
        elif info["complex"]:
            if _under(fields, p) or any(_under([g], p) and v for g, v in groups.items()):
                el = ET.SubElement(parent, tag(name))
                _fill(el, p, paths, fields, groups, tag)
        elif p in fields and fields[p] not in (None, ""):
            ET.SubElement(parent, tag(name)).text = str(fields[p])


def parse(model, xml_text, groups=()):
    """XML -> record.  Raises ValueError on anything outside the model or the declared groups."""
    try:
        top = ET.fromstring(xml_text.strip().encode("utf-8"))
    except ET.ParseError as e:
        raise ValueError("not XML: %s" % e)
    root = None
    for r in model.roots:
        if top.tag == "{%s}%s" % (model.schema_of(r).namespace, r):
            root = r
    if root is None:
        raise ValueError("unexpected root %s" % top.tag)
    s = model.schema_of(root)
    known = {p[len(root) + 1:]: i for p, i in model.paths[root]}
    groups = set(groups)
    rec = {"root": root, "fields": {}, "groups": {}}

    def local(el):
        t = el.tag
        if t.startswith("{"):
            ns, n = t[1:].split("}")
            if not s.qualified or ns != s.namespace:
                raise ValueError("element %s should not carry a namespace" % t)
            return n
        if s.qualified:
            raise ValueError("element %s should be in namespace %s" % (t, s.namespace))
        return t

    def walk(el, full, rel_base, sink, seen):
        for ch in el:
            name = local(ch)
            cand = (full + "/" if full else "") + name
            if cand + "[]" in known:
                cand += "[]"
            if cand not in known:
                raise ValueError("element %s is not in the model" % cand)
            rel = cand[len(rel_base) + 1:] if rel_base else cand
            if cand in groups and rel_base == "":
                item = {}
                if known[cand]["complex"]:
                    walk(ch, cand, cand, item, set())
                    rec["groups"].setdefault(rel, []).append(item)
                else:
                    rec["groups"].setdefault(rel, []).append((ch.text or "").strip())
                continue
            if cand.endswith("[]"):
                if cand in seen:
                    raise ValueError("%s repeats, but the use case treats it as one" % cand)
                seen.add(cand)
            if known[cand]["complex"]:
                walk(ch, cand, rel_base, sink, seen)
            else:
                sink[rel] = (ch.text or "").strip()

    walk(top, "", "", rec["fields"], set())
    return rec


def canon(record):
    """A comparable form of a record (for exact-match scoring)."""
    def item(i):
        return tuple(sorted(i.items())) if isinstance(i, dict) else i
    return (record["root"], tuple(sorted(record["fields"].items())),
            tuple(sorted((k, tuple(item(i) for i in v)) for k, v in record.get("groups", {}).items() if v)))
