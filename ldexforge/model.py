"""The LIMRA-shaped model: read the XSD once, answer questions about it.

The toolchain never hard-codes the payload structure. Element order, which elements are
optional, which repeat, and every code list come from the XSD, so swapping in another
model (the official LDEx XSD, a later version) changes behaviour without code edits.
"""
import os
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

XS = "{http://www.w3.org/2001/XMLSchema}"


class Model:
    def __init__(self, xsd_path):
        self.xsd_path = os.path.abspath(xsd_path)
        root = ET.parse(self.xsd_path).getroot()
        self.namespace = root.get("targetNamespace")
        self.types = {t.get("name"): t for t in root.findall(XS + "complexType")}
        self.enums = {}
        self.simple = {}
        for st in root.findall(XS + "simpleType"):
            r = st.find(XS + "restriction")
            vals = [e.get("value") for e in r.findall(XS + "enumeration")]
            self.simple[st.get("name")] = r.get("base")
            if vals:
                self.enums[st.get("name")] = vals
        self.roots = {e.get("name"): e.get("type") for e in root.findall(XS + "element")}
        # paths: ordered list of (path, info) for every element under each root.
        self.paths = {}
        for name, typ in self.roots.items():
            out = []
            self._walk(typ, name, out, False)
            self.paths[name] = out

    def _walk(self, typ, prefix, out, in_group):
        ct = self.types[typ]
        seq = ct.find(XS + "sequence")
        for el in seq.findall(XS + "element"):
            name, etype = el.get("name"), el.get("type")
            repeats = el.get("maxOccurs") not in (None, "1")
            path = prefix + "/" + name + ("[]" if repeats else "")
            info = {"optional": el.get("minOccurs") == "0", "repeats": repeats,
                    "type": etype, "enum": self.enums.get(etype)}
            if etype in self.types:
                out.append((path, dict(info, complex=True)))
                self._walk(etype, path, out, in_group or repeats)
            else:
                out.append((path, dict(info, complex=False)))

    def leaves(self, root="BenefitsEnrollment"):
        """Ordered leaf paths below a root, without the root name."""
        n = len(root) + 1
        return [(p[n:], i) for p, i in self.paths[root] if not i["complex"]]

    def info(self, path, root="BenefitsEnrollment"):
        for p, i in self.paths[root]:
            if p[len(root) + 1:] == path:
                return i
        raise KeyError(path)

    def enum_for(self, path, root="BenefitsEnrollment"):
        return self.info(path, root)["enum"]

    def required_leaves(self, root="BenefitsEnrollment"):
        """Leaves that must appear whenever their parent appears."""
        out = []
        for p, i in self.leaves(root):
            if i["optional"]:
                continue
            # a required leaf under an optional or repeating parent is required only there
            out.append(p)
        return out


def xsd_validate(xsd_path, xml_text):
    """Validate against the XSD. Returns (ok, message). Fails closed when no validator exists."""
    if shutil.which("xmllint"):
        with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-8") as f:
            f.write(xml_text)
            name = f.name
        try:
            p = subprocess.run(["xmllint", "--noout", "--nonet", "--schema", xsd_path, name],
                               capture_output=True, text=True)
        finally:
            os.unlink(name)
        msg = (p.stderr or "").replace(name, "<payload>").strip()
        return p.returncode == 0, msg
    try:
        from lxml import etree  # optional
    except ImportError:
        return False, "no XSD validator: install xmllint (libxml2-utils) or lxml"
    schema = etree.XMLSchema(etree.parse(xsd_path))
    try:
        doc = etree.fromstring(xml_text.encode("utf-8"))
    except etree.XMLSyntaxError as e:
        return False, str(e)
    if schema.validate(doc):
        return True, "valid"
    return False, "; ".join(str(e) for e in schema.error_log)
