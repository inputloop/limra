"""The reference mapper: the use case's rules, written out by hand.

The oracle labels training examples.  It is not trusted blindly: the hand-written test cases
check it (`ldexforge check-oracle`), and no student is ever compared with the oracle alone.
"""
import datetime as dt


def mdy(s):
    """MM/DD/YYYY -> date, or None."""
    if not s:
        return None
    m, d, y = s.split("/")
    return dt.date(int(y), int(m), int(d))


def iso(s):
    d = mdy(s)
    return d.isoformat() if d else None


def age_on(birth, when):
    return when.year - birth.year - ((when.month, when.day) < (birth.month, birth.day))


def reject_reason(uc, reader, ev):
    if any(not ev.get(k) for k in uc.required):
        return "MissingRequired"
    product = uc.codemaps["product"].get(ev.get("product"))
    if product not in reader.products:
        return "UnsupportedProduct"
    if ev.get("plan") not in reader.products[product]["plans"]:
        return "UnknownPlan"
    if ev.get("hire_date") and mdy(ev["eff"]) < mdy(ev["hire_date"]):
        return "EffectiveBeforeHire"
    deps = ev.get("dependents") or []
    sp = sum(1 for d in deps if d.get("rel") == "SP")
    ch = sum(1 for d in deps if d.get("rel") == "CH")
    tier = ev.get("tier")
    ok = {"EE": sp == 0 and ch == 0, "ES": sp == 1 and ch == 0,
          "EC": sp == 0 and ch >= 1, "FAM": sp == 1 and ch >= 1}.get(tier, False)
    if not ok:
        return "TierDependentMismatch"
    eff = mdy(ev["eff"])
    for d in deps:
        if d.get("rel") == "CH" and d.get("dob") and age_on(mdy(d["dob"]), eff) >= reader.child_age_limit:
            return "DependentOverAge"
    return None


def map_event(uc, reader, ev):
    """Source event -> record (BenefitsEnrollment or MappingException)."""
    reason = reject_reason(uc, reader, ev)
    if reason:
        return {"root": "MappingException",
                "fields": {"TransactionID": ev["event_id"], "ReasonCode": reason}, "groups": {}}
    cm = uc.codemaps
    product = cm["product"][ev["product"]]
    pinfo = reader.products[product]
    permitted = set(reader.permitted_optional)
    f = {
        "Header/TransmissionID": ev["event_id"],
        "Header/CreationDateTime": ev["received_at"],
        "Header/SenderID": uc.sender["id"],
        "Header/ReceiverID": reader.id,
        "Header/UseCaseID": uc.id,
        "Header/TestIndicator": "true",
        "Transaction/TransactionID": ev["event_id"],
        "Transaction/TransactionTypeCode": cm["event"][ev["event"]],
        "Transaction/Employer/GroupNumber": ev["group"],
        "Transaction/Member/MemberID": ev["emp_id"],
        "Transaction/Member/Person/FirstName": ev["first"],
        "Transaction/Member/Person/LastName": ev["last"],
        "Transaction/Member/Person/BirthDate": iso(ev["dob"]),
        "Transaction/Member/Person/GenderCode": cm["sex"][ev["sex"]],
        "Transaction/Member/HireDate": iso(ev["hire_date"]),
        "Transaction/Coverage/ProductTypeCode": product,
        "Transaction/Coverage/PlanID": pinfo["plans"][ev["plan"]],
        "Transaction/Coverage/CoverageTierCode": cm["tier"][ev["tier"]],
        "Transaction/Coverage/EffectiveDate": iso(ev["eff"]),
    }
    if ev.get("ssn") and "Transaction/Member/Person/SSN" in permitted:
        f["Transaction/Member/Person/SSN"] = ev["ssn"]
    amount = ev.get("amount")
    if ev["event"] == "TERM":
        status = "Terminated"
    elif amount is not None and pinfo["gi"] is not None and amount > pinfo["gi"]:
        status = "PendingEOI"
    else:
        status = "Active"
    f["Transaction/Coverage/CoverageStatusCode"] = status
    if amount is not None:
        if "Transaction/Coverage/ElectedAmount" in permitted:
            f["Transaction/Coverage/ElectedAmount"] = str(amount)
        if "Transaction/Coverage/ApprovedAmount" in permitted:
            f["Transaction/Coverage/ApprovedAmount"] = str(
                min(amount, pinfo["gi"]) if pinfo["gi"] is not None else amount)
    if ev.get("term") and "Transaction/Coverage/TerminationDate" in permitted:
        f["Transaction/Coverage/TerminationDate"] = iso(ev["term"])
    groups = {}
    gpath = "Transaction/Coverage/CoveredPerson[]"
    if ev["event"] != "TERM" and gpath in permitted:
        items = []
        for d in ev.get("dependents") or []:
            items.append({"RelationshipCode": cm["rel"][d["rel"]],
                          "Person/FirstName": d["first"], "Person/LastName": d["last"],
                          "Person/BirthDate": iso(d["dob"]), "Person/GenderCode": cm["sex"][d["sex"]]})
        if items:
            groups[gpath] = items
    return {"root": "BenefitsEnrollment", "fields": f, "groups": groups}
