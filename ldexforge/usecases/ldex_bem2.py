"""Plugin for usecases/ldex-bem2-vol-ci-dental: the official LIMRA LDEx standards.

  * output: LDEx Benefits Enrollment Management 2.0 (Transmission), one employee and one
    coverage per source event;
  * rejection: LDEx Response 2.0 (TransmissionResponse, status Failure, one remark that names
    the entity and field in LDEx terms, as the BEM companion guide asks of error reports);
  * reader specs: LDEx Benefits Configuration Management 1.0 (the carrier's group setup), plus a
    partner-terms sidecar for what LIMRA leaves to the Partner Integration and Implementation
    Coding supplements (BAA, transport, plan crosswalk, withheld elements).

The schemas come from LDEX_HOME (scripts/ldex_vendor.py); nothing licensed is in this repo.
"""
import copy
import datetime as dt
import os
import random
import xml.etree.ElementTree as ET

from ..oracle import age_on, iso, mdy
from ..synth import FIRST, HEALTH_NOTES, LAST, _child_dob, _date, _mdy, _shift_years, _ssn

E = "Employer[]/Employee[]/"
C = E + "Coverage[]/"
R = "TransactionDetail[]/TransactionRemark[]/"
G_DEP, G_INS, G_QA = E + "Dependent[]", C + "CoverageInsured[]", C + "CoverageQuestionAnswer[]"

# reason -> (EntityCode, FieldName, MessageTypeCode); MissingRequired picks its field below
REMARK = {"UnsupportedProduct": ("Coverage", "ProductTypeCode", "Invalid"),
          "UnknownPlan": ("Coverage", "BenefitPlanIdentifier", "Invalid"),
          "EffectiveBeforeHire": ("Coverage", "CoverageEffectiveDate", "Invalid"),
          "TierDependentMismatch": ("Coverage", "CoverageTierCode", "Invalid"),
          "DependentOverAge": ("Dependent", "DependentBirthDate", "Invalid")}
MISSING = [("emp_id", "Employee", "EmployeePartyID"), ("first", "Employee", "FirstName"),
           ("last", "Employee", "LastName"), ("dob", "Employee", "EmployeeBirthDate"),
           ("eff", "Coverage", "CoverageEffectiveDate")]


# ---------------------------------------------------------------- readers (BCM + partner terms)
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
        self.bcm_path = os.path.join(os.path.dirname(partner_path), p.get("bcm"))
        self.hipaa = dict(p.find("Hipaa").attrib)
        self.transport = dict(p.find("Transport").attrib)
        self.retention = dict(p.find("Retention").attrib)
        self.crosswalk = {x.get("sourceCode"): x.get("benefitPlanID") for x in p.findall("PlanCrosswalk/Plan")}
        self.withhold = [x.text.strip() for x in p.findall("Withhold/Path")]
        b = p.find("Batch")
        self.max_employees = int(b.get("maxEmployees")) if b is not None else None
        b = _strip(ET.parse(self.bcm_path).getroot())
        gp = b.find("GroupProfile")
        self.carrier_id = gp.findtext("Carrier/CarrierID")
        self.name = self.carrier_name = gp.findtext("Carrier/CarrierName")
        cma = gp.find("CarrierMasterAgreementNumber")
        self.cma_id = cma.findtext("AgreementNumberID")
        self.master_agreement = cma.findtext("MasterAgreementNumber")
        self.employer_id = gp.findtext("Employer/EmployerPartyID")
        self.employer_name = gp.findtext("Employer/EmployerName")
        self.plans = {}
        for bp in gp.findall("GroupConfiguration/BenefitPlan"):
            gi = bp.findtext("ProposedInsuredLimits/IssueLimits/GIAmount")
            mca = bp.findtext("BenefitPlanAgeLimits/MaxChildAge")
            self.plans[bp.findtext("BenefitPlanID")] = {
                "type": bp.findtext("BenefitPlanType"), "identifier": bp.findtext("BenefitPlanIdentifier"),
                "gi": int(float(gi)) if gi else None, "max_child_age": int(mca) if mca else None,
                "tiers": [t.text for t in bp.findall("BenefitPlanTierOption")],
                "questions": [q.text for q in bp.findall("BenefitPlanQuestionID")]}
        self.questions = {q.findtext("CoverageQuestionID"): q.findtext("CoverageQuestion")
                          for q in gp.findall("GroupConfiguration/CoverageQuestions")}
        self.products = sorted({p["type"] for p in self.plans.values()})

    def plan_for(self, source_plan):
        pid = self.crosswalk.get(source_plan)
        return pid, self.plans.get(pid)


load_reader = Reader


# ---------------------------------------------------------------- the oracle
def reject_reason(uc, reader, ev):
    if any(not ev.get(k) for k in uc.required):
        return "MissingRequired"
    product = uc.codemaps["product"].get(ev.get("product"))
    if product not in reader.products:
        return "UnsupportedProduct"
    pid, plan = reader.plan_for(ev.get("plan"))
    if plan is None or plan["type"] != product:
        return "UnknownPlan"
    if ev.get("hire_date") and mdy(ev["eff"]) < mdy(ev["hire_date"]):
        return "EffectiveBeforeHire"
    deps = ev.get("dependents") or []
    sp = sum(1 for d in deps if d.get("rel") == "SP")
    ch = sum(1 for d in deps if d.get("rel") == "CH")
    ok = {"EE": sp == 0 and ch == 0, "ES": sp == 1 and ch == 0,
          "EC": sp == 0 and ch >= 1, "FAM": sp == 1 and ch >= 1}.get(ev.get("tier"), False)
    if not ok or uc.codemaps["tier"].get(ev.get("tier")) not in plan["tiers"]:
        return "TierDependentMismatch"
    eff = mdy(ev["eff"])
    if plan["max_child_age"] is not None:
        for d in deps:
            if d.get("rel") == "CH" and d.get("dob") and age_on(mdy(d["dob"]), eff) > plan["max_child_age"]:
                return "DependentOverAge"
    return None


def _rsp(uc, ev, reason):
    if reason == "MissingRequired":
        _, entity, field = next(m for m in MISSING if not ev.get(m[0]))
        kind = "Missing"
    else:
        entity, field, kind = REMARK[reason]
    return {"root": uc.profile.reject_root, "groups": {}, "fields": {
        "TransmissionGUID": "RSP-" + ev["event_id"],
        "SourceTransmissionGUID": ev["event_id"],
        "TransmissionStatusCode": "Failure",
        "CreationDateTime": ev["received_at"],
        "TransactionDetail[]/ReferenceElement": "CoverageID",
        "TransactionDetail[]/ReferenceElementID": ev["coverage_id"],
        R + "EntityCode": entity,
        R + "EntityReferenceValue": ev["coverage_id"],
        R + "FieldName": field,
        R + "RemarkStatusCode": "Error",
        R + "MessageTypeCode": kind,
        R + "MessageText": reason}}


def map_event(uc, reader, ev):
    reason = reject_reason(uc, reader, ev)
    if reason:
        return _rsp(uc, ev, reason)
    cm = uc.codemaps
    pid, plan = reader.plan_for(ev["plan"])
    amount = ev.get("amount")
    f = {
        "TransmissionGUID": ev["event_id"],
        "SenderName": uc.sender["name"],
        "SenderPlatformName": uc.sender["platform"],
        "ReceiverName": reader.carrier_name,
        "CreationDateTime": ev["received_at"],
        "TestProductionCode": "Test",
        "TransmissionTypeCode": "ChangesOnly",
        "SchemaVersionIdentifier": uc.model.schema_of(uc.profile.accept_root).version,
        "Carrier[]/CarrierID": reader.carrier_id,
        "Carrier[]/CarrierName": reader.carrier_name,
        "Employer[]/EmployerPartyID": reader.employer_id,
        "Employer[]/CarrierMasterAgreementNumber[]/CarrierMasterAgreementNumberID": reader.cma_id,
        "Employer[]/CarrierMasterAgreementNumber[]/MasterAgreementNumber": reader.master_agreement,
        "Employer[]/CarrierMasterAgreementNumber[]/CarrierID": reader.carrier_id,
        "Employer[]/EmployerName": reader.employer_name,
        E + "EmployeePartyID": ev["emp_id"],
        E + "EmployeeName/FirstName": ev["first"],
        E + "EmployeeName/LastName": ev["last"],
        E + "EmployeeGenderCode": cm["sex"][ev["sex"]],
        E + "EmployeeBirthDate": iso(ev["dob"]),
        E + "EmployeeMailingAddress/FirstLineAddress": ev["addr1"],
        E + "EmployeeMailingAddress/CityName": ev["city"],
        E + "EmployeeMailingAddress/StateProvinceCode": ev["state"],
        E + "EmployeeMailingAddress/PostalCode": ev["zip"],
        E + "EmploymentInformation/OriginalHireDate": iso(ev["hire_date"]),
        E + "EmploymentInformation/EmploymentTypeCode": cm["emp_type"][ev["emp_type"]],
        E + "EmploymentInformation/EmploymentStatusCode": cm["emp_status"][ev["emp_status"]],
        E + "Event[]/EventID": ev["event_id"],
        E + "Event[]/EventTypeCode": "Coverage",
        E + "Event[]/EventTypeReasonCode": cm["event"][ev["event"]],
        E + "Event[]/EventDate": iso(ev["event_date"]),
        C + "CoverageID": ev["coverage_id"],
        C + "ProductTypeCode": plan["type"],
        C + "BenefitPlanIdentifier": plan["identifier"],
        C + "CoverageEffectiveDate": iso(ev["eff"]),
        C + "CoverageTierCode": cm["tier"][ev["tier"]],
        C + "CarrierID": reader.carrier_id,
        C + "CoverageEventID[]": ev["event_id"],
        "Audit/AuditID": "AUD-" + ev["event_id"],
        "Audit/EmployerRecordQuantity": "1",
        "Audit/EmployeeRecordQuantity": "1",
        "Audit/DependentRecordQuantity": str(len(ev.get("dependents") or [])),
        "Audit/EventRecordQuantity": "1",
        "Audit/CoverageRecordQuantity": "1",
    }
    if ev.get("ssn"):
        f[E + "EmployeeSocialSecurityNumber"] = ev["ssn"]
    if ev.get("term"):
        f[C + "CoverageTerminationDate"] = iso(ev["term"])
    if amount is not None:
        f[C + "BenefitAmount"] = str(min(amount, plan["gi"]) if plan["gi"] is not None else amount)
        if plan["gi"] is not None and amount > plan["gi"]:      # a pended election (LDEx test plan CE.1 #6, #7)
            f[C + "ElectedCoverage/ElectedBenefitAmount"] = str(amount)
    for path in reader.withhold:
        f.pop(path, None)
    groups = {}
    deps = [{"DependentPartyID": d["id"], "DependentName/FirstName": d["first"], "DependentName/LastName": d["last"],
             "DependentRelationshipTypeCode": cm["rel"][d["rel"]], "DependentGenderCode": cm["sex"][d["sex"]],
             "DependentBirthDate": iso(d["dob"])} for d in ev.get("dependents") or []]
    if deps:
        groups[G_DEP] = deps
    ins = []
    for c in ev.get("covered") or []:
        it = {"InsuredPartyID": c["id"], "PrimaryInsuredIndicator": "true" if c["primary"] else "false",
              "InsuredCoverageEffectiveDate": iso(ev["eff"])}
        if ev.get("term"):
            it["InsuredCoverageTerminationDate"] = iso(ev["term"])
        ins.append(it)
    groups[G_INS] = ins
    qa = [{"CoverageQuestionAnswerID": a["id"], "QuestionIdentifier": a["q"],
           "AnswerIndicator": cm["answer"][a["a"]], "AnswerPartyID": ev["emp_id"]}
          for a in ev.get("health_answers") or [] if a["q"] in plan["questions"]]
    if qa:
        groups[G_QA] = qa
    return {"root": uc.profile.accept_root, "fields": f, "groups": groups}


# ---------------------------------------------------------------- gates the plugin owns
def allowed_phi_tokens(uc, reader, ev):
    """What of the health answers this reader may receive: the IDs of the questions it configured
    for the event's plan, and the IDs of the answer records to those questions (never the detail)."""
    _, plan = reader.plan_for(ev.get("plan"))
    if not plan:
        return set()
    qs = set(plan["questions"])
    return qs | {a["id"] for a in ev.get("health_answers") or [] if a.get("q") in qs and a.get("id")}


def conformance(uc, reader, record):
    """Reader scope from its BCM, partner terms, and checks taken from LIMRA's BEM 2.0 test plans."""
    p = []
    if record["root"] != uc.profile.accept_root:
        return p
    f, g = record["fields"], record.get("groups", {})
    if f.get("ReceiverName") != reader.carrier_name or f.get("Carrier[]/CarrierID") != reader.carrier_id:
        p.append("conformance: payload is addressed to %r, not %s" % (f.get("ReceiverName"), reader.carrier_name))
    plan = next((x for x in reader.plans.values() if x["identifier"] == f.get(C + "BenefitPlanIdentifier")), None)
    if plan is None:
        p.append("conformance: plan %r is not in %s's BCM" % (f.get(C + "BenefitPlanIdentifier"), reader.id))
    elif plan["type"] != f.get(C + "ProductTypeCode"):
        p.append("conformance: plan %s is %s, payload says %s" % (plan["identifier"], plan["type"], f.get(C + "ProductTypeCode")))
    for path in reader.withhold:
        if path in f:
            p.append("minimum-necessary: %s is withheld by agreement with %s" % (path, reader.id))
    for qa in g.get(G_QA, []):
        if plan is None or qa.get("QuestionIdentifier") not in plan["questions"]:
            p.append("minimum-necessary: answer to %s, a question %s did not configure for this plan"
                     % (qa.get("QuestionIdentifier"), reader.id))
    if f.get(C + "CoverageEventID[]") != f.get(E + "Event[]/EventID"):
        p.append("conformance: Coverage is not linked to its Event (LDEx test plan CE.1 #2)")
    if plan is not None and plan["gi"] is not None and C + "BenefitAmount" in f:
        if float(f[C + "BenefitAmount"]) > plan["gi"]:
            p.append("conformance: BenefitAmount above guaranteed issue %d without underwriting (CE.2 #8)" % plan["gi"])
        elected = f.get(C + "ElectedCoverage/ElectedBenefitAmount")
        if elected is not None and float(elected) <= float(f[C + "BenefitAmount"]):
            p.append("conformance: ElectedCoverage present but nothing is pended (CE.1 #7)")
    if not any(i.get("PrimaryInsuredIndicator") == "true" for i in g.get(G_INS, [])):
        p.append("conformance: no primary CoverageInsured (CE.1 #9)")
    return p


def planted(uc, reader):
    ev = next(t for t in uc.tests if t.id == "T08").event
    good = map_event(uc, reader, ev)
    out = []

    def bad(name, fn):
        r = copy.deepcopy(good)
        fn(r)
        out.append((name, r))
    bad("phi-in-name", lambda r: r["fields"].__setitem__(E + "EmployeeName/LastName", ev["last"] + " " + ev["notes"]))
    bad("unconfigured-question", lambda r: r["groups"].setdefault(G_QA, []).append(
        {"CoverageQuestionAnswerID": "QA-X", "QuestionIdentifier": "HQ-STROKE", "AnswerIndicator": "true",
         "AnswerPartyID": ev["emp_id"]}))
    if reader.withhold:
        bad("withheld-element", lambda r: r["fields"].__setitem__(reader.withhold[0], "912-34-9999"))
    bad("bad-code", lambda r: r["fields"].__setitem__(C + "CoverageTierCode", "EmployeeAndPets"))
    bad("foreign-plan", lambda r: r["fields"].__setitem__(C + "BenefitPlanIdentifier", "ZZZ-NOT-A-PLAN"))
    bad("unlinked-event", lambda r: r["fields"].pop(C + "CoverageEventID[]"))
    bad("wrong-value", lambda r: r["fields"].__setitem__(E + "EmployeeBirthDate", "1988-02-03"))
    return ev, good, out


def leak_probe(uc):
    return "T08", E + "EmployeeName/FirstName", "notes"


def reader_summary(uc, reader):
    lines = ["Reader %s (%s), carrier ID %s, employer %s %s, master agreement %s/%s:" % (
        reader.id, reader.carrier_name, reader.carrier_id, reader.employer_id, reader.employer_name,
        reader.cma_id, reader.master_agreement)]
    for src, pid in sorted(reader.crosswalk.items()):
        pl = reader.plans[pid]
        lines.append("  plan %s -> %s (%s)%s%s%s" % (
            src, pl["identifier"], pl["type"], "; guaranteed issue %d" % pl["gi"] if pl["gi"] else "",
            "; children covered to age %d" % pl["max_child_age"] if pl["max_child_age"] is not None else "",
            "; underwriting questions %s" % ", ".join(pl["questions"]) if pl["questions"] else ""))
    if reader.withhold:
        lines.append("  withhold: %s" % ", ".join(reader.withhold))
    return lines


# ---------------------------------------------------------------- synthetic events
STREETS = ["Larch Lane", "Quarry Road", "Mill Pond Way", "Orchard Street", "Beacon Hill Road", "Tanner Court"]
CITIES = [("Orbitville", "CT", "06"), ("Quillton", "MA", "01"), ("Fennmoor", "NY", "12")]
PLANS = {"DEN": ["DEN-PPO-HI", "DEN-PPO-LO", "DEN-DHMO"], "CI": ["CI-STD", "CI-PLUS"], "VIS": ["VIS-STD"]}
UNKNOWN_PLANS = {"DEN": ["DEN-INDEMNITY", "DEN-EPO"], "CI": ["CI-ELITE"], "VIS": ["VIS-PLUS"]}
QUESTIONS = ["HQ-CANCER-10Y", "HQ-HEART", "HQ-STROKE", "HQ-DIABETES"]
AMOUNTS = [5000, 10000, 15000, 19999, 20000, 20001, 25000, 30000, 40000, 50000]


def _person(rng, last, dob):
    return {"first": rng.choice(FIRST), "last": last, "dob": _mdy(dob), "sex": rng.choice("FMMFUX")}


def _relink(ev):
    """covered[] follows the employee and dependents (ids may have been redrawn)."""
    ev["covered"] = [{"id": ev.get("emp_id", ""), "primary": True}] + \
        [{"id": d["id"], "primary": False} for d in ev.get("dependents") or []]


def random_event(rng, n, prefix="S", fault_rate=0.3, allow=None):
    allow = allow or {}
    ev_type = rng.choice(allow.get("event", ["NEW"] * 4 + ["OE"] * 2 + ["CHG"] * 2 + ["TERM"] * 2))
    product = rng.choice(allow.get("product", ["DEN"] * 13 + ["CI"] * 6 + ["VIS"]))
    tier = rng.choice(allow.get("tier", ["EE", "ES", "EC", "FAM"]))
    eff = dt.date(rng.choice([2026, 2027]), rng.choice([1, 1, 1, 4, 7, 10]), 1)
    hire = _date(rng, 2000, eff.year - 1)
    last = rng.choice(LAST)
    emp = _person(rng, last, _date(rng, 1960, 2000))
    plan = rng.choice(allow.get("plan", PLANS[product]))
    if not allow and rng.random() < 0.06:
        plan = rng.choice(UNKNOWN_PLANS[product])
    city, state, zip2 = rng.choice(CITIES)
    ev = {"event_id": "%s%05d" % (prefix, n),
          "received_at": "%sT%02d:%02d:00Z" % ((eff - dt.timedelta(days=rng.randint(5, 60))).isoformat(),
                                               rng.randint(0, 23), rng.randint(0, 59)),
          "event": ev_type, "event_date": _mdy(eff - dt.timedelta(days=rng.randint(0, 30))),
          "emp_id": "E%06d" % rng.randint(1, 999999), "first": emp["first"], "last": emp["last"],
          "dob": emp["dob"], "sex": emp["sex"],
          "addr1": "%d %s" % (rng.randint(1, 999), rng.choice(STREETS)), "city": city, "state": state,
          "zip": "%s%03d" % (zip2, rng.randint(0, 999)),
          "hire_date": _mdy(hire), "emp_type": rng.choice("FFFP").replace("F", "FT").replace("P", "PT"),
          "emp_status": "A", "product": product, "plan": plan, "tier": tier, "eff": _mdy(eff),
          "coverage_id": "C%07d" % rng.randint(1, 9999999), "dependents": [], "synthetic": True}
    if rng.random() < 0.9:
        ev["ssn"] = _ssn(rng)
    if product == "CI":
        ev["amount"] = rng.choice(allow.get("amount", AMOUNTS))
        if rng.random() < 0.5:
            ev["health_answers"] = [{"id": "QA%05d" % rng.randint(0, 99999), "q": q, "a": rng.choice("YN")}
                                    for q in rng.sample(QUESTIONS, rng.randint(1, 3))]
    if rng.random() < 0.2:
        ev["notes"] = "employee " + rng.choice(HEALTH_NOTES)
    if tier in ("ES", "FAM"):
        ev["dependents"].append(dict(_person(rng, last, _date(rng, 1960, 2002)), rel="SP"))
    if tier in ("EC", "FAM"):
        for _ in range(rng.randint(1, 3)):
            age = rng.randint(0, 20) if allow else rng.choice(list(range(0, 24)) * 2 + [24, 25, 26, 27, 28])
            ev["dependents"].append(dict(_person(rng, last, _child_dob(rng, eff, age)), rel="CH"))
    for i, d in enumerate(ev["dependents"]):
        d["id"] = "D%06d" % rng.randint(1, 999999)
    if ev_type == "TERM":
        ev["term"] = _mdy(eff + dt.timedelta(days=rng.randint(30, 360)))
    if not allow and rng.random() < fault_rate:
        kind = rng.choice(["missing", "before_hire", "tier", "over_age"])
        if kind == "missing":
            ev[rng.choice(["first", "last", "dob", "emp_id", "eff"])] = ""
        elif kind == "before_hire":
            ev["hire_date"] = _mdy(eff + dt.timedelta(days=rng.randint(1, 200)))
        elif kind == "tier":
            ev["tier"] = rng.choice([t for t in ["EE", "ES", "EC", "FAM"] if t != ev["tier"]])
        else:
            ev["dependents"].append(dict(_person(rng, ev["last"] or "Oakhaven",
                                                 _child_dob(rng, eff, rng.choice([25, 26, 27, 29]))),
                                         rel="CH", id="D%06d" % rng.randint(1, 999999)))
    _relink(ev)
    return ev


def corpus(seed, n, prefix, **kw):
    rng = random.Random(seed)
    return [random_event(rng, i, prefix, **kw) for i in range(n)]


def seed_corpus(seed, n):
    """The deliberately narrow start: new-hire dental elections, employee only, one plan."""
    rng = random.Random(seed)
    allow = {"event": ["NEW"], "product": ["DEN"], "tier": ["EE"], "plan": ["DEN-PPO-HI"]}
    return [random_event(rng, i, "SEED", allow=allow) for i in range(n)]


def variants(ev, n, rng, prefix):
    """Keep what made `ev` interesting (codes, amounts, roles, every date relation); redraw who,
    which IDs, and which year."""
    out = []
    for _ in range(n):
        v = copy.deepcopy(ev)
        k = rng.choice([-2, -1, 1, 2])
        last = rng.choice(LAST)
        v["event_id"] = "%s%05d" % (prefix, rng.randint(0, 99999))
        for key in ("dob", "hire_date", "eff", "term", "event_date"):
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
        v["coverage_id"] = "C%07d" % rng.randint(1, 9999999)
        v["addr1"] = "%d %s" % (rng.randint(1, 999), rng.choice(STREETS))
        for d in v.get("dependents") or []:
            d["first"] = rng.choice(FIRST)
            d["last"] = last
            d["dob"] = _shift_years(d["dob"], k)
            d["id"] = "D%06d" % rng.randint(1, 999999)
        for a in v.get("health_answers") or []:
            a["id"] = "QA%05d" % rng.randint(0, 99999)
            a.pop("detail", None)
        if v.get("notes"):
            v["notes"] = "employee " + rng.choice(HEALTH_NOTES)
        v["synthetic"] = True
        _relink(v)
        out.append(v)
    return out


# ---------------------------------------------------------------- LIMRA's own artifacts (F12)
def reference_artifacts(uc):
    """LIMRA's files the schema gate must agree with: the 2.0 reference instances must validate;
    the samples shipped in the BEM 2.0 package must not (they carry the 1.x namespace, a stray
    character after the root tag, a misdated XML Schema instance namespace, 1.x-only elements and
    three-letter country codes; see docs/LDEX-STANDARD.md)."""
    import glob
    from ..spec import ldex_home
    base = os.path.join(ldex_home(), "LDExBenefitsEnrollmentManagement_2.0.2024.09.13")
    good = [os.path.join(base, "5. Schemas", f) for f in ("LDExBEM_2.0.2024.09.13.xml", "LDExRSP_2.0.2024.09.13.xml")]
    bad = sorted(glob.glob(os.path.join(base, "4. Samples", "**", "*.xml"), recursive=True))
    return good, bad


# ---------------------------------------------------------------- batch files
def batch_integrity(uc, reader, top):
    """Whole-file checks a receiver makes: unique IDs, every CoverageEventID resolves to an Event of
    the same employee (CE.1 #2), every insured is that employee or one of their dependents with one
    primary per coverage (CE.1 #9), and the file is addressed to this reader."""
    p = []
    if top.findtext("ReceiverName") != reader.carrier_name:
        p.append("batch: ReceiverName %r is not %s" % (top.findtext("ReceiverName"), reader.carrier_name))
    covs = set()
    for er in top.findall("Employer"):
        emps = set()
        for e in er.findall("Employee"):
            eid = e.findtext("EmployeePartyID")
            if eid in emps:
                p.append("batch: employee %s appears twice under one employer" % eid)
            emps.add(eid)
            events = [x.findtext("EventID") for x in e.findall("Event")]
            if len(events) != len(set(events)):
                p.append("batch: duplicate EventID for employee %s" % eid)
            deps = [d.findtext("DependentPartyID") for d in e.findall("Dependent")]
            if len(deps) != len(set(deps)):
                p.append("batch: duplicate DependentPartyID for employee %s" % eid)
            people = {eid} | set(deps)
            for c in e.findall("Coverage"):
                cid = c.findtext("CoverageID")
                if cid in covs:
                    p.append("batch: CoverageID %s appears twice" % cid)
                covs.add(cid)
                for ref in c.findall("CoverageEventID"):
                    if ref.text not in events:
                        p.append("batch: coverage %s points at event %s, not in this employee (CE.1 #2)" % (cid, ref.text))
                ins = c.findall("CoverageInsured")
                if sum(1 for i in ins if i.findtext("PrimaryInsuredIndicator") == "true") != 1:
                    p.append("batch: coverage %s does not have exactly one primary insured (CE.1 #9)" % cid)
                for i in ins:
                    if i.findtext("InsuredPartyID") not in people:
                        p.append("batch: coverage %s insures %s, who is not this employee or a dependent"
                                 % (cid, i.findtext("InsuredPartyID")))
    return p


def extract(uc, xml_text, coverage_id):
    """One coverage back out of a batch file, as a per-event record (its employee, its event, all of
    the employee's dependents).  Header fields are the batch's, not the event's."""
    top = ET.fromstring(xml_text.strip().encode("utf-8"))
    for er in list(top.findall("Employer")):
        hit = None
        for e in list(er.findall("Employee")):
            c = next((c for c in e.findall("Coverage") if c.findtext("CoverageID") == coverage_id), None)
            if c is None:
                er.remove(e)
                continue
            ev = c.findtext("CoverageEventID")
            for x in list(e.findall("Coverage")):
                if x is not c:
                    e.remove(x)
            for x in list(e.findall("Event")):
                if x.findtext("EventID") != ev:
                    e.remove(x)
            hit = e
        if hit is None:
            top.remove(er)
    from .. import xmlio
    return xmlio.parse(uc.model, ET.tostring(top, encoding="unicode"), uc.profile.groups)


def coverage_view(uc, rec):
    """The parts of a per-event record a batch must carry unchanged: employee, event, coverage."""
    keep = {k: v for k, v in rec["fields"].items() if k.startswith(E) or k.startswith("Employer[]/")
            or k.startswith("Carrier[]/")}
    groups = {k: v for k, v in rec.get("groups", {}).items() if k != G_DEP}
    return keep, groups


def batch_events(seed, n_employees, prefix="BT"):
    """A period of enrollment activity: many employees, several coverages each, then changes and
    terminations of some of them (same CoverageID: the later record must win in a batch)."""
    rng = random.Random(seed)
    day1, day2 = [], []
    for i in range(n_employees):
        base = random_event(rng, i, prefix + "A", fault_rate=0.15)
        day1.append(base)
        if base.get("emp_id") and rng.random() < 0.5:          # a second product for the same person
            extra = copy.deepcopy(base)
            other = "CI" if base["product"] != "CI" else "DEN"
            extra.update(event_id="%sB%05d" % (prefix, i), product=other, plan=rng.choice(PLANS[other]),
                         coverage_id="C%07d" % rng.randint(1, 9999999))
            extra.pop("amount", None)
            extra.pop("health_answers", None)
            if other == "CI":
                extra["amount"] = rng.choice(AMOUNTS)
            day1.append(extra)
        if base.get("emp_id") and rng.random() < 0.3:          # later: terminate the first coverage
            t = copy.deepcopy(base)
            eff = mdy(t["eff"]) if t.get("eff") else dt.date(2027, 1, 1)
            t.update(event_id="%sT%05d" % (prefix, i), event="TERM",
                     term=_mdy(eff + dt.timedelta(days=rng.randint(30, 300))),
                     event_date=_mdy(eff + dt.timedelta(days=rng.randint(1, 20))))
            day2.append(t)
    return day1, day2


# ---------------------------------------------------------------- LLM prompt context (llmformat-v5)
def prompt_context_full(uc, reader, ev):
    """prompt_context plus the plan's guaranteed-issue amount (llmformat-v7): a v6 student had to
    remember each plan's amount limit, and wrote an elected amount where nothing was pended."""
    out = prompt_context(uc, reader, ev)
    pid, plan = reader.plan_for(ev.get("plan"))
    if plan is not None:
        out[0] += "; guaranteed issue %s" % (plan["gi"] if plan["gi"] is not None else "none")
    return out


def prompt_context(uc, reader, ev):
    """Facts for an LLM student's prompt (llmformat-v5), from the event and the reader's BCM only:
    each dependent's relationship and whole-year age on the effective date, and for the plan the
    event's source code maps to, the child age limit and the health questions it asks.  The student
    still decides everything; a v4 student had to remember each carrier's limits, and mistook a
    spouse's age for a child's in a long list."""
    out = []
    pid, plan = reader.plan_for(ev.get("plan"))
    if plan is not None:
        out.append("#plan %s %s children to age %s; asks %s" % (
            ev.get("plan"), plan["type"], plan["max_child_age"] if plan["max_child_age"] is not None else "any",
            " ".join(plan["questions"]) or "no questions"))
    else:
        out.append("#plan %s not offered by %s" % (ev.get("plan"), reader.id))
    try:
        eff = mdy(ev["eff"])
    except (KeyError, TypeError, ValueError):
        eff = None
    for n, d in enumerate(ev.get("dependents") or [], 1):
        try:
            age = age_on(mdy(d["dob"]), eff) if eff else None
        except (KeyError, TypeError, ValueError):
            age = None
        out.append("#dependents.%d %s %s" % (n, {"SP": "spouse", "CH": "child"}.get(d.get("rel"), d.get("rel")),
                                              "age %d on eff" % age if age is not None else "age unknown"))
    return out


# ---------------------------------------------------------------- LLM decision steps (llmformat-v6)
TIER_NEEDS = {"EE": "spouse 0 child 0", "ES": "spouse 1 child 0", "EC": "spouse 0 child 1+", "FAM": "spouse 1 child 1+"}


def decision_steps(uc, reader, ev, full=False):
    """The checks behind the decision, one line each in the order the rules apply, ending at the
    first that fails, which also names the reject reason
    ("#5 tier FAM needs spouse 1 child 1+ has spouse 1 child 0 mismatch TierDependentMismatch").
    An llmformat-v6 student is trained to write these itself, before its accept/reject line; the
    parser skips them like every note.  They are part of the label (the oracle's own walk through
    its rules, as the decision is), never of the prompt: nothing gives them to the student at
    serving time.  Each line spells out what it compares (what the tier needs against what the
    event has, every child's age against the limit), because a student that wrote only the
    conclusion got the comparison wrong.  For an accepted event the last line lists the health
    questions whose answers go to the carrier.  With full=True (llmformat-v7, which has no other
    notes) the hire check shows both dates and an amount check comes before the answers."""
    out = []

    def step(text, reason=None):
        out.append("#%d %s %s" % (len(out) + 1, text, reason or "ok"))
        return not reason
    missing = [k for k in uc.required if not ev.get(k)]
    if not step("required" + (" missing " + " ".join(missing) if missing else ""), missing and "MissingRequired"):
        return out
    product = uc.codemaps["product"].get(ev.get("product"))
    sold = product in reader.products
    if not step("product %s%s" % (ev.get("product"), "" if sold else " not sold"), not sold and "UnsupportedProduct"):
        return out
    pid, plan = reader.plan_for(ev.get("plan"))
    known = plan is not None and plan["type"] == product
    if not step("plan %s%s" % (ev.get("plan"), "" if known else " unknown"), not known and "UnknownPlan"):
        return out
    early = bool(ev.get("hire_date")) and mdy(ev["eff"]) < mdy(ev["hire_date"])
    if full and ev.get("hire_date"):
        text = "eff %s %s hire %s" % (ev["eff"], "<" if early else ">=", ev["hire_date"])
    else:
        text = "eff %s hire" % ("before" if early else "on or after")
    if not step(text, early and "EffectiveBeforeHire"):
        return out
    deps = ev.get("dependents") or []
    sp = sum(1 for d in deps if d.get("rel") == "SP")
    ch = sum(1 for d in deps if d.get("rel") == "CH")
    tier = ev.get("tier")
    fits = {"EE": sp == 0 and ch == 0, "ES": sp == 1 and ch == 0,
            "EC": sp == 0 and ch >= 1, "FAM": sp == 1 and ch >= 1}.get(tier, False)
    offered = uc.codemaps["tier"].get(tier) in plan["tiers"]
    text = "tier %s needs %s has spouse %d child %d" % (tier, TIER_NEEDS.get(tier, "unknown"), sp, ch)
    if fits and not offered:
        text += " not in plan"
    elif not fits:
        text += " mismatch"
    if not step(text, not (fits and offered) and "TierDependentMismatch"):
        return out
    eff = mdy(ev["eff"])
    ages = [age_on(mdy(d["dob"]), eff) for d in deps if d.get("rel") == "CH" and d.get("dob")]
    limit = plan["max_child_age"]
    if limit is None:
        text, over = "child ages %s no limit" % (" ".join(map(str, ages)) or "none"), False
    else:
        over = any(a > limit for a in ages)
        text = "child ages %s" % (" ".join("%d%s%d" % (a, ">" if a > limit else "<=", limit) for a in ages) or "none")
        if over:
            text += " over"
    if not step(text, over and "DependentOverAge"):
        return out
    if full:
        amount, gi = ev.get("amount"), plan["gi"]
        if amount is None:
            step("amount none")
        elif gi is None:
            step("amount %d no limit" % amount)
        elif amount > gi:
            step("amount %d>%d pended, benefit %d elected %d" % (amount, gi, gi, amount))
        else:
            step("amount %d<=%d in full" % (amount, gi))
    given = ev.get("health_answers") or []
    answers = [a["q"] for a in given]
    keep = [q for q in answers if q in plan["questions"]]
    if full:        # each answer against the plan's questions: one left implicit was copied through.
        # A kept answer also shows its yes or no (it goes to the carrier anyway): with four answers a
        # student wrote a kept one with its neighbour's.  A dropped answer's value is never written.
        step("answers " + (" ".join("%s kept %s" % (a["q"], {"Y": "yes", "N": "no"}.get(a["a"], a["a"]))
                                    if a["q"] in plan["questions"] else "%s dropped" % a["q"]
                                    for a in given) or "none"))
    else:
        step("answers " + (" ".join(keep) or "none"))
    return out


# ---------------------------------------------------------------- focus events (LLM training)
FOCUS_KINDS = ("child_age", "hire", "two_reasons", "health", "tier", "ids")


def _clean(uc, reader, rng, prefix, n, need=None):
    """A fresh event the oracle accepts (and, with `need`, that passes need(ev, plan))."""
    while True:
        ev = random_event(rng, n, prefix, fault_rate=0.0)
        if reject_reason(uc, reader, ev) is None:
            plan = reader.plan_for(ev["plan"])[1]
            if need is None or need(ev, plan):
                return ev, plan


def _add_child(ev, rng, dob):
    ev["tier"] = {"EE": "EC", "ES": "FAM"}.get(ev["tier"], ev["tier"])
    ev["dependents"].append(dict(_person(rng, ev["last"], dob), rel="CH", id="D%06d" % rng.randint(1, 999999)))


def _fault(ev, plan, rng, kind):
    eff = mdy(ev["eff"])
    if kind == "missing":
        ev[rng.choice(["first", "last", "dob", "emp_id", "eff"])] = ""
    elif kind == "unknown_plan":
        ev["plan"] = rng.choice(UNKNOWN_PLANS[ev["product"]])
    elif kind == "before_hire":
        ev["hire_date"] = _mdy(eff + dt.timedelta(days=rng.randint(1, 200)))
    elif kind == "tier":
        ev["tier"] = rng.choice([t for t in ["EE", "ES", "EC", "FAM"] if t != ev["tier"]])
    elif kind == "over_age":
        _add_child(ev, rng, _child_dob(rng, eff, plan["max_child_age"] + rng.randint(1, 4)))


def focus_events(uc, reader, seed, n, prefix):
    """Fresh events built on the cases a model finds rare, for an LLM student's training set (never
    scored; the oracle labels each one):
      child_age    a child whose age on the effective date is the plan's limit or one past it, with
                   a birthday within three days of that date (accept and reject, about evenly);
      hire         an effective date from two days before to two days after the hire date;
      two_reasons  two faults at once, so the reject reason is whichever the rules check first;
      health       critical-illness answers to a mix of questions the plan asks and does not ask
                   (only the asked ones may reach the carrier);
      tier         every mix of spouse and children against a tier that fits it (half) or does not;
      ids          dependents and coverage with hyphenated IDs that share a stem ("D-KM07-2"), which
                   a student trained only on "D123456" cut short or dropped from a list;
    hire dates are drawn days, weeks (often the same month) and months either side of the effective
    date: a student compared 01/01 with 01/29 of the same year wrongly."""
    rng = random.Random(seed)
    kinds = [k for k in FOCUS_KINDS if k != "health" or any(p["questions"] for p in reader.plans.values())]
    out = []
    for i in range(n):
        kind = kinds[i % len(kinds)]
        if kind == "child_age":
            ev, plan = _clean(uc, reader, rng, prefix, i, lambda e, p: p["max_child_age"] is not None)
            eff = mdy(ev["eff"])
            if rng.random() < 0.5:                  # turns one past the limit on or before eff: reject
                age, shift = plan["max_child_age"] + 1, rng.randint(-3, 0)
            elif rng.random() < 0.5:                # turns one past it just after eff: accept
                age, shift = plan["max_child_age"] + 1, rng.randint(1, 3)
            else:                                   # at the limit: accept
                age, shift = plan["max_child_age"], rng.randint(-3, 3)
            bday = eff + dt.timedelta(days=shift)
            try:
                dob = bday.replace(year=bday.year - age)
            except ValueError:                      # 29 February
                dob = (bday - dt.timedelta(days=1)).replace(year=bday.year - age)
            _add_child(ev, rng, dob)
        elif kind == "hire":
            ev, plan = _clean(uc, reader, rng, prefix, i)
            span = rng.choice([(0, 2), (3, 31), (32, 300)])     # days, the same month, months away
            days = rng.choice([-1, 1]) * rng.randint(*span)
            ev["hire_date"] = _mdy(mdy(ev["eff"]) + dt.timedelta(days=days))
        elif kind == "two_reasons":
            ev, plan = _clean(uc, reader, rng, prefix, i, lambda e, p: p["max_child_age"] is not None)
            if rng.random() < 0.4:                  # the pair students confuse: tier is checked first
                pair = ["tier", "over_age"]
            else:
                pair = rng.sample(["unknown_plan", "before_hire", "tier", "over_age"] +
                                  ["missing"] * (rng.random() < 0.2), 2)
            order = ["over_age", "unknown_plan", "before_hire", "tier", "missing"]  # tier after a child is added,
            for k in sorted(pair, key=order.index):                                # a blanked date last
                _fault(ev, plan, rng, k)
        elif kind == "tier":
            ev, plan = _clean(uc, reader, rng, prefix, i)
            eff = mdy(ev["eff"])
            sp, ch = rng.randint(0, 1), rng.choice([0, 0, 1, 2])
            ev["dependents"] = [dict(_person(rng, ev["last"], _date(rng, 1960, 2002)), rel="SP",
                                     id="D%06d" % rng.randint(1, 999999)) for _ in range(sp)]
            ev["dependents"] += [dict(_person(rng, ev["last"], _child_dob(rng, eff, rng.randint(0, 20))), rel="CH",
                                      id="D%06d" % rng.randint(1, 999999)) for _ in range(ch)]
            fits = {(0, False): "EE", (1, False): "ES", (0, True): "EC", (1, True): "FAM"}[(sp, ch > 0)]
            ev["tier"] = fits if rng.random() < 0.5 else rng.choice([t for t in ["EE", "ES", "EC", "FAM"] if t != fits])
        elif kind == "ids":
            ev, plan = _clean(uc, reader, rng, prefix, i, lambda e, p: len(e["dependents"]) >= 2)
            tag = "".join(rng.choice("ABFGJKMNPQRVWXYZ") for _ in range(2)) + "%02d" % rng.randint(0, 99)
            for k, d in enumerate(ev["dependents"], 1):
                d["id"] = "D-%s-%d" % (tag, k)
            ev["coverage_id"] = "CV-" + tag
        else:
            ev, plan = _clean(uc, reader, rng, prefix, i, lambda e, p: bool(p["questions"]))
            ev["health_answers"] = [{"id": "QA%05d" % rng.randint(0, 99999), "q": q, "a": rng.choice("YN")}
                                    for q in rng.sample(QUESTIONS, rng.choice([2, 3, 3, 4, 4, 4]))]
        ev["event_id"] = "%s%05d" % (prefix, i)
        _relink(ev)
        out.append(ev)
    return out
