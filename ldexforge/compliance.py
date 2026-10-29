"""HIPAA preflight: does each reader's spec and the runtime declare the safeguards the rules expect?

This is a configuration check, not legal advice and not a certification.  It turns the
safeguards listed in docs/COMPLIANCE.md into lines a build can fail on.  Where the January 2025
Security Rule proposal (not final as of this writing) would harden a requirement, the stricter
reading is applied, so a spec that passes here passes under either.
"""


def audit(uc, dreamreader_host="127.0.0.1", api_key_set=False):
    out = []

    def check(ok, what, cite, level="FAIL"):
        out.append("%s %s [%s]" % ("PASS" if ok else level, what, cite))

    check(uc.sender.get("hipaaRole") in ("BusinessAssociate", "CoveredEntity"),
          "sender %s declares its HIPAA role" % uc.sender.get("id"), "45 CFR 160.103")
    check(bool(uc.prohibited), "use case names PHI-only source fields that may never be sent",
          "45 CFR 164.502(b), 164.514(d)")
    for r in uc.readers:
        h, t, ret = r.hipaa, r.transport, r.retention
        if h.get("coveredEntity") == "true" or h.get("entityType") == "BusinessAssociate":
            check(bool(h.get("baaRef")), "%s: business associate agreement on file" % r.id,
                  "45 CFR 164.502(e), 164.504(e), 164.314(a)")
        check(h.get("minimumNecessary") == "true", "%s: minimum necessary applied" % r.id, "45 CFR 164.502(b)")
        try:
            tls = float(t.get("tlsMin", "0"))
        except ValueError:
            tls = 0
        check(tls >= 1.2, "%s: transmission encrypted, TLS >= 1.2" % r.id, "45 CFR 164.312(e)(1); NIST SP 800-52r2")
        check(bool(t.get("encryptionAtRest")), "%s: encryption at rest" % r.id,
              "45 CFR 164.312(a)(2)(iv); required, not addressable, in the 2025 NPRM")
        check(t.get("mfa") == "true", "%s: multi-factor authentication" % r.id, "2025 NPRM proposed 164.312(f)")
        check(t.get("auditLog") == "true", "%s: audit controls" % r.id, "45 CFR 164.312(b)")
        check(bool(ret.get("days")) and bool(ret.get("disposal")), "%s: retention and disposal" % r.id,
              "45 CFR 164.310(d)(2)(i)")
        out.append("INFO %s: if a covered entity asks for HIPAA X12 834 enrollment instead, the health plan must "
                   "support it (45 CFR 162.925); LDEx runs by trading-partner agreement" % r.id)
    loop = dreamreader_host in ("127.0.0.1", "localhost", "::1")
    check(loop or api_key_set, "DreamReader bound to loopback, or an API key is set (%s)" % dreamreader_host,
          "45 CFR 164.312(a)(1), (d)")
    out.append("INFO training data is synthetic only (falsifier F5); weights trained on real PHI would be ePHI "
               "themselves and need the same safeguards")
    return out
