# The LDEx standards: what the release packages say, and what we found in them

Written 2026-10-29 from the four LDEx release packages the user supplied. This file is our own
summary and our own measurements. It quotes element and code names, which are facts about the
standard, but it reproduces none of LIMRA's files. The packages stay out of git; see "License" below.

| Package | Version | Schema root and namespace |
|---|---|---|
| Benefits Enrollment Management (BEM) | **2.0.2024.09.13** | `Transmission`, `https://ldex.limra.com/schemas/LDExBEM` |
| BEM | 1.3.2026.08.19 | `Transmission`, `https://ldex.limra.com/xsd/1.0/LDExBEM` |
| Benefits Configuration Management (BCM) | 1.0.2025.08.18 | `Transmission`, `https://ldex.limra.com/schemas/LDExBCM` |
| Evidence of Insurability Status (EOIS) | 1.1.2022.12.31 | `Transmission`, `https://ldex.limra.com/xsd/1.0/LDExEOIS` |
| Response (RSP), in each package | 2.0.2024.09.13 / 1.3.x | `TransmissionResponse`, `.../schemas/LDExRSP` or `.../xsd/1.0/LDExRSP` |

## 1. What LDEx is (corrections to docs/RESEARCH.md)

- **LDEx BEM covers medical too.** The BEM 2.0 companion guide lists Medical, Dental, Vision,
  Pharmacy, Accident, AD&D, Cancer, Critical Illness, Disability (LTD, STD, state, voluntary), EAP,
  FSA/HSA/HRA, Hospital Indemnity, leave (FML, PFL), Life, lifestyle benefits and Wellness. BEM 1.3
  (2026) adds group medical, FSA, HSA and HRA to the 1.x line. RESEARCH.md said LDEx was not a
  healthcare standard. Better: LIMRA is not a healthcare body, but LDEx BEM is a workplace-benefits
  standard that does carry health-plan enrollment.
- **HIPAA is in scope by LIMRA's own account.** The companion guide states that adopters are likely
  to handle PHI under 45 CFR Parts 160–164, plus GLBA, NYDFS 500 and CCPA. It lists the safeguards it
  expects (section 3.1).
- **Two lines are maintained.** 2.0 (2024) is a major release, not backward compatible with 1.x. 1.3
  (2026-08-19) is newer by date and keeps the 1.x namespace. 2.0 removed deprecated elements, added
  wrapper-free JSON/YAML for real-time submission, and ships OpenAPI 3.1 endpoints (POST and GET).
  1.3 ships Swagger 2.0 and OpenAPI 3.0 files. This settles the 3.0 vs 3.1 conflict RESEARCH.md
  recorded: both exist, one per line.
- **Model-driven.** The XSD is generated from LIMRA's UML object model; JSON, YAML and the
  `.instance` examples are generated from the XSD. "Any modifications to the LDEx Standards is
  explicitly prohibited and is considered non-conformance."

## 2. Structure of BEM 2.0

`Transmission` → `Carrier[]`, `Employer[]` (→ `CarrierMasterAgreementNumber[]`, `Employee[]`) and an
optional closing `Audit` of record counts. Within `Employee`:

| Element | Holds |
|---|---|
| `EmployeeName`, `EmployeeGenderCode`, `EmployeeBirthDate`, `EmployeeMailingAddress` (required), `EmploymentInformation` | demographics and employment |
| `Event[]` (`EventTypeCode` Coverage, Demographic or Employment; `EventTypeReasonCode`, 51 values) | why this record is being sent |
| `Dependent[]`, `OtherParty[]`, `BeneficiaryGroup[]` | people and beneficiaries |
| `Coverage[]` | one enrollment: `ProductTypeCode`, `BenefitPlanIdentifier`, dates, `CoverageTierCode`, `BenefitAmount` (approved), `ElectedCoverage` (requested, for pended elections), `CoverageInsured[]` (at least one), `CoverageQuestionAnswer[]`, riders, `CoverageChange` (prior values), `CoverageEventID[]` |
| `EmployeeForm[]` | signed forms, base64 PDF or image |

- **Cross-references are by ID.** Events link to the people and coverages they affect through
  `EmployeeEventID[]`, `DependentEventID[]` and `CoverageEventID[]`.
- **No coverage-status code.** Pending EOI is shown by `ElectedCoverage/ElectedBenefitAmount`
  exceeding the approved `BenefitAmount`. Underwriting decisions travel in the separate EOIS standard
  (`UnderwritingStatus/UnderwritingDecisionCode` Approved|Closed|Declined).
- **Element form.** Only the root element is namespace-qualified (`elementFormDefault="unqualified"`).
- **Transmission types:** FullFile, ActivesOnly, ChangesOnly. A change file sends the full current
  record of each changed employee. Each termination is reported once.

## 3. The companion guide's rules that matter for a mapper

1. The sender shall pass **all available elements**, including optional and situational ones. A
   receiver must not reject a payload because it contains elements it does not use.
2. Element order carries no meaning (the XSD's `xs:sequence` still fixes order for validity).
3. Never pass empty optional elements.
4. Validate against the schema on both sides. The receiver acknowledges receipt, then reports data
   errors with the LDEx Response standard, using LDEx terminology.
5. REST: semantic HTTP codes (200, 202, 400, 401, 403, 404, 405, 406, 411, 413, 415, 422, 429, 500,
   501, 502, 503). HTTPS only. No secrets in URLs. A method whitelist with 405 for anything else.
   OWASP ASVS. OAuth 2.0 client credentials with signed JWTs as the example.
6. Files: SFTP or HTTPS, CA-issued certificates (at least SHA-256 with RSA), every transmission
   authenticated, PHI files encrypted at rest (FIPS 140-2 AES-256 recommended).
7. The sender keeps logs: timestamp of each transmission, the receiver's confirmation or error, and
   the raw data of each transaction.

**Rule 1 against HIPAA minimum necessary.** LDEx is not a HIPAA-adopted transaction standard, so
45 CFR 164.502(b) still applies to what a business associate discloses. This toolchain reconciles the
two the LDEx way:

- whatever the reader set up is "available": for example, answers to the underwriting questions its
  BCM lists for that plan (`BenefitPlanQuestionID`), sent as `AnswerIndicator`;
- whatever the partner agreement withholds is not sent (the partner sidecar's `Withhold`, for example
  SSN);
- free text and answer detail are never sent.

## 4. BCM: reader specs in LIMRA XML

BCM 1.0 is how a carrier tells a technology partner what a group bought.
`GroupProfile/GroupConfiguration/BenefitPlan[]` carries the following, among other things:

- `BenefitPlanID` and `BenefitPlanType` (the product code list);
- `BenefitPlanAgeLimits` (`MaxChildAge`, `MaxSpouseAge`, issue ages);
- `BenefitPlanTierOption[]`;
- `ProposedInsuredLimits[]/IssueLimits[]/GIAmount` (guaranteed issue);
- `BenefitPlanQuestionID[]`, pointing at `CoverageQuestions[]` (underwriting questions with
  `UnderwritingClass` GI|SI|CGI);
- rate schedules, contribution rules, eligibility and event-change rules.

That is a reader's specification, in the standard's own XML. `usecases/ldex-bem2-vol-ci-dental/readers/*.bcm.xml`
are two such documents. Both validate against LIMRA's BCM 1.0 XSD.

## 5. Test plans and user stories

Each feature ships an xlsx test plan. Test plans give an ID per case, an action, and expected success
or error. User stories give business rules and the list of data elements involved. They are written
from the **receiver's** side: the receiver validates against its own setup and answers success or an
error through RSP. Cases this toolchain covers, as cited in its `testcases.xml`:

| LDEx case | What it checks | Here |
|---|---|---|
| CE.1 #1, CE.2 #1 | New-hire / open-enrollment election with CoverageInsured records | T01–T04, T21 |
| CE.1 #2 | No CoverageEvents → error | `CoverageEventID` linkage in conformance; planted defect `unlinked-event` |
| CE.1 #3, #5 | Plan requires dependents but none are insured | T13 TierDependentMismatch |
| CE.1 #4, CE.3 #10 | Effective date before hire → error | T12 |
| CE.1 #6 / #7 | Pended election with approved (GI) amount; without ElectedCoverage → error | T06, T07, T20; conformance check |
| CE.1 #8 | Plan or GI amount not in the receiver's system → error | T16, T17 |
| CE.2 #4 | Not eligible for the elected coverage | T05/T18 (product), T14/T15 (child age) |
| CE.2 #8 | Election above guaranteed issue without underwriting → error | conformance check |
| CT.1 | Coverage termination | T09 |

## 6. Defects in the release packages (measured with xmllint, libxml 2.9.14)

| Package | Samples valid against their own schema | What is wrong |
|---|---|---|
| BEM 2.0.2024.09.13 | **0 of 55** BEM; 0 of 14 RSP | All 55 samples are in the **1.x namespace**. After repairing namespace and typos, 34/55 validate against **1.3** but only 7/55 against 2.0: they are 1.x content. Per file: a stray `">` after the root tag (49), the XML Schema instance namespace written `http://www.w3.org/2024/XMLSchema-instance` (19), CountryCode `USA` where the list is ISO alpha-2 (21), 1.x-only `WorkHoursQuantity`/`WorkHoursFrequencyCode` (40). All 14 RSP samples are 1.x and lack 2.0's required `SourceTransmissionGUID`. |
| BEM 1.3.2026.08.19 | **0 of 55** BEM; 14 of 14 RSP | The reverse: 1.3 content stamped with the **2.0 namespace** in all 55, `schemaLocation` naming `LDExBEM_1.3.2024.11.15.xsd` (54). `ProductionProductionCode` for `TestProductionCode` (55), stray `">` (48), bad XSI namespace (19). After mechanical repair, 47/55 validate against 1.3; the rest have bad atomic values or invalid base64 PDFs. A Word lock file (`~$ExBEMCompanionGuide_1.3.2024.11.15.docx`) is in the package. |
| BCM 1.0.2025.08.18 | **5 of 5** | Clean. |
| EOIS 1.1.2022.12.31 | **5 of 13** EI samples; 14 of 14 response samples | Seven use `DependentIdentifier`, which the schema does not define; one file is truncated mid-tag. (Corrected: an earlier version of this file said 4 of 13. `EI-3.1-…-Response.xml` is an RSP 1.3 document and is valid against the RSP schema shipped with EOIS.) |
| Reference instances (`5. Schemas/*.xml`) | **all valid** | The machine-generated instances are the only clean BEM 2.0 examples in the bundle. |

What this means in practice:

- **Do not develop against the BEM samples.** LIMRA's own BCM sample says the same: "DO NOT develop
  your system logic using this file."
- **Build from the XSD and validate everything.** This toolchain builds every payload from the XSD and
  validates each one with xmllint.
- **F12 depends on these defects.** Falsifier F12 requires the schema gate to accept LIMRA's 2.0
  reference instances and reject all 69 defective 2.0-package samples. A lookalike schema could not
  pass both halves.
- **Worth reporting.** These defects are worth sending to LIMRA through the channel the companion
  guide gives for "ambiguities, inconsistencies, inaccuracies".

## 7. EOI Status (EOIS 1.1) and RSP 1.3

EOIS is the carrier-to-administrator return path:

- **What it carries.** `Transmission` → `Employer[]` (`EmployerPartyID`, `MasterAgreementNumber`) →
  `Employee[]` → `Dependent[]` and `Coverage[]`. Each coverage carries `BenefitAmount` (in force),
  `ElectedCoverage` (the request) and `UnderwritingStatus`.
- **`UnderwritingStatus`.** `UnderwritingDecisionCode` is Approved, Declined or Closed, with a
  `ClosedByCarrier` or `ClosedByWithdrawal` reason. It also carries the approved and total amounts,
  `ApplicationStatusCode` (NotStarted, NotSubmitted, Pending, Completed) with its reason, and
  `EvidenceChannelCode`.
- **Transmission type.** `TransmissionTypeCode` allows `ChangesOnly` only.
- **Test plans.** EI-1.1 to 1.4 cover decisions (full, partial, decline, closed). EI-2.1 to 2.4 cover
  status pushes. EI-3.1 to 3.5 cover status requests. Each lists error cases: no or invalid
  `EmployerPartyID` (#5), no `EmployeePartyID` or SSN (#6), no `CoverageID` (#7), and for decisions
  `ElectedBenefitAmount` equal to `BenefitAmount` (#8: nothing was pended).
- **The RSP 1.3 shipped with EOIS code-lists the remark.** `EntityCode` draws on 45 LDEx entities and
  `MessageTypeCode` on 50 business error categories, for example `SSNorEmployeeIdentifierRequired`,
  `UnknownCoverageOrApplicant`, `InvalidBenefitAmount`, `MissingUnderwritingDecisionCode` and
  `CoverageExceedsGILimit`. RSP 2.0 left both as free strings. The EOIS use case uses the 1.3 code
  lists, so its rejections speak LIMRA's own error vocabulary.

## 8. License

The Grant of License, identical in all four packages apart from dates, says:

- **Use is free** (non-exclusive) "for the sole purpose of implementing industry-compliant,
  integration solutions".
- **No resale or further distribution.** "any resale or further distribution of the LDEx Standard,
  constitutes a material breach".
- **No modification.** "You agree not to change, modify or otherwise alter the LDEx Standard."
- **Disputes** go to arbitration in Windsor, Connecticut.

Hence:

- `vendor/` is git-ignored, and `scripts/ldex_vendor.py` unpacks the packages locally;
- schemas are loaded read-only and never patched; repairs above were made on temporary copies only,
  to measure;
- nothing in `proofs/` is a LIMRA file. Payloads there are this toolchain's own output.

Whether pushing the packages to a private company repository counts as "further distribution" is a
question for whoever accepted the license. This repo takes the conservative reading.
