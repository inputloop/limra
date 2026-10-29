"""A small, local, trainable mapping model: the 'student'.

It learns from (source event, LDEx record) pairs and nothing else.  It has no hand-written
rules for this use case.  What it starts with is the model (element order and code lists
from the XSD) and a fixed hypothesis space:

  * field functions: identity, MM/DD/YYYY -> ISO date, clip-at-threshold, code map, constant;
  * decision lists (up to two literals per rule) over generic event features, for the
    outcome (accept or which reject reason), for any field no single source key explains,
    and for whether an optional element or group is sent at all.

Everything it emits goes through the shared XML builder, so its output is always in model
order.  The weights are plain JSON, so a run can be audited and diffed.  This is the
reference student that proves the circular process converges.  For an LLM student, see
ldexforge/dream.py (prompt pack, SFT export, LoRA through DreamReader).
"""
import json

from .oracle import mdy, age_on

GROUP_SRC = "dependents"
CATEGORICAL_MAX = 30


# ---------------------------------------------------------------- features
def _val(ev, k):
    v = ev.get(k)
    return "" if v is None else v


def scalar_keys(ev):
    return [k for k, v in ev.items() if not isinstance(v, (list, dict))]


def features(ev, ctx):
    """Every boolean feature the decision lists may use, as {name: bool}."""
    f = {}
    deps = ev.get(GROUP_SRC) or []
    rels = [d.get("rel") for d in deps]
    f["has_dependents"] = bool(deps)
    for r in ctx["rel_values"]:
        f["has_rel=%s" % r] = r in rels
    eff = _safe_date(ev.get("eff"))
    hire = _safe_date(ev.get("hire_date"))
    f["eff_before_hire"] = bool(eff and hire and eff < hire)
    ages = {}
    if eff:
        for d in deps:
            b = _safe_date(d.get("dob"))
            if b:
                ages.setdefault(d.get("rel"), []).append(age_on(b, eff))
    for r in ctx["rel_values"]:
        top = max(ages.get(r, [-1]))
        for a in ctx["ages"]:
            f["age_ge:%s:%02d" % (r, a)] = top >= a
    for k in ctx["keys"]:
        f["missing:%s" % k] = _val(ev, k) in ("", None)
    for k, seen in ctx["accepted_values"].items():
        f["unseen:%s" % k] = _val(ev, k) not in seen
    for k, vals in ctx["categorical"].items():
        for v in vals:
            f["%s=%s" % (k, v)] = str(_val(ev, k)) == v
    for k, ths in ctx["numeric"].items():
        x = ev.get(k)
        for t in ths:
            f["gt:%s:%09d" % (k, t)] = isinstance(x, (int, float)) and x > t
    return f


def _rank(name):
    """Prefer generic features over value-specific ones."""
    return 1 if "=" in name and not name.startswith("has_rel=") else 0


def _safe_date(s):
    try:
        return mdy(s)
    except (ValueError, AttributeError):
        return None


def build_ctx(events, accepted):
    keys = sorted({k for ev in events for k in scalar_keys(ev)})
    cat, num = {}, {}
    for k in keys:
        vals = {ev.get(k) for ev in events if k in ev}
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals if v is not None):
            num[k] = sorted({int(v) for v in vals if v is not None})
        elif len({str(v) for v in vals}) <= CATEGORICAL_MAX:
            cat[k] = sorted({str(v) for v in vals if v not in (None, "")})
    rel_values = sorted({d.get("rel") for ev in events for d in ev.get(GROUP_SRC) or []} - {None})
    acc = {k: sorted({str(_val(ev, k)) for ev in accepted}) for k in cat}
    return {"keys": keys, "categorical": cat, "numeric": num, "rel_values": rel_values,
            "ages": list(range(14, 31)), "accepted_values": acc}


# ---------------------------------------------------------------- decision lists
def learn_decision_list(rows, labels, default=None):
    """An ordered decision list.  rows: list of {feature: bool}.  Returns {"rules": [...], "default": L}.

    The list is learned a class at a time: at each step, every remaining label tries to explain
    all of its remaining rows with rules (up to two literals each) that fire on no remaining row
    of another label.  The label with the simplest such explanation goes next, its rows leave,
    and the step repeats.  This recovers precedence (a missing name outranks an over-age child)
    as the order of blocks, which is how the use case states its rules.
    """
    n = len(rows)
    if not n:
        return {"rules": [], "default": default}
    names = sorted(rows[0])
    full = (1 << n) - 1
    lits = []
    for name in names:
        b = 0
        for i, r in enumerate(rows):
            if r.get(name):
                b |= 1 << i
        if b and b != full:
            lits.append(((name, True), b))
            lits.append(((name, False), full & ~b))
    lab_bits = {}
    for i, l in enumerate(labels):
        lab_bits[l] = lab_bits.get(l, 0) | (1 << i)
    if default is None:
        default = max(lab_bits, key=lambda l: (bin(lab_bits[l]).count("1"), str(l)))
    remaining = full
    rules = []
    while True:
        present = {l: b & remaining for l, b in lab_bits.items() if b & remaining and l != default}
        if not present:
            break
        best = None
        for l, lb in sorted(present.items(), key=lambda x: str(x[0])):
            dnf = _cover(lb, remaining & ~lb, lits)
            if dnf is None:
                continue
            key = (len(dnf), sum(len(c) for c, _ in dnf), sum(_rank(f) for c, _ in dnf for f, _ in c),
                   -bin(lb).count("1"), str(l))
            if best is None or key < best[0]:
                best = (key, l, dnf, lb)
        if best is None:
            break          # no label can be explained cleanly; leftover rows fall to the default
        _, label, dnf, lb = best
        for conj, _ in dnf:
            rules.append({"label": label, "when": [[f, p] for f, p in conj]})
        remaining &= ~lb
    return {"rules": rules, "default": default}


def _cover(target, others, lits):
    """Greedy set cover of `target` rows by conjunctions that touch no row in `others`."""
    cands = [(lit, b) for lit, b in lits if b & target]
    uncovered = target
    dnf = []
    while uncovered:
        best = None
        for i, (l1, b1) in enumerate(cands):
            if not b1 & uncovered:
                continue
            if not b1 & others:
                best = _better(best, (l1,), b1 & uncovered)
                continue
            for l2, b2 in cands[i + 1:]:
                b = b1 & b2
                if l2[0] != l1[0] and b & uncovered and not b & others:
                    best = _better(best, (l1, l2), b & uncovered)
        if best is None:
            return None
        dnf.append((best[1], best[2]))
        uncovered &= ~best[2]
    return dnf


def _better(best, conj, cov):
    """Most rows covered, then fewer literals, then generic features, then the lexically
    smallest literal (the lowest age or amount threshold: the conservative choice)."""
    key = (-bin(cov).count("1"), len(conj), sum(_rank(f) for f, _ in conj), tuple((f, not p) for f, p in conj))
    if best is None or key < best[0]:
        return (key, conj, cov)
    return best


def apply_list(dl, feats):
    for r in dl["rules"]:
        if all(bool(feats.get(f)) == p for f, p in r["when"]):
            return r["label"]
    return dl["default"]


# ---------------------------------------------------------------- field functions
def _iso(s):
    d = _safe_date(s)
    return d.isoformat() if d else None


TRANSFORMS = {"identity": lambda v: None if v in (None, "") else str(v), "date": _iso}


def learn_field(pairs, keys, feats_rows=None):
    """pairs: [(src_dict, target_value_or_None)].  Returns a field-function spec."""
    present = [(s, t) for s, t in pairs if t is not None]
    if not present:
        return {"kind": "never"}
    cands = []
    for k in keys:
        for tname, fn in TRANSFORMS.items():
            if all(fn(s.get(k)) == t for s, t in present):
                cands.append((0, k, {"kind": "map", "key": k, "transform": tname}))
        xs = [(s.get(k), t) for s, t in present]
        if all(isinstance(x, int) and not isinstance(x, bool) and t.isdigit() for x, t in xs):
            clipped = [int(t) for x, t in xs if int(t) < x]
            if clipped and len(set(clipped)) == 1:
                th = clipped[0]
                if all(min(x, th) == int(t) for x, t in xs):
                    cands.append((1, k, {"kind": "clip", "key": k, "threshold": th}))
        table = {}
        ok = True
        for s, t in present:
            v = s.get(k)
            if v is None or isinstance(v, (list, dict)):
                ok = False
                break
            v = str(v)
            if table.setdefault(v, t) != t:
                ok = False
                break
        if ok and table:
            card = len(table)
            if card >= 2 and (card < len(present) or len(present) <= 2) and card <= CATEGORICAL_MAX:
                cands.append((2 + card / 100.0, k, {"kind": "codemap", "key": k, "table": table}))
            elif card == 1:
                cands.append((4, k, {"kind": "codemap", "key": k, "table": table}))
    if len({t for _, t in present}) == 1:
        cands.append((1.5, "", {"kind": "const", "value": present[0][1]}))
    if cands:
        cands.sort(key=lambda c: (c[0], c[1]))
        return cands[0][2]
    if feats_rows is not None:
        rows = [feats_rows[i] for i, (s, t) in enumerate(pairs) if t is not None]
        return {"kind": "dlist", "dl": learn_decision_list(rows, [t for _, t in present])}
    return {"kind": "unexplained"}


def eval_field(spec, src, feats=None):
    k = spec["kind"]
    if k == "map":
        return TRANSFORMS[spec["transform"]](src.get(spec["key"]))
    if k == "clip":
        x = src.get(spec["key"])
        return str(min(x, spec["threshold"])) if isinstance(x, int) else None
    if k == "codemap":
        v = src.get(spec["key"])
        return None if v is None else spec["table"].get(str(v))
    if k == "const":
        return spec["value"]
    if k == "dlist":
        return apply_list(spec["dl"], feats or {})
    return None


# ---------------------------------------------------------------- the student
class Student:
    def __init__(self, weights=None):
        self.w = weights

    # -- training
    def fit(self, model, examples):
        events = [e for e, _ in examples]
        acc = [(e, r) for e, r in examples if r["root"] == "BenefitsEnrollment"]
        ctx = build_ctx(events, [e for e, _ in acc])
        frows_all = [features(e, ctx) for e in events]
        labels = [r["fields"]["ReasonCode"] if r["root"] == "MappingException" else "Accept"
                  for _, r in examples]
        outcome = learn_decision_list(frows_all, labels, default="Accept")
        frows = [features(e, ctx) for e, _ in acc]
        fields = {}
        group_specs = {}
        leaves = model.leaves("BenefitsEnrollment")
        group_paths = [p for p, i in model.paths["BenefitsEnrollment"] if i["repeats"]]
        group_paths = [p[len("BenefitsEnrollment/"):] for p in group_paths]
        for path, info in leaves:
            if any(path.startswith(g + "/") for g in group_paths):
                continue
            pairs = [(e, r["fields"].get(path)) for e, r in acc]
            keys = sorted({k for e, _ in acc for k in scalar_keys(e)})
            spec = learn_field(pairs, keys, frows)
            if spec["kind"] in ("map", "clip", "codemap"):
                spec["presence"] = self._presence(pairs, frows, spec)
            fields[path] = spec
        for g in group_paths:
            group_specs[g] = self._learn_group(model, g, acc, frows)
        self.w = {"version": 1, "ctx": ctx, "outcome": outcome, "fields": fields,
                  "groups": group_specs, "n_examples": len(examples)}
        return self

    @staticmethod
    def _presence(pairs, frows, spec):
        rows, labels = [], []
        for i, (s, t) in enumerate(pairs):
            if eval_field(spec, s) is not None:
                rows.append(frows[i])
                labels.append(t is not None)
        if all(labels):
            return None
        return learn_decision_list(rows, labels, default=True)

    def _learn_group(self, model, g, acc, frows):
        sub = [(p[len(g) + 1:], i) for p, i in model.leaves("BenefitsEnrollment") if p.startswith(g + "/")]
        rows, labels, items = [], [], []
        for i, (e, r) in enumerate(acc):
            src = e.get(GROUP_SRC) or []
            if not src:
                continue
            tgt = r["groups"].get(g, [])
            rows.append(frows[i])
            labels.append(bool(tgt))
            if tgt and len(tgt) == len(src):
                items.extend(zip(src, tgt))
        if not any(labels):
            return {"kind": "never"}
        item_specs = {}
        keys = sorted({k for s, _ in items for k in s})
        for p, _ in sub:
            item_specs[p] = learn_field([(s, t.get(p)) for s, t in items], keys)
        presence = None if all(labels) else learn_decision_list(rows, labels, default=True)
        return {"kind": "items", "presence": presence, "items": item_specs}

    # -- inference
    def predict(self, model, ev):
        w = self.w
        feats = features(ev, w["ctx"])
        outcome = apply_list(w["outcome"], feats)
        if outcome != "Accept":
            return {"root": "MappingException",
                    "fields": {"TransactionID": str(ev.get("event_id", "")), "ReasonCode": outcome}, "groups": {}}
        out = {}
        for path, spec in w["fields"].items():
            v = eval_field(spec, ev, feats)
            if v is None:
                continue
            pres = spec.get("presence")
            if pres is not None and not apply_list(pres, feats):
                continue
            out[path] = v
        groups = {}
        for g, spec in w["groups"].items():
            src = ev.get(GROUP_SRC) or []
            if spec["kind"] != "items" or not src:
                continue
            if spec["presence"] is not None and not apply_list(spec["presence"], feats):
                continue
            items = []
            for d in src:
                item = {}
                for p, fs in spec["items"].items():
                    v = eval_field(fs, d)
                    if v is not None:
                        item[p] = v
                items.append(item)
            groups[g] = items
        return {"root": "BenefitsEnrollment", "fields": out, "groups": groups}

    # -- persistence
    def dumps(self):
        return json.dumps(self.w, indent=1, sort_keys=True)

    @classmethod
    def loads(cls, s):
        return cls(json.loads(s))
