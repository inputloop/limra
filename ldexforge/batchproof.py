"""Proof that batch files are right: build a period of enrollment activity with a trained student,
fold it into LDEx files, and try to break every claim the batch layer makes.

    B1  the student's batch file equals the oracle's, byte for byte
    B2  every file validates against the schema and passes whole-file integrity (Audit counts,
        unique IDs, CoverageEventID and InsuredPartyID references; CE.1 #2, #9)
    B3  lossless: every accepted coverage can be extracted back and matches its per-event record
    B4  a later record for the same CoverageID replaces the earlier one
    B5  the partner's maxEmployees splits the file; the parts validate and hold every employee once
    B6  rejected events become one valid LDEx Response with one detail per rejection
    B7  snapshots: ActivesOnly carries no terminations; FullFile reports each termination once
    B8  a planted break in a valid file (an Audit count, a dangling CoverageEventID) is caught
"""
import json
import os

from . import batch, forge, xmlio


def prove_batch(uc, reader, student, out_dir, n_employees=120, seed=5150):
    os.makedirs(out_dir, exist_ok=True)
    day1, day2 = uc.plugin.batch_events(seed, n_employees)
    res, notes = {}, {}

    def mapped(events, use_student):
        recs = [forge.predict(uc, student, e) if use_student else forge.map_event(uc, reader, e) for e in events]
        acc = [r for r in recs if r["root"] == uc.profile.accept_root]
        rej = [r for r in recs if r["root"] == uc.profile.reject_root]
        return acc, rej

    s_acc, s_rej = mapped(day1, True)
    o_acc, o_rej = mapped(day1, False)
    created = "2026-12-15T00:00:00Z"
    s_files = batch.assemble(uc, s_acc, "ChangesOnly", created=created)
    o_files = batch.assemble(uc, o_acc, "ChangesOnly", created=created)
    res["B1-student-batch-equals-oracle-batch"] = s_files == o_files
    problems = [p for f in s_files for p in batch.check_file(uc, reader, f)]
    res["B2-schema-and-integrity"] = not problems
    notes["B2"] = problems[:5]

    whole = s_files[0]
    lossless = True
    for r in o_acc:
        cid = r["fields"][uc.batch.attrs["coverageId"]]
        got = batch.extract(uc, whole, cid)
        if uc.plugin.coverage_view(uc, got) != uc.plugin.coverage_view(uc, r):
            lossless = False
            notes["B3"] = "coverage %s differs after extraction" % cid
            break
    res["B3-lossless-round-trip"] = lossless

    # day 2: terminations reuse day-1 CoverageIDs; folded together, the later record must win
    t_acc, _ = mapped(day2, True)
    both = batch.assemble(uc, s_acc + t_acc, "ChangesOnly", created=created)[0]
    replaced = True
    for r in t_acc:
        cid = r["fields"][uc.batch.attrs["coverageId"]]
        got = batch.extract(uc, both, cid)
        if uc.plugin.coverage_view(uc, got) != uc.plugin.coverage_view(uc, r):
            replaced = False
    res["B4-later-record-replaces-earlier"] = bool(t_acc) and replaced and not batch.check_file(uc, reader, both)
    notes["B4"] = "%d later records folded over day-1 coverages with the same CoverageID" % len(t_acc)

    whole_ids = [e.findtext("EmployeePartyID") for er in batch._parse(uc.model, whole)[0].findall("Employer")
                 for e in er.findall("Employee")]
    limit = reader.max_employees or 10
    # under the partner's limit there must be one file; the split itself is exercised at a limit
    # that forces at least three files, so the check has teeth whatever the batch size
    n = limit if len(whole_ids) > limit else max(1, (len(whole_ids) + 2) // 3)
    under = batch.assemble(uc, s_acc, "ChangesOnly", created=created, max_employees=limit)
    parts = batch.assemble(uc, s_acc, "ChangesOnly", created=created, max_employees=n)
    counts, ids = [], []
    for f in parts:
        top = batch._parse(uc.model, f)[0]
        es = [e.findtext("EmployeePartyID") for er in top.findall("Employer") for e in er.findall("Employee")]
        counts.append(len(es))
        ids += es
    res["B5-split-by-partner-limit"] = (
        (len(under) == 1) == (len(whole_ids) <= limit) and len(parts) > 1 and max(counts) <= n
        and sorted(ids) == sorted(whole_ids) and not any(batch.check_file(uc, reader, f) for f in parts + under))
    notes["B5"] = "partner maxEmployees %d: %d file(s) for %d employees; split at %d: %d files of %s" % (
        limit, len(under), len(whole_ids), n, len(parts), counts)

    guid = batch._parse(uc.model, whole)[0].findtext(uc.batch.header["guid"])
    rsp, status, total = batch.response(uc, s_rej, guid, len(s_acc), created)
    rsp_ok = not forge.gates.schema(uc, rsp, uc.profile.reject_root)
    details = len(batch._parse(uc.model, rsp)[0].findall("TransactionDetail"))
    res["B6-one-response-for-the-batch"] = rsp_ok and details == len(s_rej) and status == ("Partial" if s_rej else "Success")
    notes["B6"] = "%d rejected of %d events, status %s" % (len(s_rej), total, status)

    if "termination" not in uc.batch.attrs:          # the standard has no snapshot transmission types
        notes["B7"] = "not applicable: this standard's TransmissionTypeCode allows ChangesOnly only"
        return _finish(uc, reader, out_dir, res, notes, day1, day2, s_acc, s_rej, whole, created)
    book = batch.EnrollmentBook(uc)
    book.apply(s_acc)
    book.apply(t_acc)
    actives = batch.assemble(uc, book.snapshot("ActivesOnly"), "ActivesOnly", created=created)
    full1 = batch.assemble(uc, book.snapshot("FullFile"), "FullFile", created=created)
    full2 = batch.assemble(uc, book.snapshot("FullFile"), "FullFile", created=created)
    term = "<%s>" % uc.batch.attrs["termination"].rsplit("/", 1)[-1]
    snaps_valid = not any(batch.check_file(uc, reader, f) for f in actives + full1 + full2)
    res["B7-snapshots-report-terminations-once"] = (
        snaps_valid and not any(term in f for f in actives) and
        (not t_acc or any(term in f for f in full1)) and not any(term in f for f in full2))
    notes["B7"] = "ActivesOnly %d file(s); first FullFile carries %d termination(s); second carries %d" % (
        len(actives), sum(f.count(term) for f in full1), sum(f.count(term) for f in full2))

    return _finish(uc, reader, out_dir, res, notes, day1, day2, s_acc, s_rej, whole, created)


def _finish(uc, reader, out_dir, res, notes, day1, day2, s_acc, s_rej, whole, created):
    broken_audit = whole.replace("<EmployeeRecordQuantity>", "<EmployeeRecordQuantity>9", 1)
    broken_ref = whole.replace("<InsuredPartyID>", "<InsuredPartyID>X", 1)
    res["B8-planted-file-defects-caught"] = bool(batch.check_file(uc, reader, broken_audit)) and \
        bool(batch.check_file(uc, reader, broken_ref))

    small = batch.assemble(uc, s_acc[:12], "ChangesOnly", created=created)[0]
    with open(os.path.join(out_dir, "sample-batch.xml"), "w", encoding="utf-8") as f:
        f.write(small)
    small_rej = batch.response(uc, s_rej[:3], batch._parse(uc.model, small)[0].findtext("TransmissionGUID"),
                               12, created)[0]
    with open(os.path.join(out_dir, "sample-batch-response.xml"), "w", encoding="utf-8") as f:
        f.write(small_rej)
    summary = {"use_case": uc.id, "reader": reader.id, "events_day1": len(day1), "events_day2": len(day2),
               "accepted": len(s_acc), "rejected": len(s_rej), "file_bytes": len(whole),
               "checks": res, "notes": notes, "verdict": "PASS" if all(res.values()) else "FAIL"}
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    return summary
