"""Plugin for the stand-in use case (usecases/vol-ci-dental): LDEx-shaped, no licensed files."""
import copy

from .. import oracle, synth
from ..synth import corpus, seed_corpus, variants  # noqa: F401  (the plugin interface)

map_event = oracle.map_event
reject_reason = oracle.reject_reason


def conformance(uc, reader, record):
    """Reader spec + minimum necessary: optional elements only where permitted, values in scope."""
    p = []
    if record["root"] != "BenefitsEnrollment":
        return p
    f = record["fields"]
    permitted = set(reader.permitted_optional)
    for path, info in uc.model.leaves("BenefitsEnrollment"):
        if info["optional"] and path in f and path not in permitted:
            p.append("minimum-necessary: %s is not permitted for %s" % (path, reader.id))
    for g, items in record.get("groups", {}).items():
        if items and g not in permitted:
            p.append("minimum-necessary: %s is not permitted for %s" % (g, reader.id))
    if f.get("Header/ReceiverID") != reader.id:
        p.append("conformance: ReceiverID %r is not %s" % (f.get("Header/ReceiverID"), reader.id))
    if f.get("Transaction/Coverage/ProductTypeCode") not in reader.products:
        p.append("conformance: product %r not insured by %s" % (f.get("Transaction/Coverage/ProductTypeCode"), reader.id))
    if f.get("Transaction/Coverage/PlanID") not in reader.plan_ids():
        p.append("conformance: PlanID %r not in %s crosswalk" % (f.get("Transaction/Coverage/PlanID"), reader.id))
    return p


def allowed_phi_tokens(uc, reader, ev):
    return set()


def planted(uc, reader):
    ev = next(t for t in uc.tests if t.id == "T08").event
    good = oracle.map_event(uc, reader, ev)
    out = []

    def bad(name, path, value):
        r = copy.deepcopy(good)
        r["fields"][path] = value
        out.append((name, r))
    bad("phi-in-name", "Transaction/Member/Person/LastName", "Elderbrook " + ev["notes"])
    extra = [p for p, i in uc.model.leaves("BenefitsEnrollment") if i["optional"]
             and p not in reader.permitted_optional and "[]" not in p] or ["Transaction/Coverage/ElectedAmount"]
    bad("extra-element", extra[0], "912-34-9999" if extra[0].endswith("SSN") else "1")
    bad("bad-code", "Transaction/Coverage/CoverageTierCode", "EmployeeAndPets")
    bad("foreign-plan", "Transaction/Coverage/PlanID", "ZZZ-NOT-A-PLAN")
    bad("wrong-value", "Transaction/Member/Person/BirthDate", "1988-02-03")
    return ev, good, out


def leak_probe(uc):
    return "T08", "Transaction/Member/Person/FirstName", "notes"


def reader_summary(uc, reader):
    lines = ["Reader %s:" % reader.id]
    for code, p in sorted(reader.products.items()):
        lines.append("  product %s plans %s%s" % (code, ", ".join("%s->%s" % kv for kv in sorted(p["plans"].items())),
                                                  "; guaranteed issue %d" % p["gi"] if p["gi"] else ""))
    lines.append("  childAgeLimit %d. Optional elements allowed: %s. Every other optional element is withheld."
                 % (reader.child_age_limit, ", ".join(reader.permitted_optional)))
    return lines
