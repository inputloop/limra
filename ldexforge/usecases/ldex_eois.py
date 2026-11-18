"""Plugin for usecases/ldex-eois-ci: LDEx Evidence of Insurability Status 1.1, carrier to benefits
administrator.

  * source: the carrier's underwriting record for one pended coverage (a decision, or an
    application-status change);
  * output: an EOIS 1.1 Transmission whose Coverage carries UnderwritingStatus;
  * rejection: an LDEx Response 1.3 (the RSP shipped with EOIS), whose EntityCode and
    MessageTypeCode are LIMRA code lists, unlike RSP 2.0;
  * readers: the benefits administrator, described by the carrier's LDEx BCM for the group it
    administers, plus partner terms (BAA, transport, withheld elements).

Test-plan rules applied: EI-1.x/EI-3.x #5 (employer), #6 (employee identifier), #7 (coverage),
EI-3.1 (no record), EI-1.x #8 (an EOI decision needs a pended amount).
"""
import copy
import datetime as dt
import os
import random
import xml.etree.ElementTree as ET

from ..oracle import iso
from ..synth import FIRST, LAST, _date, _mdy, _shift_years, _ssn

E = "Employer[]/Employee[]/"
C = E + "Coverage[]/"
U = C + "UnderwritingStatus/"
R = "TransactionDetail[]/TransactionRemark[]/"
G_DEP, G_INS = E + "Dependent[]", C + "CoverageInsured[]"

# reason -> (EntityCode, FieldName, MessageTypeCode); all three from the RSP 1.3 vocabulary
REMARK = {
    "EmployerNotFound": ("Employer", "EmployerPartyID", "InvalidMasterAgreementNumber"),
    "ApplicantNotIdentified": ("Employee", "EmployeePartyID", "SSNorEmployeeIdentifierRequired"),
    "CoverageNotIdentified": ("Coverage", "CoverageID", "MissingCoverage"),
    "UnknownCoverage": ("Coverage", "BenefitPlanIdentifier", "UnknownCoverageOrApplicant"),
    "MissingDecision": ("UnderwritingStatus", "UnderwritingDecisionCode", "MissingUnderwritingDecisionCode"),
    "MissingStatus": ("UnderwritingStatus", "ApplicationStatusCode", "MissingApplicationStatus"),
    "NothingPended": ("ElectedCoverage", "ElectedBenefitAmount", "InvalidBenefitAmount"),
    "BadPartialAmount": ("UnderwritingStatus", "UnderwritingApprovedBenefitAmount", "InvalidBenefitAmount"),
}


def _strip(root):
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


class Reader:
    def __init__(self, partner_path):
        p = _strip(ET.parse(partner_path).getroot())
        self.path = partner_path
        self.id = p.get("id")
        self.bcm_path = os.path.normpath(os.path.join(os.path.dirname(partner_path), p.get("bcm")))
        self.hipaa = dict(p.find("Hipaa").attrib)
        self.transport = dict(p.find("Transport").attrib)
        self.retention = dict(p.find("Retention").attrib)
        self.withhold = [x.text.strip() for x in p.findall("Withhold/Path")]
        b = p.find("Batch")
        self.max_employees = int(b.get("maxEmployees")) if b is not None else None
        bcm = _strip(ET.parse(self.bcm_path).getroot())
        gp = bcm.find("GroupProfile")
        self.name = bcm.findtext("ReceiverName")           # the administrator this BCM was sent to
        self.carrier_name = gp.findtext("Carrier/CarrierName")
        self.employer_id = gp.findtext("Employer/EmployerPartyID")
        self.employer_name = gp.findtext("Employer/EmployerName")
        self.master_agreement = gp.findtext("CarrierMasterAgreementNumber/MasterAgreementNumber")
        self.plans = {}
        for bp in gp.findall("GroupConfiguration/BenefitPlan"):
            gi = bp.findtext("ProposedInsuredLimits/IssueLimits/GIAmount")
            self.plans[bp.findtext("BenefitPlanID")] = {
                "type": bp.findtext("BenefitPlanType"), "identifier": bp.findtext("BenefitPlanIdentifier"),
                "gi": int(float(gi)) if gi else None}
        self.products = sorted({x["type"] for x in self.plans.values()})


load_reader = Reader


# ---------------------------------------------------------------- the oracle
def reject_reason(uc, reader, ev):
    if not ev.get("employer_id") or ev["employer_id"] != reader.employer_id:
        return "EmployerNotFound"
    if not ev.get("emp_id"):
        return "ApplicantNotIdentified"
    if not ev.get("coverage_id"):
        return "CoverageNotIdentified"
    if ev.get("plan") not in reader.plans:
        return "UnknownCoverage"
    if ev["kind"] == "DECISION" and not ev.get("decision"):
        return "MissingDecision"
    if ev["kind"] == "STATUS" and not ev.get("app_status"):
        return "MissingStatus"
    if ev["elected_amount"] <= ev["approved_amount"]:
        return "NothingPended"
    if ev.get("decision") == "PARTIAL" and not (ev["approved_amount"] < ev.get("decided_amount", 0) < ev["elected_amount"]):
        return "BadPartialAmount"
    return None


def map_event(uc, reader, ev):
    reason = reject_reason(uc, reader, ev)
    if reason:
        entity, field, kind = REMARK[reason]
        f = {"TransmissionGUID": "RSP-" + ev["event_id"], "TransmissionStatusCode": "Failure",
             "CreationDateTime": ev["created_at"], R + "EntityCode": entity, R + "EntityReferenceID": ev["event_id"],
             R + "FieldName": field, R + "RemarkStatusCode": "Error", R + "MessageTypeCode": kind, R + "MessageText": reason}
        if ev.get("employer_id"):
            f["TransactionDetail[]/EmployerPartyID"] = ev["employer_id"]
        if ev.get("emp_id"):
            f["TransactionDetail[]/EmployeePartyID"] = ev["emp_id"]
        return {"root": uc.profile.reject_root, "fields": f, "groups": {}}
    cm = uc.codemaps
    plan = reader.plans[ev["plan"]]
    f = {
        "TransmissionGUID": ev["event_id"],
        "SenderName": reader.carrier_name,
        "SenderPlatformName": uc.sender["platform"],
        "ReceiverName": reader.name,
        "CreationDateTime": ev["created_at"],
        "TestProductionCode": "Test",
        "TransmissionTypeCode": "ChangesOnly",
        "SchemaVersionIdentifier": uc.model.schema_of(uc.profile.accept_root).version,
        "Employer[]/EmployerPartyID": ev["employer_id"],
        "Employer[]/MasterAgreementNumber": reader.master_agreement,
        "Employer[]/EmployerName": reader.employer_name,
        E + "EmployeePartyID": ev["emp_id"],
        C + "CoverageID": ev["coverage_id"],
        C + "ProductTypeCode": plan["type"],
        C + "BenefitPlanIdentifier": plan["identifier"],
        C + "CoverageTierCode": cm["tier"][ev["tier"]],
        C + "BenefitAmount": str(ev["approved_amount"]),
        C + "ElectedCoverage/ElectedCoverageTierCode": cm["tier"][ev["tier"]],
        C + "ElectedCoverage/ElectedBenefitAmount": str(ev["elected_amount"]),
        U + "ApplicationStatusCode": cm["app_status"][ev["app_status"]],
        U + "ApplicationStatusDateTime": ev["status_at"],
        U + "EvidenceChannelCode": cm["channel"][ev["channel"]],
        "Audit/AuditID": "AUD-" + ev["event_id"],
        "Audit/EmployerRecordQuantity": "1",
        "Audit/EmployeeRecordQuantity": "1",
        "Audit/DependentRecordQuantity": str(len(ev.get("dependents") or [])),
        "Audit/CoverageRecordQuantity": "1",
        "Audit/UnderwritingStatusRecordQuantity": "1",
    }
    if ev.get("ssn"):
        f[E + "EmployeeSocialSecurityNumber"] = ev["ssn"]
    if ev.get("first"):
        f[E + "EmployeeName/FirstName"] = ev["first"]
    if ev.get("last"):
        f[E + "EmployeeName/LastName"] = ev["last"]
    if ev.get("status_reason"):
        f[U + "ApplicationStatusReasonCode"] = cm["status_reason"][ev["status_reason"]]
    if ev["kind"] == "DECISION":
        d = ev["decision"]
        f[U + "UnderwritingDecisionCode"] = cm["decision"][d]
        if d in ("CLOSED_CARRIER", "CLOSED_WITHDRAWN"):
            f[U + "UnderwritingDecisionReasonCode"] = cm["closed_reason"][d]
        f[U + "UnderwritingDecisionEffectiveDate"] = iso(ev["decision_date"])
        f[U + "UnderwritingDecisionCoverageTierCode"] = cm["tier"][ev["tier"]]
        if d in ("APPROVED", "PARTIAL"):
            f[U + "UnderwritingApprovedBenefitAmount"] = str(ev["decided_amount"])
            f[U + "TotalBenefitAmount"] = str(ev["decided_amount"])
        else:                                  # declined or closed: the in-force amount stands
            f[U + "TotalBenefitAmount"] = str(ev["approved_amount"])
    for path in reader.withhold:
        f.pop(path, None)
    groups = {}
    deps = [{"DependentPartyID": d["id"], "DependentRelationshipTypeCode": cm["rel"][d["rel"]],
             "DependentBirthDate": iso(d["dob"])} for d in ev.get("dependents") or []]
    if deps:
        groups[G_DEP] = deps
    groups[G_INS] = [{"InsuredPartyID": i["id"], "PrimaryInsuredIndicator": "true" if i["primary"] else "false"}
                     for i in ev.get("insureds") or []]
    return {"root": uc.profile.accept_root, "fields": f, "groups": groups}


# ---------------------------------------------------------------- gates the plugin owns
def allowed_phi_tokens(uc, reader, ev):
    return set()


def conformance(uc, reader, record):
    p = []
    if record["root"] != uc.profile.accept_root:
        return p
    f, g = record["fields"], record.get("groups", {})
    if f.get("ReceiverName") != reader.name:
        p.append("conformance: payload is addressed to %r, not %s" % (f.get("ReceiverName"), reader.name))
    if f.get("Employer[]/EmployerPartyID") != reader.employer_id or \
            f.get("Employer[]/MasterAgreementNumber") != reader.master_agreement:
        p.append("conformance: employer or master agreement is not one %s administers (EI #5)" % reader.id)
    plan = next((x for x in reader.plans.values() if x["identifier"] == f.get(C + "BenefitPlanIdentifier")), None)
    if plan is None:
        p.append("conformance: plan %r is not in the group's BCM (EI-3.1)" % f.get(C + "BenefitPlanIdentifier"))
    for path in reader.withhold:
        if path in f:
            p.append("minimum-necessary: %s is withheld by agreement with %s" % (path, reader.id))
    try:
        if float(f[C + "ElectedCoverage/ElectedBenefitAmount"]) <= float(f[C + "BenefitAmount"]):
            p.append("conformance: elected amount not above the in-force amount: nothing is pended (EI-1.x #8)")
    except (KeyError, ValueError):
        p.append("conformance: BenefitAmount and ElectedBenefitAmount are both needed")
    if (U + "UnderwritingDecisionCode") in f and f.get(U + "ApplicationStatusCode") != "Completed":
        p.append("conformance: a decision with an application that is not Completed")
    if not any(i.get("PrimaryInsuredIndicator") == "true" for i in g.get(G_INS, [])):
        p.append("conformance: no primary CoverageInsured")
    return p


def planted(uc, reader):
    ev = next(t for t in uc.tests if t.id == "E03").event      # a decline with underwriting notes
    good = map_event(uc, reader, dict(ev, employer_id=reader.employer_id,
                                      plan=sorted(reader.plans)[0]))
    ev = dict(ev, employer_id=reader.employer_id, plan=sorted(reader.plans)[0])
    out = []

    def bad(name, fn):
        r = copy.deepcopy(good)
        fn(r)
        out.append((name, r))
    bad("phi-in-field", lambda r: r["fields"].__setitem__(C + "CoverageID", ev["coverage_id"] + " " + ev["uw_notes"]))
    if reader.withhold:
        bad("withheld-element", lambda r: r["fields"].__setitem__(reader.withhold[0], "912-34-9999"))
    bad("bad-code", lambda r: r["fields"].__setitem__(U + "UnderwritingDecisionCode", "Maybe"))
    bad("foreign-plan", lambda r: r["fields"].__setitem__(C + "BenefitPlanIdentifier", "ZZZ-NOT-A-PLAN"))
    bad("nothing-pended", lambda r: r["fields"].__setitem__(C + "ElectedCoverage/ElectedBenefitAmount",
                                                             r["fields"][C + "BenefitAmount"]))
    bad("wrong-value", lambda r: r["fields"].__setitem__(U + "TotalBenefitAmount", "1"))
    return ev, good, out


def leak_probe(uc):
    """Orbit accepts E01 (BMI and an ICD-10 code), Beacon accepts E20 (dialysis, N18.6)."""
    return [("E01", C + "CoverageID", "medical_codes"), ("E01", C + "CoverageID", "uw_notes"),
            ("E20", C + "CoverageID", "uw_notes"), ("E20", C + "CoverageID", "medical_codes")]


def reader_summary(uc, reader):
    lines = ["Reader %s (%s) administers employer %s %s, master agreement %s, for carrier %s:" % (
        reader.id, reader.name, reader.employer_id, reader.employer_name, reader.master_agreement, reader.carrier_name)]
    for pid, p in sorted(reader.plans.items()):
        lines.append("  plan %s (%s)%s" % (p["identifier"], p["type"], "; guaranteed issue %d" % p["gi"] if p["gi"] else ""))
    if reader.withhold:
        lines.append("  withhold: %s" % ", ".join(reader.withhold))
    return lines


def reference_artifacts(uc):
    """F12 for EOIS: the reference instance, the 5 EI samples that are valid (4 EOIS documents and
    one RSP response) and the 14 response samples must pass; the 8 defective EI samples (7 with
    DependentIdentifier, which the schema does not define, and 1 truncated file) must fail."""
    import glob
    from ..spec import ldex_home
    base = os.path.join(ldex_home(), "LDExEvidenceOfInsurabilityStatus_1.1.2022.12.31")
    good = [os.path.join(base, "5. StructuredFiles", "LDExEOIS_1.1.2022.12.31.xml")]
    samples = sorted(glob.glob(os.path.join(base, "3. Samples", "EI-*.xml")))
    valid = {"EI-2.3", "EI-2.4", "EI-3.4", "EI-3.5"}
    good += [s for s in samples if os.path.basename(s)[:6] in valid or s.endswith("-Response.xml")]
    good += sorted(glob.glob(os.path.join(base, "3. Samples", "Response", "*.xml")))
    bad = [s for s in samples if s not in good]
    return good, bad


# ---------------------------------------------------------------- batch files
def batch_integrity(uc, reader, top):
    p = []
    if top.findtext("ReceiverName") != reader.name:
        p.append("batch: ReceiverName %r is not %s" % (top.findtext("ReceiverName"), reader.name))
    covs = set()
    for er in top.findall("Employer"):
        for e in er.findall("Employee"):
            people = {e.findtext("EmployeePartyID")} | {d.findtext("DependentPartyID") for d in e.findall("Dependent")}
            for c in e.findall("Coverage"):
                cid = c.findtext("CoverageID")
                if cid in covs:
                    p.append("batch: CoverageID %s appears twice" % cid)
                covs.add(cid)
                ins = c.findall("CoverageInsured")
                if sum(1 for i in ins if i.findtext("PrimaryInsuredIndicator") == "true") != 1:
                    p.append("batch: coverage %s does not have exactly one primary insured" % cid)
                for i in ins:
                    if i.findtext("InsuredPartyID") not in people:
                        p.append("batch: coverage %s insures an unknown party" % cid)
                if c.find("UnderwritingStatus") is None:
                    p.append("batch: coverage %s has no UnderwritingStatus" % cid)
    return p


def extract(uc, xml_text, coverage_id):
    from .. import xmlio
    top = ET.fromstring(xml_text.strip().encode("utf-8"))
    for er in list(top.findall("Employer")):
        hit = False
        for e in list(er.findall("Employee")):
            keep = [c for c in e.findall("Coverage") if c.findtext("CoverageID") == coverage_id]
            if not keep:
                er.remove(e)
                continue
            for c in list(e.findall("Coverage")):
                if c is not keep[0]:
                    e.remove(c)
            hit = True
        if not hit:
            top.remove(er)
    return xmlio.parse(uc.model, ET.tostring(top, encoding="unicode"), uc.profile.groups)


def coverage_view(uc, rec):
    keep = {k: v for k, v in rec["fields"].items() if k.startswith("Employer[]/")}
    groups = {k: v for k, v in rec.get("groups", {}).items() if k != G_DEP}
    return keep, groups


# ---------------------------------------------------------------- LLM student: prompt facts, steps, focus
def prompt_context(uc, reader, ev):
    """Facts for an LLM student's prompt (llmformat-v5 and later), from the reader's BCM: the employer
    it administers and the plans it knows."""
    return ["#reader %s employer %s plans %s" % (reader.id, reader.employer_id, " ".join(sorted(reader.plans)))]


prompt_context_full = prompt_context


def decision_steps(uc, reader, ev, full=False):
    """The checks behind the decision, one line each in the order the rules apply, ending at the
    first that fails, which names the reject reason.  An llmformat-v6/v7 student writes these itself
    before its accept/reject line (see ldex_bem2.decision_steps); they are a label, never in the
    prompt.  Each line shows what it compares.  An accepted event ends with the total benefit amount
    and where it comes from."""
    out = []

    def step(text, reason=None):
        out.append("#%d %s %s" % (len(out) + 1, text, reason or "ok"))
        return not reason
    er = ev.get("employer_id")
    if not step("employer %s %s %s" % (er or "missing", "=" if er == reader.employer_id else "not", reader.employer_id),
                er != reader.employer_id and "EmployerNotFound"):
        return out
    if not step("applicant" + ("" if ev.get("emp_id") else " missing"), not ev.get("emp_id") and "ApplicantNotIdentified"):
        return out
    if not step("coverage" + ("" if ev.get("coverage_id") else " missing"),
                not ev.get("coverage_id") and "CoverageNotIdentified"):
        return out
    known = ev.get("plan") in reader.plans
    if not step("plan %s%s" % (ev.get("plan"), "" if known else " unknown"), not known and "UnknownCoverage"):
        return out
    if ev["kind"] == "DECISION":
        if not step("decision %s" % (ev.get("decision") or "missing"), not ev.get("decision") and "MissingDecision"):
            return out
    elif not step("status %s" % (ev.get("app_status") or "missing"), not ev.get("app_status") and "MissingStatus"):
        return out
    el, ap = ev["elected_amount"], ev["approved_amount"]
    if not step("pended elected %d%s%d approved" % (el, ">" if el > ap else "<=", ap), el <= ap and "NothingPended"):
        return out
    d = ev.get("decision")
    if d == "PARTIAL":
        dec = ev.get("decided_amount", 0)
        lo, hi = ap < dec, dec < el
        if not step("partial %d%s%d%s%d" % (ap, "<" if lo else ">=", dec, "<" if hi else ">=", el),
                    not (lo and hi) and "BadPartialAmount"):
            return out
    else:
        step("partial none")
    if ev["kind"] != "DECISION":
        step("total none")
    elif d in ("APPROVED", "PARTIAL"):
        step("total decided %d" % ev["decided_amount"])
    else:
        step("total in force %d" % ap)
    return out


FOCUS_KINDS = ("employer", "partial", "lists")


def focus_events(uc, reader, seed, n, prefix):
    """Fresh events on the cases an LLM student got wrong on fresh data (training only; the oracle
    labels each): employer  the reader's own employer, another real one, an unknown one or none;
    partial  a partial decision with the decided amount at, just inside or just outside the bounds;
    lists    one to four dependents (mostly one), some with hyphenated IDs sharing a stem."""
    rng = random.Random(seed)
    own = [e for e in EMPLOYERS if e[0] == reader.employer_id] or EMPLOYERS
    out = []
    for i in range(n):
        kind = FOCUS_KINDS[i % len(FOCUS_KINDS)]
        if kind == "employer":
            ev = random_event(rng, i, prefix, fault_rate=0.0, allow={"employer": own})
            if rng.random() < 0.5:
                other = [e[0] for e in EMPLOYERS if e[0] != reader.employer_id]
                ev["employer_id"] = rng.choice(other + ["ER-UNKNOWN", "", "ER-" + rng.choice(LAST).upper()])
        elif kind == "partial":
            ev = random_event(rng, i, prefix, fault_rate=0.0, allow={"employer": own, "kind": ["DECISION"], "decision": ["PARTIAL"]})
            ap, el = ev["approved_amount"], ev["elected_amount"]
            ev["decided_amount"] = rng.choice([ap, ap + 1, ap + 500, el - 500, el - 1, el, el + 500, ap - 500,
                                               rng.randrange(ap + 1, el)])
        else:
            ev = random_event(rng, i, prefix, fault_rate=0.0, allow={"employer": own, "tier": ["ES", "EC", "FAM"]})
            last = ev["last"]
            want = rng.choice([1, 1, 1, 2, 2, 3, 4])    # mostly one: all-long lists taught a student to add dependents
            ev["dependents"] = ev["dependents"][:want]
            while len(ev["dependents"]) < want:
                ev["dependents"].append({"id": "D%06d" % rng.randint(1, 999999), "rel": "CH", "first": rng.choice(FIRST),
                                         "last": last, "dob": _mdy(_date(rng, 2003, 2025))})
            if rng.random() < 0.5:
                tag = "".join(rng.choice("ABFGJKMNPQRVWXYZ") for _ in range(2)) + "%02d" % rng.randint(0, 99)
                for k, dp in enumerate(ev["dependents"], 1):
                    dp["id"] = "D-%s-%d" % (tag, k)
        ev["event_id"] = "%s%05d" % (prefix, i)
        _relink(ev)
        out.append(ev)
    return out


# ---------------------------------------------------------------- synthetic events
EMPLOYERS = [("ER-ORBITVILLE", ["ACM-CI-STD27", "ACM-CI-PLS27"], 20000),
             ("ER-QUILLTON", ["ACM-CI-QF27", "ACM-CI-QFP27"], None)]
GI = {"ACM-CI-STD27": 20000, "ACM-CI-PLS27": 20000, "ACM-CI-QF27": 15000, "ACM-CI-QFP27": 25000}
UNKNOWN_PLANS = ["ACM-CI-ELITE27", "ACM-LTD-27"]
NOTES = ["A1C 9.1, uncontrolled", "stage II melanoma 2021", "two cardiac stents 2023", "BMI 41",
         "on dialysis", "recent chemotherapy"]
CODES = ["E11.65", "C43.9", "I25.10", "E66.01", "N18.6", "Z51.11"]


def random_event(rng, n, prefix="S", fault_rate=0.3, allow=None):
    allow = allow or {}
    er, plans, _ = rng.choice(allow.get("employer", EMPLOYERS))
    plan = rng.choice(allow.get("plan", plans))
    if not allow and rng.random() < 0.06:
        plan = rng.choice(UNKNOWN_PLANS)
    kind = rng.choice(allow.get("kind", ["DECISION"] * 3 + ["STATUS"] * 2))
    gi = GI.get(plan, 20000)
    elected = gi + rng.choice([5000, 10000, 15000, 20000, 30000])
    tier = rng.choice(allow.get("tier", ["EE", "EE", "ES", "EC", "FAM"]))
    last = rng.choice(LAST)
    created = dt.datetime(rng.choice([2026, 2027]), rng.randint(1, 12), rng.randint(1, 28), rng.randint(0, 23), rng.randint(0, 59))
    ev = {"event_id": "%s%05d" % (prefix, n), "created_at": created.strftime("%Y-%m-%dT%H:%M:%SZ"), "kind": kind,
          "employer_id": er, "emp_id": "E%06d" % rng.randint(1, 999999), "first": rng.choice(FIRST), "last": last,
          "coverage_id": "C%07d" % rng.randint(1, 9999999), "plan": plan, "tier": tier,
          "approved_amount": gi, "elected_amount": elected, "channel": rng.choice(["WEB", "WEB", "PAPER"]),
          "status_at": (created - dt.timedelta(hours=rng.randint(1, 400))).strftime("%Y-%m-%dT%H:%M:%SZ"),
          "dependents": [], "synthetic": True}
    if rng.random() < 0.9:
        ev["ssn"] = _ssn(rng)
    if kind == "DECISION":
        d = rng.choice(allow.get("decision", ["APPROVED"] * 3 + ["PARTIAL"] * 2 + ["DECLINED"] * 2 +
                                 ["CLOSED_CARRIER", "CLOSED_WITHDRAWN"]))
        ev.update(decision=d, app_status="COMPLETED", decision_date=_mdy(created.date() - dt.timedelta(days=rng.randint(0, 5))))
        if d == "APPROVED":
            ev["decided_amount"] = elected
        elif d == "PARTIAL":
            ev["decided_amount"] = rng.choice([a for a in range(gi + 2500, elected, 2500)] or [gi + 1000])
        if d == "DECLINED" or rng.random() < 0.3:
            ev["uw_notes"] = rng.choice(NOTES)
            ev["medical_codes"] = rng.sample(CODES, 2)
    else:
        s = rng.choice(["NOT_STARTED", "NOT_SUBMITTED", "PENDING", "COMPLETED"])
        ev["app_status"] = s
        if s == "NOT_SUBMITTED":
            ev["status_reason"] = rng.choice(["INCOMPLETE", "WAITING"])
        elif s == "PENDING":
            ev["status_reason"] = "REVIEWING"
    if tier in ("ES", "FAM"):
        ev["dependents"].append({"id": "D%06d" % rng.randint(1, 999999), "rel": "SP", "first": rng.choice(FIRST),
                                 "last": last, "dob": _mdy(_date(rng, 1960, 2000))})
    if tier in ("EC", "FAM"):
        for _ in range(rng.randint(1, 2)):
            ev["dependents"].append({"id": "D%06d" % rng.randint(1, 999999), "rel": "CH", "first": rng.choice(FIRST),
                                     "last": last, "dob": _mdy(_date(rng, 2003, 2025))})
    if not allow and rng.random() < fault_rate:
        kind_f = rng.choice(["employer", "emp", "coverage", "decision", "pended", "partial"])
        if kind_f == "employer":
            ev["employer_id"] = rng.choice(["", "ER-UNKNOWN"])
        elif kind_f == "emp":
            ev["emp_id"] = ""
        elif kind_f == "coverage":
            ev["coverage_id"] = ""
        elif kind_f == "decision":
            if ev["kind"] == "DECISION":
                ev["decision"] = ""
                ev.pop("decided_amount", None)
            else:
                ev["app_status"] = ""
                ev.pop("status_reason", None)
        elif kind_f == "pended":
            ev["elected_amount"] = rng.choice([gi, gi - 5000])
            ev.pop("decided_amount", None) if ev.get("decision") == "PARTIAL" else None
        elif ev.get("decision") == "PARTIAL":
            ev["decided_amount"] = rng.choice([elected, elected + 5000, gi])
    _relink(ev)
    return ev


def _relink(ev):
    ev["insureds"] = [{"id": ev.get("emp_id", ""), "primary": True}] + \
        [{"id": d["id"], "primary": False} for d in ev.get("dependents") or []]


def corpus(seed, n, prefix, **kw):
    rng = random.Random(seed)
    return [random_event(rng, i, prefix, **kw) for i in range(n)]


def seed_corpus(seed, n):
    """The narrow start: full approvals for Orbitville's standard CI plan, employee only."""
    rng = random.Random(seed)
    allow = {"employer": [EMPLOYERS[0]], "plan": ["ACM-CI-STD27"], "kind": ["DECISION"],
             "decision": ["APPROVED"], "tier": ["EE"]}
    return [random_event(rng, i, "SEED", allow=allow) for i in range(n)]


def variants(ev, n, rng, prefix):
    out = []
    for _ in range(n):
        v = copy.deepcopy(ev)
        k = rng.choice([-1, 1])
        v["event_id"] = "%s%05d" % (prefix, rng.randint(0, 99999))
        for key in ("created_at", "status_at"):
            if v.get(key):
                v[key] = "%04d%s" % (int(v[key][:4]) + k, v[key][4:])
        if v.get("decision_date"):
            v["decision_date"] = _shift_years(v["decision_date"], k)
        if v.get("emp_id"):
            v["emp_id"] = "E%06d" % rng.randint(1, 999999)
        if v.get("coverage_id"):
            v["coverage_id"] = "C%07d" % rng.randint(1, 9999999)
        if v.get("ssn"):
            v["ssn"] = _ssn(rng)
        last = rng.choice(LAST)
        if v.get("first"):
            v["first"] = rng.choice(FIRST)
        if v.get("last"):
            v["last"] = last
        for d in v.get("dependents") or []:
            d["id"] = "D%06d" % rng.randint(1, 999999)
            d["first"] = rng.choice(FIRST)
            d["last"] = last
            d["dob"] = _shift_years(d["dob"], k)
        if v.get("uw_notes"):
            v["uw_notes"] = rng.choice(NOTES)
            v["medical_codes"] = rng.sample(CODES, 2)
        v["synthetic"] = True
        _relink(v)
        out.append(v)
    return out


def batch_events(seed, n_employees, prefix="BT"):
    """A day of underwriting output: many applicants, some with a status push and later a decision
    on the same coverage (the later record must win)."""
    rng = random.Random(seed)
    day1, day2 = [], []
    for i in range(n_employees):
        ev = random_event(rng, i, prefix + "A", fault_rate=0.15)
        day1.append(ev)
        if ev.get("kind") == "STATUS" and ev.get("coverage_id") and rng.random() < 0.6:
            d = copy.deepcopy(ev)
            d.update(event_id="%sD%05d" % (prefix, i), kind="DECISION", decision="APPROVED", app_status="COMPLETED",
                     decided_amount=d["elected_amount"], decision_date=_mdy(dt.date(2027, 2, 1)))
            d.pop("status_reason", None)
            day2.append(d)
    return day1, day2
