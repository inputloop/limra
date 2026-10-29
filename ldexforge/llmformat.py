"""The text format an LLM student reads and writes.

Prompt:  "@<READER>\\n<event as compact JSON>\\n=>\\n"
Target:  "A" or "R" on the first line (accept or reject root), then one "code=value" line per
         leaf in model order, then one line per group item: "<group code>:<code>=<value>;...".

Codes are short and stable ("f12", "g1", "d3") so a small model spends its capacity on values,
not on 60-character LDEx paths.  The format is lossless: text -> record -> XML through the same
schema-ordered builder every other student uses.  Serialization makes no decisions, so the model
still has to produce every value itself, constants included.
"""
import json


class Codebook:
    def __init__(self, uc):
        prof = uc.profile
        self.roots = {"A": prof.accept_root, "R": prof.reject_root}
        self.groups = {}
        self.fields = {}
        self.items = {}
        gi = 0
        for g in prof.groups:
            gi += 1
            self.groups["g%d" % gi] = g
        n = 0
        for root in (prof.accept_root, prof.reject_root):
            for path, _ in uc.model.leaves(root):
                if root == prof.accept_root and any(path.startswith(g + "/") for g in prof.groups):
                    continue
                n += 1
                self.fields["f%d" % n] = (root, path)
        for gc, g in self.groups.items():
            k = 0
            for path, _ in uc.model.leaves(prof.accept_root):
                if path.startswith(g + "/"):
                    k += 1
                    self.items[(gc, "d%d" % k)] = path[len(g) + 1:]
        self.rev_fields = {v: k for k, v in self.fields.items()}
        self.rev_groups = {v: k for k, v in self.groups.items()}
        self.rev_items = {(gc, p): c for (gc, c), p in self.items.items()}
        self.order = list(self.fields)

    def to_text(self, record):
        tag = "A" if record["root"] == self.roots["A"] else "R"
        lines = [tag]
        for code in self.order:
            root, path = self.fields[code]
            if root == record["root"] and path in record["fields"]:
                lines.append("%s=%s" % (code, _esc(record["fields"][path])))
        for g, items in record.get("groups", {}).items():
            gc = self.rev_groups[g]
            for it in items:
                parts = ["%s=%s" % (c, _esc(it[p])) for (c2, c), p in self.items.items()
                         if c2 == gc and it.get(p) is not None]
                lines.append("%s:%s" % (gc, ";".join(parts)))
        return "\n".join(lines)

    def from_text(self, text):
        """Model text -> record.  Raises ValueError on anything malformed (the gate counts it wrong)."""
        lines = [l for l in text.strip().split("\n") if l.strip()]
        if not lines or lines[0] not in self.roots:
            raise ValueError("first line must be A or R")
        root = self.roots[lines[0]]
        rec = {"root": root, "fields": {}, "groups": {}}
        for l in lines[1:]:
            if ":" in l.split("=", 1)[0]:
                gc, rest = l.split(":", 1)
                if gc not in self.groups:
                    raise ValueError("unknown group %r" % gc)
                item = {}
                for part in _split(rest):
                    c, _, v = part.partition("=")
                    if (gc, c) not in self.items:
                        raise ValueError("unknown item code %r" % c)
                    item[self.items[(gc, c)]] = _unesc(v)
                rec["groups"].setdefault(self.groups[gc], []).append(item)
            else:
                c, _, v = l.partition("=")
                if c not in self.fields or self.fields[c][0] != root:
                    raise ValueError("unknown field code %r" % c)
                rec["fields"][self.fields[c][1]] = _unesc(v)
        return rec


def _esc(v):
    return str(v).replace("\\", "\\\\").replace(";", "\\;").replace("\n", "\\n")


def _unesc(v):
    out, i = [], 0
    while i < len(v):
        if v[i] == "\\" and i + 1 < len(v):
            out.append({"n": "\n"}.get(v[i + 1], v[i + 1]))
            i += 2
        else:
            out.append(v[i])
            i += 1
    return "".join(out)


def _split(s):
    parts, cur, i = [], [], 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            cur.append(s[i:i + 2])
            i += 2
        elif s[i] == ";":
            parts.append("".join(cur))
            cur = []
            i += 1
        else:
            cur.append(s[i])
            i += 1
    parts.append("".join(cur))
    return parts


def prompt(reader_id, ev):
    return "@%s\n%s\n=>\n" % (reader_id, json.dumps(ev, sort_keys=True, separators=(",", ":")))
