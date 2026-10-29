"""A small, local, trainable mapping model: the 'student'.

It learns from (source event, LDEx record) pairs and nothing else.  It has no hand-written
rules for this use case.  What it starts with is the model (element order and code lists
from the XSD) and a fixed hypothesis space:

  * field functions: identity, MM/DD/YYYY -> ISO date, prefix, clip-at-threshold, code map,
    constant, list length;
  * decision lists (up to two literals per rule) over generic event features, for the
    outcome (accept or which reject reason), for any field no single source key explains,
    for whether an optional element or group is sent at all, and for which source rows of a
    group become items (so a row the reader never asked for can be learned away).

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
    nums = sorted(ctx["numeric"])
    for i, a in enumerate(nums):             # one source number against another
        for b in nums[i + 1:]:
            x, y = ev.get(a), ev.get(b)
            ok = isinstance(x, (int, float)) and isinstance(y, (int, float))
            f["le:%s:%s" % (a, b)] = ok and x <= y
            f["ge:%s:%s" % (a, b)] = ok and x >= y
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


def _bool(v):
    return None if not isinstance(v, bool) else ("true" if v else "false")


TRANSFORMS = {"identity": lambda v: None if v in (None, "") or isinstance(v, (list, dict)) else
              (_bool(v) if isinstance(v, bool) else str(v)),
              "date": _iso}


def learn_field(pairs, keys, feats_rows=None):
    """pairs: [(src_dict, target_value_or_None)].  Returns a field-function spec.

    Candidates, most preferred first: identity or date of one source key; a constant prefix
    before one key's value; clip at a threshold; a constant; a code map from one key; the
    length of a list; then a decision list over event features.
    """
    present = [(s, t) for s, t in pairs if t is not None]
    if not present:
        return {"kind": "never"}
    cands = []
    for k in keys:
        for tname, fn in TRANSFORMS.items():
            if all(fn(s.get(k)) == t for s, t in present):
                cands.append((0, k, {"kind": "map", "key": k, "transform": tname}))
        v0 = TRANSFORMS["identity"](present[0][0].get(k))
        t0 = present[0][1]
        if v0 and t0.endswith(v0) and len(t0) > len(v0):
            pre = t0[:-len(v0)]
            if all(TRANSFORMS["identity"](s.get(k)) is not None and t == pre + TRANSFORMS["identity"](s.get(k))
                   for s, t in present):
                cands.append((0.5, k, {"kind": "affix", "key": k, "prefix": pre}))
        xs = [(s.get(k), t) for s, t in present]
        if all(isinstance(x, int) and not isinstance(x, bool) and t.isdigit() for x, t in xs):
            clipped = [int(t) for x, t in xs if int(t) < x]
            if clipped and len(set(clipped)) == 1:
                th = clipped[0]
                if all(min(x, th) == int(t) for x, t in xs):
                    cands.append((1, k, {"kind": "clip", "key": k, "threshold": th}))
        if all(isinstance(s.get(k), list) for s, _ in present) and all(str(len(s[k])) == t for s, t in present):
            cands.append((2.5, k, {"kind": "count", "key": k}))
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
        sw = _learn_switch(present, rows, keys)
        if sw is not None:
            return sw
        return {"kind": "dlist", "dl": learn_decision_list(rows, [t for _, t in present])}
    return {"kind": "unexplained"}


def _learn_switch(present, rows, keys):
    """A value copied from one of several source keys, the key chosen by a decision list over
    event features (for example: the total after a decision is the decided amount when approved
    and the prior amount when declined).  None unless every example is explained."""
    fn = TRANSFORMS["identity"]
    explain = []
    for s, t in present:
        ks = [k for k in keys if fn(s.get(k)) == t]
        if not ks:
            return None
        explain.append(ks)
    cand = sorted({k for ks in explain for k in ks}, key=lambda k: (-sum(k in ks for ks in explain), k))
    if len(cand) < 2:
        return None
    labels = [next(k for k in cand if k in ks) for ks in explain]   # the most widely shared key first
    if len(set(labels)) < 2:
        return None
    dl = learn_decision_list(rows, labels)
    if any(apply_list(dl, r) != l for r, l in zip(rows, labels)):
        return None
    return {"kind": "switch", "dl": dl}


def eval_field(spec, src, feats=None, label=None):
    k = spec["kind"]
    if k == "map":
        return TRANSFORMS[spec["transform"]](src.get(spec["key"]))
    if k == "affix":
        v = TRANSFORMS["identity"](src.get(spec["key"]))
        return None if v is None else spec["prefix"] + v
    if k == "clip":
        x = src.get(spec["key"])
        return str(min(x, spec["threshold"])) if isinstance(x, int) else None
    if k == "count":
        x = src.get(spec["key"])
        return str(len(x)) if isinstance(x, list) else None
    if k == "codemap":
        v = src.get(spec["key"])
        return None if v is None else spec["table"].get(TRANSFORMS["identity"](v) if isinstance(v, bool) else str(v))
    if k == "const":
        return spec["value"]
    if k == "dlist":
        return apply_list(spec["dl"], feats or {})
    if k == "switch":
        return TRANSFORMS["identity"](src.get(apply_list(spec["dl"], feats or {})))
    if k == "outcome":
        return label
    return None


def outcome_features(label, reasons):
    """The rule that fired, as features ('outcome:X' has no '=' so it ranks as generic)."""
    return {"outcome:%s" % r: label == r for r in reasons}


# ---------------------------------------------------------------- group rows
def rows_of(ev, source):
    """The source rows behind a group: each row also sees the event's own scalars as '^key'."""
    parent = {"^" + k: v for k, v in ev.items() if not isinstance(v, (list, dict))}
    return [dict(parent, **r) for r in (ev.get(source) or []) if isinstance(r, dict)]


def row_features(row, rctx):
    f = {}
    for k, vals in rctx["categorical"].items():
        for v in vals:
            f["row:%s=%s" % (k, v)] = str(row.get(k)) == v
    for k, seen in rctx["kept_values"].items():
        f["row-unseen:%s" % k] = str(row.get(k)) not in seen
    return f


def _match(rows, items):
    """Which source row each target item came from (rows may have been dropped, order kept)."""
    out, j = [], 0
    for it in items:
        vals = {str(v) for v in it.values()}
        best = None
        for i in range(j, len(rows)):
            score = len(vals & {TRANSFORMS["identity"](v) for k, v in rows[i].items() if not k.startswith("^")})
            if score and (best is None or score > best[0]):
                best = (score, i)
        if best is None:
            return None
        out.append(best[1])
        j = best[1] + 1
    return out


# ---------------------------------------------------------------- the student
class Student:
    def __init__(self, weights=None):
        self.w = weights

    # -- training
    def fit(self, model, profile, examples):
        events = [e for e, _ in examples]
        acc = [(e, r) for e, r in examples if r["root"] == profile.accept_root]
        rej = [(e, r) for e, r in examples if r["root"] == profile.reject_root]
        ctx = build_ctx(events, [e for e, _ in acc])
        frows_all = [features(e, ctx) for e in events]
        labels = [profile.label(r) for _, r in examples]
        outcome = learn_decision_list(frows_all, labels, default="Accept")
        keys = sorted({k for e in events for k in e})
        fields = {}
        reasons = sorted({l for l in labels if l != "Accept"})
        for root, exs in ((profile.accept_root, acc), (profile.reject_root, rej)):
            frows = [features(e, ctx) for e, _ in exs]
            if root == profile.reject_root:      # a rejection's fields may depend on which rule fired
                for fr, (_, r) in zip(frows, exs):
                    fr.update(outcome_features(profile.label(r), reasons))
            groups = [g for g in profile.groups] if root == profile.accept_root else []
            specs = {}
            for path, info in model.leaves(root):
                if any(path.startswith(g + "/") or path == g for g in groups):
                    continue
                if root == profile.reject_root and path == profile.reason_path:
                    specs[path] = {"kind": "outcome"}
                    continue
                pairs = [(e, r["fields"].get(path)) for e, r in exs]
                spec = learn_field(pairs, keys, frows)
                if spec["kind"] in ("map", "affix", "clip", "codemap", "count", "switch"):
                    spec["presence"] = self._presence(pairs, frows, spec)
                specs[path] = spec
            fields[root] = specs
        group_specs = {}
        frows = [features(e, ctx) for e, _ in acc]
        for g, source in profile.groups.items():
            group_specs[g] = self._learn_group(model, profile.accept_root, g, source, acc, frows)
        self.w = {"version": 2, "ctx": ctx, "outcome": outcome, "fields": fields, "reasons": reasons,
                  "groups": group_specs, "n_examples": len(examples),
                  "roots": [profile.accept_root, profile.reject_root]}
        return self

    @staticmethod
    def _presence(pairs, frows, spec):
        rows, labels = [], []
        for i, (s, t) in enumerate(pairs):
            if eval_field(spec, s, frows[i]) is not None:
                rows.append(frows[i])
                labels.append(t is not None)
        if all(labels):
            return None
        return learn_decision_list(rows, labels, default=True)

    def _learn_group(self, model, root, g, source, acc, frows):
        sub = [(p[len(g) + 1:], i) for p, i in model.leaves(root) if p.startswith(g + "/")]
        if not sub:
            sub = [("", None)]          # a list of simple values
        ev_rows, ev_labels, items, kept_rows, all_rows = [], [], [], [], []
        for i, (e, r) in enumerate(acc):
            src = rows_of(e, source)
            if not src:
                continue
            tgt = r["groups"].get(g, [])
            ev_rows.append(frows[i])
            ev_labels.append(bool(tgt))
            if not tgt:
                continue
            idx = list(range(len(src))) if len(tgt) == len(src) else _match(src, tgt)
            if idx is None:
                continue
            for j, row in enumerate(src):
                all_rows.append((row, j in idx))
            items.extend((src[j], t) for j, t in zip(idx, tgt))
        if not any(ev_labels):
            return {"kind": "never"}
        keys = sorted({k for s, _ in items for k in s})
        item_specs = {}
        for p, _ in sub:
            item_specs[p] = learn_field([(s, (t.get(p) if isinstance(t, dict) else t)) for s, t in items], keys)
        presence = None if all(ev_labels) else learn_decision_list(ev_rows, ev_labels, default=True)
        row_presence, rctx = None, None
        if any(not kept for _, kept in all_rows):
            rkeys = sorted({k for r, _ in all_rows for k in r if not k.startswith("^")})
            cat = {}
            for k in rkeys:
                vals = {str(r.get(k)) for r, _ in all_rows if r.get(k) not in (None, "")}
                if len(vals) <= CATEGORICAL_MAX:
                    cat[k] = sorted(vals)
            kept = {k: sorted({str(r.get(k)) for r, kp in all_rows if kp}) for k in cat}
            rctx = {"categorical": cat, "kept_values": kept}
            row_presence = learn_decision_list([row_features(r, rctx) for r, _ in all_rows],
                                               [kp for _, kp in all_rows], default=True)
        return {"kind": "items", "source": source, "presence": presence, "items": item_specs,
                "row_presence": row_presence, "row_ctx": rctx}

    # -- inference
    def predict(self, model, profile, ev):
        w = self.w
        feats = features(ev, w["ctx"])
        label = apply_list(w["outcome"], feats)
        root = profile.accept_root if label == "Accept" else profile.reject_root
        if root == profile.reject_root:
            feats = dict(feats, **outcome_features(label, w.get("reasons", [])))
        out = {}
        for path, spec in w["fields"][root].items():
            v = eval_field(spec, ev, feats, label)
            if v is None:
                continue
            pres = spec.get("presence")
            if pres is not None and not apply_list(pres, feats):
                continue
            out[path] = v
        groups = {}
        if root == profile.accept_root:
            for g, spec in w["groups"].items():
                if spec["kind"] != "items":
                    continue
                src = rows_of(ev, spec["source"])
                if not src or (spec["presence"] is not None and not apply_list(spec["presence"], feats)):
                    continue
                items = []
                for row in src:
                    if spec["row_presence"] is not None and \
                            not apply_list(spec["row_presence"], row_features(row, spec["row_ctx"])):
                        continue
                    if "" in spec["items"]:
                        v = eval_field(spec["items"][""], row)
                        if v is not None:
                            items.append(v)
                        continue
                    item = {}
                    for p, fs in spec["items"].items():
                        v = eval_field(fs, row)
                        if v is not None:
                            item[p] = v
                    items.append(item)
                if items:
                    groups[g] = items
        return {"root": root, "fields": out, "groups": groups}

    # -- persistence
    def dumps(self):
        return json.dumps(self.w, indent=1, sort_keys=True)

    @classmethod
    def loads(cls, s):
        return cls(json.loads(s))
