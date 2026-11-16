"""The text format an LLM student reads and writes.

Prompt:  "@<READER>\\n<event as compact JSON>\\n=>\\n"
Target:  "A" or "R" on the first line (accept or reject root), then one "code=value" line per
         leaf in model order, then one line per group item: "<group code>:<code>=<value>;...".

llmformat-v7 is v6 without the v3 and v4 notes: the steps are the only notes, and each shows the
values it compares (the hire check both dates, an amount check the plan's guaranteed-issue amount,
which the prompt now states).  A v6 student wrote some 20 note lines of date arithmetic that no rule
needed once ages were in the prompt, and its remaining misses were slips inside those lines.
llmformat-v6 is v5 with the decision written out: before its A or R line the model writes the
plugin's decision_steps, one "#n check outcome" line per rule in the order the rules apply, ending at
the first that fails.  They are in the target, so the model writes them itself and nothing supplies
them at serving time; the parser skips them like every note.
llmformat-v5 is v4 with facts about the reader in the prompt, after the event: the plugin's
prompt_context (for enrollment, each dependent's relationship and age on the effective date, the
plan's child age limit and the health questions it asks).  They come from the event and the reader's
configuration, both of which the serving side has; the model still makes every decision.
llmformat-v4 adds date notes to v3 (see date_comparisons).  llmformat-v3 is v2 with working notes first: one "#a 20000 < b 25000" line per pair of integer
amounts in the event, which the model writes itself and the parser ignores.

Keys are LDEx element names cut to their shortest unique path tail (llmformat-v2, the default), or
short opaque codes ("f12", "g1", "d3"; llmformat-v1).  v1 was meant to save a small model from
long names; a pretrained model put values under the wrong numbers, so v2 uses the names.  The format is lossless: text -> record -> XML through the same
schema-ordered builder every other student uses.  Serialization makes no decisions, so the model
still has to produce every value itself, constants included.
"""
import json


FORMATS = ("llmformat-v1", "llmformat-v2", "llmformat-v3", "llmformat-v4", "llmformat-v5", "llmformat-v6",
           "llmformat-v7")


def _suffixes(paths):
    """Each path's shortest unique tail ("ApplicationStatusCode", "EmployeeName/LastName")."""
    out = {}
    for pa in paths:
        parts = pa.split("/")
        for k in range(1, len(parts) + 1):
            suf = "/".join(parts[-k:])
            if sum(1 for q in paths if q == suf or q.endswith("/" + suf)) == 1:
                out[pa] = suf
                break
    return out


class Codebook:
    """version "llmformat-v1": opaque codes (f12, g1, d3).  "llmformat-v2": the LDEx element names
    themselves, shortened to each path's shortest unique tail, so a pretrained model can lean on
    what the names mean instead of memorizing a numbering."""

    def __init__(self, uc, version="llmformat-v2"):
        if version not in FORMATS:
            raise ValueError("unknown format %r" % version)
        self.version = version
        self.uc = uc
        named = version != "llmformat-v1"
        self.notes = version in ("llmformat-v3", "llmformat-v4", "llmformat-v5", "llmformat-v6")
        self.date_notes = version in ("llmformat-v4", "llmformat-v5", "llmformat-v6")
        self.context = version in ("llmformat-v5", "llmformat-v6", "llmformat-v7")
        self.steps = version in ("llmformat-v6", "llmformat-v7")
        self.full = version == "llmformat-v7"       # steps carry every comparison; no other notes
        prof = uc.profile
        self.roots = {"A": prof.accept_root, "R": prof.reject_root}
        self.groups = {}
        self.fields = {}
        self.items = {}
        gnames = _suffixes(list(prof.groups))
        for gi, g in enumerate(prof.groups, 1):
            self.groups[gnames[g].replace("[]", "") if named else "g%d" % gi] = g
        n = 0
        for root in (prof.accept_root, prof.reject_root):
            paths = [path for path, _ in uc.model.leaves(root)
                     if not (root == prof.accept_root and any(path.startswith(g + "/") for g in prof.groups))]
            names = _suffixes(paths)
            for path in paths:
                n += 1
                self.fields[(root, names[path] if named else "f%d" % n)] = path
        for gc, g in self.groups.items():
            sub = [path[len(g) + 1:] for path, _ in uc.model.leaves(prof.accept_root) if path.startswith(g + "/")]
            names = _suffixes(sub)
            for k, path in enumerate(sub, 1):
                self.items[(gc, names[path] if named else "d%d" % k)] = path
        self.rev_groups = {v: k for k, v in self.groups.items()}
        self.order = list(self.fields)

    def prompt(self, reader, ev):
        """The prompt for `reader` (the use case's reader object): v5 adds the plugin's
        prompt_context lines after the event, every earlier format is prompt() unchanged."""
        if not self.context:
            return prompt(reader.id, ev)
        ctx = getattr(self.uc.plugin, "prompt_context", None)
        if self.full:
            ctx = getattr(self.uc.plugin, "prompt_context_full", ctx)
        return prompt(reader.id, ev, ctx(self.uc, reader, ev) if ctx else ())

    def to_text(self, record, ev=None, reader=None):
        """v3 needs the source event: its comparison notes come first.  v6 needs the reader object
        too: the plugin's decision_steps for it come after the notes, before the decision."""
        tag = "A" if record["root"] == self.roots["A"] else "R"
        if self.notes and ev is None:
            raise ValueError("llmformat-v3 writes comparison notes from the source event: pass ev")
        lines = (comparisons(ev) + (date_comparisons(ev) if self.date_notes else [])) if self.notes else []
        if self.steps:
            if reader is None:
                raise ValueError("llmformat-v6 writes the reader's decision steps: pass reader")
            steps = getattr(self.uc.plugin, "decision_steps", None)
            if steps:
                lines += steps(self.uc, reader, ev, True) if self.full else steps(self.uc, reader, ev)
        lines.append(tag)
        for (root, code) in self.order:
            path = self.fields[(root, code)]
            if root == record["root"] and path in record["fields"]:
                lines.append("%s=%s" % (code, _esc(record["fields"][path])))
        for g, items in record.get("groups", {}).items():
            gc = self.rev_groups[g]
            for it in items:
                parts = ["%s=%s" % (c, _esc(it[p])) for (c2, c), p in self.items.items()
                         if c2 == gc and it.get(p) is not None]
                lines.append("%s:%s" % (gc, ";".join(parts)))
        return "\n".join(lines)

    def notes_for(self, ev, reader=None):
        """Every "#" line a correct answer starts with, in order (v3/v4 notes from the event alone;
        v6/v7 the plugin's decision steps for the reader).  A serving side can compare what the model
        wrote with these: a difference means the model misread the event or mis-stepped a rule, so
        the answer below it is suspect.  The comparison flags; it never corrects."""
        lines = (comparisons(ev) + (date_comparisons(ev) if self.date_notes else [])) if self.notes else []
        steps = getattr(self.uc.plugin, "decision_steps", None) if self.steps else None
        if steps:
            lines += steps(self.uc, reader, ev, True) if self.full else steps(self.uc, reader, ev)
        return lines

    @staticmethod
    def notes_in(text):
        """The "#" lines of a model's output, in order."""
        return [l for l in text.strip().split("\n") if l.startswith("#")]

    def from_text(self, text):
        """Model text -> record.  Raises ValueError on anything malformed (the gate counts it wrong)."""
        lines = [l for l in text.strip().split("\n") if l.strip() and not l.startswith("#")]   # notes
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
                if (root, c) not in self.fields:
                    raise ValueError("unknown field code %r" % c)
                rec["fields"][self.fields[(root, c)]] = _unesc(v)
        return rec


def comparisons(ev):
    """Working notes for v3: every pair of the event's integer amounts, with values and their order
    ("#approved_amount 20000 = elected_amount 20000").  They come from the input alone and decide
    nothing (from_text skips them); writing them first puts the comparison a rule turns on in
    front of the model, where a small model otherwise misread one amount for another."""
    keys = sorted(k for k, v in ev.items() if isinstance(v, int) and not isinstance(v, bool))
    out = []
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            op = "<" if ev[a] < ev[b] else ">" if ev[a] > ev[b] else "="
            out.append("#%s %d %s %s %d" % (a, ev[a], op, b, ev[b]))
    return out


def _date(v):
    """MM/DD/YYYY -> (y, m, d), else None (ISO timestamps are not compared)."""
    if isinstance(v, str) and len(v) == 10 and v[2] == "/" and v[5] == "/":
        try:
            return int(v[6:]), int(v[:2]), int(v[3:5])
        except ValueError:
            return None
    return None


def _years(a, b):
    """Whole years from date a to a later date b (an age)."""
    return b[0] - a[0] - ((b[1], b[2]) < (a[1], a[2]))


def date_comparisons(ev):
    """Working notes added in v4: the order of every pair of the event's own dates
    ("#eff 07/01/2027 > hire_date 11/19/2015"), and for each date inside a list (a dependent's birth
    date) the whole years to each later top-level date ("#dependents.2.dob 05/22/2001 +26y eff").
    Like v3's amount notes they come from the input alone and decide nothing."""
    top = sorted((k, _date(v), v) for k, v in ev.items() if _date(v))
    out = []
    for i, (a, da, va) in enumerate(top):
        for b, db, vb in top[i + 1:]:
            op = "<" if da < db else ">" if da > db else "="
            out.append("#%s %s %s %s %s" % (a, va, op, b, vb))
    for k, v in sorted(ev.items()):
        if isinstance(v, list):
            for n, item in enumerate(v, 1):
                if not isinstance(item, dict):
                    continue
                for f, fv in sorted(item.items()):
                    d = _date(fv)
                    if d:
                        out.extend("#%s.%d.%s %s +%dy %s" % (k, n, f, fv, _years(d, db), b)
                                   for b, db, _ in top if db >= d)
    return out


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


def prompt(reader_id, ev, context=()):
    return "@%s\n%s\n%s=>\n" % (reader_id, json.dumps(ev, sort_keys=True, separators=(",", ":")),
                                "".join(c + "\n" for c in context))
