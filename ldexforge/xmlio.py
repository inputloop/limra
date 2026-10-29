"""Records <-> XML, in model order.

A record is the toolchain's neutral form of one payload:
    {"root": "BenefitsEnrollment",
     "fields": {"Header/TransmissionID": "E1", ...},
     "groups": {"Transaction/Coverage/CoveredPerson[]": [{"RelationshipCode": "Spouse", ...}]}}
Group items hold paths relative to the group.  The oracle and every student emit records;
one builder turns them into XML, so element order is always the model's, never a backend's.
"""
import xml.etree.ElementTree as ET

ATTRS = {"BenefitsEnrollment": {"schemaVersion": "1.0"}}


def build(model, record):
    root = record["root"]
    ns = model.namespace
    ET.register_namespace("", ns)
    top = ET.Element("{%s}%s" % (ns, root), ATTRS.get(root, {}))
    paths = [(p[len(root) + 1:], i) for p, i in model.paths[root]]
    _fill(top, "", paths, record["fields"], record.get("groups", {}), ns)
    ET.indent(top, "  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(top, encoding="unicode") + "\n"


def _children(paths, prefix):
    """Direct children of prefix, in order."""
    depth = prefix.count("/") + (1 if prefix else 0)
    out = []
    for p, i in paths:
        if (p.startswith(prefix + "/") if prefix else True) and p.count("/") == depth:
            out.append((p, i))
    return out


def _has_any(fields, groups, prefix):
    pre = prefix + "/"
    return any(k == prefix or k.startswith(pre) for k in fields) or \
        any((k == prefix or k.startswith(pre)) and v for k, v in groups.items())


def _fill(parent, prefix, paths, fields, groups, ns):
    for p, info in _children(paths, prefix):
        name = p.rsplit("/", 1)[-1].replace("[]", "")
        if info["repeats"]:
            items = groups.get(p, [])
            sub = [(q[len(p) + 1:], j) for q, j in paths if q.startswith(p + "/")]
            for item in items:
                el = ET.SubElement(parent, "{%s}%s" % (ns, name))
                if info["complex"]:
                    _fill(el, "", sub, item, {}, ns)
                else:
                    el.text = str(item)
        elif info["complex"]:
            if _has_any(fields, groups, p):
                el = ET.SubElement(parent, "{%s}%s" % (ns, name))
                _fill(el, p, paths, fields, groups, ns)
        elif p in fields and fields[p] not in (None, ""):
            ET.SubElement(parent, "{%s}%s" % (ns, name)).text = str(fields[p])


def parse(model, xml_text):
    """XML -> record.  Raises ValueError on anything that is not one of the model's roots."""
    try:
        top = ET.fromstring(xml_text.strip().encode("utf-8"))
    except ET.ParseError as e:
        raise ValueError("not XML: %s" % e)
    ns = "{%s}" % model.namespace
    if not top.tag.startswith(ns) or top.tag[len(ns):] not in model.roots:
        raise ValueError("unexpected root %s" % top.tag)
    root = top.tag[len(ns):]
    group_paths = {p[len(root) + 1:] for p, i in model.paths[root] if i["repeats"]}
    rec = {"root": root, "fields": {}, "groups": {}}

    def walk(el, prefix, sink, gsink):
        for ch in el:
            name = ch.tag[len(ns):] if ch.tag.startswith(ns) else ch.tag
            path = (prefix + "/" if prefix else "") + name
            if path + "[]" in group_paths and gsink is not None:
                item = {}
                walk(ch, "", item, None)
                gsink.setdefault(path + "[]", []).append(item)
            elif len(ch):
                walk(ch, path, sink, gsink)
            else:
                sink[path] = (ch.text or "").strip()

    walk(top, "", rec["fields"], rec["groups"])
    return rec


def canon(record):
    """A comparable form of a record (for exact-match scoring)."""
    return (record["root"], tuple(sorted(record["fields"].items())),
            tuple(sorted((k, tuple(tuple(sorted(i.items())) for i in v))
                         for k, v in record.get("groups", {}).items() if v)))
