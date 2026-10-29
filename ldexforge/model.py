"""The model: read one or more XSDs once, answer questions about them.

The toolchain never hard-codes the payload structure.  Element order, which elements are
optional, which repeat, and every code list come from the XSDs, so swapping in another model
(the official LDEx XSDs, a later version) changes behaviour without engine edits.

A use case may need several schemas: the official LDEx enrollment payload (BEM) and the LDEx
Response (RSP) used to report a rejection are separate XSDs with separate roots.  Each root
remembers its own schema file, namespace and element form.

Supported XSD subset (all the official LDEx BEM, RSP, BCM and EOIS schemas need): named
complexTypes with xs:sequence, simpleTypes with restriction/enumeration/pattern, minOccurs and
maxOccurs, prefixed type references.  Anything else raises, rather than being skipped silently.
"""
import os
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

XS = "{http://www.w3.org/2001/XMLSchema}"
SUPPORTED = {"schema", "element", "complexType", "sequence", "simpleType", "restriction", "enumeration",
             "pattern", "annotation", "documentation", "minLength", "maxLength", "totalDigits",
             "fractionDigits", "minInclusive", "maxInclusive", "attribute"}


def _local(qname):
    """'bem:Transmission' -> 'Transmission' (type references may carry a prefix)."""
    return qname.split(":")[-1] if qname else qname


class Schema:
    def __init__(self, xsd_path):
        self.xsd_path = os.path.abspath(xsd_path)
        root = ET.parse(self.xsd_path).getroot()
        for el in root.iter():
            if isinstance(el.tag, str) and el.tag.startswith(XS) and el.tag[len(XS):] not in SUPPORTED:
                raise ValueError("%s: xs:%s is not supported by ldexforge.model" % (xsd_path, el.tag[len(XS):]))
        self.namespace = root.get("targetNamespace")
        # "unqualified" (as in the official LDEx XSDs): only the root element carries the namespace
        self.qualified = root.get("elementFormDefault") == "qualified"
        self.version = root.get("version")
        self.types = {t.get("name"): t for t in root.findall(XS + "complexType")}
        self.enums = {}
        self.simple = {}
        for st in root.findall(XS + "simpleType"):
            r = st.find(XS + "restriction")
            vals = [e.get("value") for e in r.findall(XS + "enumeration")]
            self.simple[st.get("name")] = _local(r.get("base"))
            if vals:
                self.enums[st.get("name")] = vals
        self.roots = {e.get("name"): _local(e.get("type")) for e in root.findall(XS + "element")}


class Model:
    def __init__(self, xsd_paths):
        if isinstance(xsd_paths, str):
            xsd_paths = [xsd_paths]
        self.schemas = [Schema(p) for p in xsd_paths]
        self.root_schema = {}
        self.paths = {}
        self.enums = {}
        for s in self.schemas:
            self.enums.update(s.enums)
            for name, typ in s.roots.items():
                if name in self.root_schema:
                    raise ValueError("root %s is declared by two schemas" % name)
                self.root_schema[name] = s
                out = []
                self._walk(s, typ, name, out)
                self.paths[name] = out
        self.roots = list(self.root_schema)
        self.namespace = self.schemas[0].namespace      # for single-schema callers

    def _walk(self, s, typ, prefix, out, depth=0):
        if depth > 30:
            raise ValueError("type recursion below %s" % prefix)
        seq = s.types[typ].find(XS + "sequence")
        if seq is None:
            return
        for el in seq.findall(XS + "element"):
            name, etype = el.get("name"), _local(el.get("type"))
            repeats = el.get("maxOccurs") not in (None, "1")
            path = prefix + "/" + name + ("[]" if repeats else "")
            info = {"optional": el.get("minOccurs") == "0", "repeats": repeats,
                    "type": etype, "enum": s.enums.get(etype)}
            if etype in s.types:
                out.append((path, dict(info, complex=True)))
                self._walk(s, etype, path, out, depth + 1)
            else:
                out.append((path, dict(info, complex=False)))

    def leaves(self, root):
        """Ordered leaf paths below a root, without the root name."""
        n = len(root) + 1
        return [(p[n:], i) for p, i in self.paths[root] if not i["complex"]]

    def info(self, path, root):
        for p, i in self.paths[root]:
            if p[len(root) + 1:] == path:
                return i
        raise KeyError(path)

    def enum_for(self, path, root):
        return self.info(path, root)["enum"]

    def schema_of(self, root):
        return self.root_schema[root]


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
