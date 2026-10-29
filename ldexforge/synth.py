"""Synthetic source events.  No real person is ever in a corpus.

Every name comes from the fixed pools below and every SSN is in the 900-999 area, which the
Social Security Administration never issues.  `gates.synthetic_hygiene` refuses any corpus that
breaks either rule, so real PHI cannot slip into training data by accident.
"""
import copy
import datetime as dt
import random

FIRST = ["Avery", "Rowan", "Quinn", "Sage", "Emery", "Linden", "Marlo", "Tamsin", "Oriel", "Briar",
         "Corin", "Dacey", "Ellery", "Fenna", "Galen", "Hollis", "Isra", "Jessamy", "Kestrel", "Lark",
         "Maren", "Nolan", "Odile", "Perrin", "Rhiannon", "Soren", "Teagan", "Ulla", "Vesper", "Wren"]
LAST = ["Quillfeather", "Marrowby", "Thistlewood", "Ashgrove", "Brackenridge", "Cobblestone", "Dunmere",
        "Elderbrook", "Fennimore", "Gladwell", "Hawthorne-Vale", "Ironwood", "Juniperhill", "Kettleby",
        "Larkspur", "Mossbank", "Nettlefield", "Oakhaven", "Pennywhistle", "Ravensmere"]
HEALTH_NOTES = ["mentioned asthma", "recent knee surgery", "type 2 diabetic", "pregnant, due in spring",
                "on blood pressure medication", "history of melanoma"]
HEALTH_Q = ["HQ-CANCER-10Y", "HQ-HEART", "HQ-STROKE", "HQ-DIABETES"]
PLANS = {"DEN": ["DEN-PPO-HI", "DEN-PPO-LO", "DEN-DHMO"], "CI": ["CI-STD", "CI-PLUS"], "VIS": ["VIS-STD"]}
UNKNOWN_PLANS = {"DEN": ["DEN-INDEMNITY", "DEN-EPO"], "CI": ["CI-ELITE"], "VIS": ["VIS-PLUS"]}
AMOUNTS = [5000, 10000, 15000, 19999, 20000, 20001, 25000, 30000, 40000, 50000]


def _date(rng, y0, y1):
    return dt.date(rng.randint(y0, y1), rng.randint(1, 12), rng.randint(1, 28))


def _mdy(d):
    return d.strftime("%m/%d/%Y")


def _ssn(rng):
    return "%03d-%02d-%04d" % (rng.randint(900, 999), rng.randint(1, 99), rng.randint(1, 9999))


def _person(rng, last=None, dob=None):
    return {"first": rng.choice(FIRST), "last": last or rng.choice(LAST),
            "dob": _mdy(dob), "sex": rng.choice("FMU")}


def _child_dob(rng, eff, age):
    """A birth date that makes the child exactly `age` on eff."""
    d = dt.date(eff.year - age - 1, rng.randint(1, 12), rng.randint(1, 28))
    while (eff.year - d.year - ((eff.month, eff.day) < (d.month, d.day))) != age:
        d = d.replace(year=d.year + 1)
    return d


def random_event(rng, n, prefix="S", fault_rate=0.3, allow=None):
    """One synthetic event.  `allow` (a set) narrows products/tiers/events, for seed corpora."""
    allow = allow or {}
    ev_type = rng.choice(allow.get("event", ["NEW"] * 6 + ["CHG"] * 2 + ["TERM"] * 2))
    product = rng.choice(allow.get("product", ["DEN"] * 13 + ["CI"] * 6 + ["VIS"]))
    tier = rng.choice(allow.get("tier", ["EE", "ES", "EC", "FAM"]))
    eff = dt.date(rng.choice([2026, 2027]), rng.choice([1, 1, 1, 4, 7, 10]), 1)
    hire = _date(rng, 2000, eff.year - 1)
    last = rng.choice(LAST)
    emp = _person(rng, last, _date(rng, 1960, 2000))
    plans = PLANS[product]
    plan = rng.choice(allow.get("plan", plans))
    if not allow and rng.random() < 0.06:
        plan = rng.choice(UNKNOWN_PLANS[product])
    ev = {"event_id": "%s%05d" % (prefix, n),
          "received_at": "%sT%02d:%02d:00Z" % ((eff - dt.timedelta(days=rng.randint(5, 60))).isoformat(),
                                               rng.randint(0, 23), rng.randint(0, 59)),
          "event": ev_type, "group": "G-4%04d" % rng.randint(0, 9999), "emp_id": "E%06d" % rng.randint(1, 999999),
          "first": emp["first"], "last": emp["last"], "dob": emp["dob"], "sex": emp["sex"],
          "hire_date": _mdy(hire), "product": product, "plan": plan, "tier": tier,
          "eff": _mdy(eff), "dependents": [], "synthetic": True}
    if rng.random() < 0.9:
        ev["ssn"] = _ssn(rng)
    if product == "CI":
        ev["amount"] = rng.choice(allow.get("amount", AMOUNTS))
        if rng.random() < 0.4:
            ev["health_answers"] = [{"q": q, "a": rng.choice("YN")} for q in rng.sample(HEALTH_Q, 2)]
    if rng.random() < 0.2:
        ev["notes"] = "employee " + rng.choice(HEALTH_NOTES)
    if tier in ("ES", "FAM"):
        ev["dependents"].append(dict(_person(rng, last, _date(rng, 1960, 2002)), rel="SP"))
    if tier in ("EC", "FAM"):
        for _ in range(rng.randint(1, 3)):
            age = rng.choice(list(range(0, 24)) * 2 + [24, 25, 26, 27, 28])
            if allow:
                age = rng.randint(0, 20)
            ev["dependents"].append(dict(_person(rng, last, _child_dob(rng, eff, age)), rel="CH"))
    if ev_type == "TERM":
        ev["term"] = _mdy(eff + dt.timedelta(days=rng.randint(30, 360)))
    if not allow and rng.random() < fault_rate:
        _fault(rng, ev, eff)
    return ev


def _fault(rng, ev, eff):
    kind = rng.choice(["missing", "before_hire", "tier", "over_age"])
    if kind == "missing":
        ev[rng.choice(["first", "last", "dob", "emp_id", "eff"])] = ""
    elif kind == "before_hire":
        ev["hire_date"] = _mdy(eff + dt.timedelta(days=rng.randint(1, 200)))
    elif kind == "tier":
        ev["tier"] = rng.choice([t for t in ["EE", "ES", "EC", "FAM"] if t != ev["tier"]])
    else:
        ev["dependents"].append(dict(_person(rng, ev["last"] or "Oakhaven", _child_dob(rng, eff, rng.choice([26, 27, 29]))),
                                     rel="CH"))


def corpus(seed, n, prefix, **kw):
    rng = random.Random(seed)
    return [random_event(rng, i, prefix, **kw) for i in range(n)]


def seed_corpus(seed, n):
    """The deliberately narrow starting corpus: new dental elections, employee only."""
    rng = random.Random(seed)
    allow = {"event": ["NEW"], "product": ["DEN"], "tier": ["EE"], "plan": ["DEN-PPO-HI"]}
    return [random_event(rng, i, "SEED", allow=allow) for i in range(n)]


def _shift_years(s, k):
    if not s:
        return s
    m, d, y = s.split("/")
    if (m, d) == ("02", "29"):
        d = "28"            # no leap day in most target years
    return "%s/%s/%04d" % (m, d, int(y) + k)


def variants(ev, n, rng, prefix):
    """n events that keep what made `ev` interesting and change who and when.

    Codes, amounts, dependents' roles and every date relation are kept; names, IDs and SSNs are
    redrawn and all dates move together by whole years, so ages and orderings do not change.
    """
    out = []
    for i in range(n):
        v = copy.deepcopy(ev)
        k = rng.choice([-2, -1, 1, 2])
        last = rng.choice(LAST)
        v["event_id"] = "%s%05d" % (prefix, rng.randint(0, 99999))
        for key in ("dob", "hire_date", "eff", "term"):
            if key in v:
                v[key] = _shift_years(v[key], k)
        if v.get("received_at"):
            v["received_at"] = "%04d%s" % (int(v["received_at"][:4]) + k, v["received_at"][4:])
        if v.get("first"):
            v["first"] = rng.choice(FIRST)
        if v.get("last"):
            v["last"] = last
        if v.get("emp_id"):
            v["emp_id"] = "E%06d" % rng.randint(1, 999999)
        if v.get("ssn"):
            v["ssn"] = _ssn(rng)
        v["group"] = "G-4%04d" % rng.randint(0, 9999)
        for d in v.get("dependents") or []:
            d["first"] = rng.choice(FIRST)
            d["last"] = last
            d["dob"] = _shift_years(d["dob"], k)
        if v.get("notes"):
            v["notes"] = "employee " + rng.choice(HEALTH_NOTES)
        v["synthetic"] = True
        out.append(v)
    return out
