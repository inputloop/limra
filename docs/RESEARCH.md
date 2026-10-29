# Research: LIMRA, LDEx, HIPAA, and training a compliant local model

Compiled 2026-10-29. Sources are at the end. Where a source could not be reached or sources
disagree, this file says so. It is research notes, not legal advice.

> **Updated 2026-10-29 after reading LIMRA's release packages.** Where the packages contradict this
> file, they win; the corrections are in [`LDEX-STANDARD.md`](LDEX-STANDARD.md) §1 and are flagged below.

## 1. A correction first: LIMRA is not a healthcare data standard

> **Correction from the packages:** LIMRA is not a healthcare body, but LDEx BEM 2.0 lists Medical
> and Pharmacy among its products, and BEM 1.3 (2026) adds group medical, FSA, HSA and HRA. LDEx is a
> workplace-benefits standard that does carry health-plan enrollment, and LIMRA's companion guide
> expects HIPAA to apply. The table below understates LDEx's reach.

**LIMRA** is the Life Insurance and Market Research Association, now LIMRA/LOMA: a trade and research
association for life insurance, annuities, retirement and workplace benefits. It is not a
healthcare-specific data system. Its data standard is **LDEx (LIMRA Data Exchange)**. LDEx covers
**workplace (employer-sponsored) benefits** exchanged between carriers, benefits administration
platforms and other technology providers.

Healthcare has other standards:

| Standard | Domain | Notes |
|---|---|---|
| **LDEx** (LIMRA) | Workplace benefits: life, disability, dental, vision, accident, critical illness, hospital indemnity, leave/absence, EAP; since 2022 enrollment in *all* employee benefit plans | Voluntary, by trading-partner agreement |
| **ASC X12 834** | Health plan enrollment and disenrollment | **Mandated by HIPAA** (45 CFR 162.1501–1503) when covered entities conduct it electronically |
| HL7 **FHIR** / C-CDA | Clinical and payer data | CMS interoperability rules |
| NCPDP | Pharmacy | HIPAA-named for retail pharmacy |
| ACORD | Life, annuity, P&C insurance | Overlaps LIMRA's membership, not workplace enrollment |

LDEx does still meet HIPAA. Several products it carries, including dental, vision, hospital
indemnity and specified-disease or critical illness coverage, are generally HIPAA "health plans"
(see §3.2). So the user's framing holds in practice: an LDEx feed for those products carries PHI.

## 2. LDEx: what is publicly known

- **History.** A prototype was shown at LIMRA's 2019 Enrollment Technology Strategy Seminar, with a
  structured file, a web-services API and a RESTful API. It was first released in January 2020 for
  non-medical workplace benefits. Leave management and Employee Assistance Programs were added in 2021.
  The January 2022 enhancements allow enrollment in all employee benefit plans.
- **Standards in the package.** Benefits Enrollment Management (BEM) covers coverage elections,
  changes, terminations, non-coverage demographic changes and eligibility management. Versions:
  1.3 (`1.3.2023.12.31`) and 2.0 (`LDExBenefitsEnrollmentManagement_2.0.2024.09.13`). An Evidence of
  Insurability (EOI) Status standard carries application status and the underwriting decision back
  to the benefits administrator.
- **How the artifacts are made.** LIMRA keeps a **UML model**. The **XSD is generated from the
  model**, and other artifacts are generated from the XSD. Shared components keep element names
  consistent across standards. This toolchain mirrors that: the XSD is the source of truth for
  structure, order and code lists.
- **Formats and delivery.** Payloads are XML or JSON (2.0 adds YAML), delivered as a structured file
  or over a REST API. A 2024 LIMRA deck describes Swagger 2.0 and OpenAPI 3.0 YAML wrapper files. A
  third-party catalog says OpenAPI 3.1. **Resolved by the packages:** both are right. The 1.x line
  (1.3) ships Swagger 2.0 and OpenAPI 3.0; 2.0 ships OpenAPI 3.1.
- **Element names.** The public 1.0 glossary at `ldex.limra.com` shows a `Coverage` complex type with
  elements such as `CoverageID` and `ProductTypeCode`. The full element list was not reachable from
  here.
- **Access.** Free download with a limra.com account; LIMRA membership is not required. Packages
  include sample files and test plans.
- **Adoption.** A 2023 LIMRA–Ideon study found only about 8% of benefits carriers use APIs for most
  external connectivity, so file-based exchange still dominates.

**Since resolved:** the user supplied the release packages (BEM 2.0 and 1.3, BCM 1.0, EOIS 1.1).
The toolchain now runs on the official schemas; see `LDEX-STANDARD.md`. The original note follows.

**Not verified here (original note).** This sandbox's network policy blocks `limra.com` and `ldex.limra.com`, so the
official XSD, sample files and test plans could not be read. `model/ldex-shaped-bem.xsd` is a labelled
stand-in built on the same principles. `docs/OFFICIAL-SWAP.md` explains how to replace it.

## 3. HIPAA as it applies here

### 3.1 The rules

| Rule | Where | What matters for an enrollment feed and a model trained on it |
|---|---|---|
| Privacy Rule | 45 CFR 164.500–534 | Uses and disclosures need a permission (treatment, payment, operations). **Minimum necessary** (164.502(b), 164.514(d)): send only what the recipient needs. **De-identification** by Safe Harbor or Expert Determination (164.514(b)). |
| Security Rule | 45 CFR 164.302–318 | Administrative, physical and technical safeguards for ePHI. Technical safeguards (164.312) cover access control, **audit controls**, integrity, authentication and **transmission security**. |
| Business associates | 164.502(e), 164.504(e), 164.308(b) | A benefits administration platform handling enrollment for a health plan is typically a **business associate** and needs a BAA. So does any AI vendor that sees PHI. |
| Breach Notification | 164.400–414 | Unsecured PHI that leaks must be reported. Encryption that meets HHS guidance makes PHI "secured." |
| Transactions and code sets | 45 CFR Part 162 | **X12 834** is the standard for enrollment (162.1501–1503). A health plan may not refuse a standard transaction a party asks for (162.925). Plan sponsors (employers) are not covered entities and need not use 834. LDEx runs by agreement alongside it. |

### 3.2 Which LDEx products are HIPAA "health plans"

45 CFR 160.103 defines a health plan, and excludes "excepted benefits" listed in PHS Act §2791(c)(1).
Those exclusions include accident-only, disability income, liability, workers' compensation,
credit-only and on-site clinics. Practical reading (confirm with counsel for a real product):

- **Generally outside HIPAA:** group term life, disability income, accident-only.
- **Generally HIPAA health plans:** dental, vision (limited-scope excepted benefits under §2791(c)(2)),
  hospital indemnity and specified-disease or critical illness (§2791(c)(3), non-coordinated excepted
  benefits). These are excepted from ACA and portability rules but **not** from the Privacy and
  Security Rules.
- **EOI health questionnaires** are health information. For a health plan they are PHI. This toolchain
  treats them as PHI that must flow only to underwriting, never in the enrollment transaction.

The demo use case (dental plus critical illness) was chosen so that HIPAA plainly applies.

### 3.3 The 2025 Security Rule proposal

HHS published a Notice of Proposed Rulemaking on 2025-01-06 (RIN 0945-AA22). It would:

- remove the "addressable" category, so **encryption at rest and in transit becomes mandatory**;
- require **MFA**, an asset inventory and network map, annual penetration tests, vulnerability scans
  every six months, and a 72-hour restore capability;
- require annual written verification of business associates' safeguards.

**Status:** the comment period closed 2025-03-07 with more than 4,700 comments. Sources dated mid-2026
say it is **not final**, with the Unified Agenda pointing to 2027. One vendor page claims it is final.
That page is inconsistent with the others, so do not rely on it. Check reginfo.gov and the Federal
Register before relying on any date. The toolchain's preflight applies the stricter proposed reading.

### 3.4 HIPAA and model training

- Training on real PHI is a *use* of PHI. It needs a permission (usually health care operations for
  the covered entity), or the data must be de-identified first. Using a vendor's model or service
  needs a BAA.
- Models can memorize training data. **Weights trained on PHI should be treated as ePHI**, with the
  same access control, encryption, audit and disposal as the data itself.
- A **local** model (here: DreamReader on 127.0.0.1) avoids sending PHI to a third-party AI service.
  It does not remove the Security Rule duties on the machine that runs it.
- This toolchain's position is the safest one: **train only on synthetic people** (falsifier F5).
  Names come from fixed pools and SSNs from the never-issued 900–999 area. Real feeds are used only
  at inference, behind the same gates.

## 4. DreamReader

`inputloop/dreamreader` is Bryant Frankford's single-file Go server, version 1.5.4. Corwin Brust
maintains a working copy and a Perl port. DreamReader runs llama.cpp, whisper.cpp and piper as local
engines behind one OpenAI-compatible API on `127.0.0.1:11435`. Models are GGUF files in an
Ollama-style store, and each model gets its own engine process. Useful facts for this work:

- **It serves; it does not train.** "Training using DreamReader" therefore means: DreamReader serves
  the models in the loop (an LLM generator and the student under test), and training happens beside
  it. For the reference student, that is `ldexforge`. For an LLM student, it is a LoRA trainer whose
  output is converted to GGUF and served by DreamReader.
- `DREAMREADER_ENGINE` names the engine binary. `DREAMREADER_ARGS` passes extra llama-server flags,
  for example `--lora adapter.gguf`. `DREAMREADER_API_KEY` turns on bearer auth.
- The default bind is loopback, and CORS is open. Keep it on loopback, or set an API key, when PHI is
  in play.
- `response_format` and `tools` pass through to the engine, so JSON-schema or grammar-constrained
  output is available for LLM students.

## Sources

- [LIMRA LDEx overview](https://www.limra.com/en/solutions-and-services/data-exchange-standards/ldex-overview/)
- [LIMRA LDEx standards download](https://www.limra.com/en/solutions-and-services/data-exchange-standards/standards-download/)
- [LDEx 101, ETSS 2024 (PDF)](https://www.limra.com/globalassets/limra-loma/events-learning-and-networking/conferences/2024/enrollment-technology-strategy-seminar/presentations/1.2-2024-etss-ldex-101.pdf)
- [LDEx 201, ETSS 2024 (PDF)](https://www.limra.com/globalassets/limra-loma/events-learning-and-networking/conferences/2024/enrollment-technology-strategy-seminar/presentations/1.3-2024-etss-ldex-201.pdf)
- [LDEx schema review, ETSS 2024 (PDF)](https://limra.com/globalassets/limra-loma/events-learning-and-networking/conferences/2024/enrollment-technology-strategy-seminar/presentations/2.3-2024-etss-ldex-schema-review.pdf)
- [LDEx BEM 1.1 XSD](https://ldex.limra.com/xsd/1.0/LDExBEM_1.1.2020.09.14.xsd) and [Coverage glossary entry](https://ldex.limra.com/glossary/1.0/build/ldex/LDEx%20Benefits%20Enrollment%20Management%201.0_xsd~c-Coverage.html)
- [LIMRA 2020: standards for non-medical workplace benefits](https://www.limra.com/en/newsroom/news-releases/2020/limra-establishes-data-exchange-standards-for-non-medical-workplace-benefits/)
- [LIMRA 2021: leave management and EAP](https://www.limra.com/en/newsroom/news-releases/2021/limra-further-enhances-its-data-exchange-standards-to-include-leave-management-and-employee-assistance-programs/)
- [LIMRA 2022: enrollment in all employee benefit plans](https://www.limra.com/en/newsroom/news-releases/2022/limras-newest-enhancements-to-data-exchange-standards-allow-for-enrollment-in-all-employee-benefits-plans/)
- [LIMRA 2019: prototype at ETSS](https://limra.com/en/newsroom/news-releases/2019/2019-enrollment-technology-strategy-seminar-to-debut-limra-workplace-benefits-electronic-data-exchange-standards-prototype)
- [ThinkAdvisor on LDEx (2020)](https://thinkadvisor.com/2020/01/28/limra-aims-data-standards-at-non-medical-benefits-community)
- [Ideon: what benefits platforms should know about LDEx](https://ideonapi.com/resources/blog/what-benefits-administration-platforms-should-know-about-ldex/)
- [Noyo: why data standards matter for benefits](https://noyo.com/blog/why-data-standards-are-so-important-for-employee-benefits)
- [BusinessWire: LIMRA–Ideon API study (2023)](https://www.businesswire.com/news/home/20230915868237/en)
- [API Evangelist: LIMRA](https://providers.apievangelist.com/providers/limra/) (third-party)
- [HHS FAQ: which insurance is covered by HIPAA](https://www.hhs.gov/hipaa/for-professionals/faq/364/which-insurances-are-covered-under-hipaa/index.html)
- [45 CFR 160.103 health plan definition (Bricker Graydon)](https://www.brickergraydon.com/insights/resources/key/HIPAA-Regulations-General-Provisions-Definitions-Health-Plan-160-103)
- [Baldwin: HIPAA excepted benefits](https://baldwin.com/compliance/understanding-hipaa-excepted-benefits/)
- [NAIC: excepted benefits are not major medical](https://content.naic.org/sites/default/files/call_materials/Excepted%20Benefits%20Are%20Not%20Comprehensive%20Major%20Medical%20Insurance%2009-20-21.pdf)
- [Qubika: 2025 Security Rule NPRM](https://qubika.com/blog/hipaa-security-rule-2025-nprm-changes-preparation/)
- [HIPAA Vault: Security Rule status](https://www.hipaavault.com/?p=41588)
- [BD Emerson: Security Rule update 2026](https://bdemerson.com/article/hipaa-security-rule-update-2026)
- [MyWorkDrive: proposed encryption and MFA](https://www.myworkdrive.com/blog/hipaa-security-rule-update)
- [Medcurity: "2026 final rule" claim (contradicted by the sources above)](https://www.medcurity.com/hipaa-security-rule-2026-update/)
