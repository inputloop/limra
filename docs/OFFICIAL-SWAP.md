# Replacing the stand-in model with LIMRA's official LDEx XSD

> **Done (2026-10-29).** `usecases/ldex-bem2-vol-ci-dental/` runs on the official BEM 2.0, RSP 2.0 and
> BCM 1.0 schemas. Contrary to the guess below, the official XSDs needed no `import`, `extension`,
> `ref` or `choice` support: they use named complexTypes and sequences only. What they did need was
> prefixed type references, `elementFormDefault="unqualified"`, several schemas per use case, and
> repeating elements that occur once ("singletons"). The model loader now raises on any XSD construct
> it does not support. Kept below as the record of the plan.

`model/ldex-shaped-bem.xsd` is **not** LIMRA's schema. Its root, namespace (`urn:inputloop:ldex-shaped:bem:1`)
and element names are this project's own. It was built because the official package needs a
limra.com login and this sandbox could not reach limra.com at all.

## What changes and what does not

| Part | With the official XSD |
|---|---|
| `model.py` XSD walker | **Extend it.** It handles named complexTypes, `xs:sequence`, `minOccurs`/`maxOccurs` and enumerations. Official LDEx schemas probably also use `xs:import`/`xs:include`, `xs:extension`, `ref=`, `xs:choice` and shared component files. Add each as you meet it, with a unit test. |
| `xsd_validate` | Unchanged: xmllint validates whatever schema it is given. |
| `xmlio` | Unchanged if the walker produces the same `(path, info)` list. Add attribute support if LDEx carries data in attributes. |
| `oracle.py` | **Rewrite the paths.** The oracle states the use case's rules against model paths. Map each stand-in path to its official element. |
| Reader specs, use case, test cases | `PermittedOptional` paths and test `path=` attributes move to official paths. The rules themselves stay. |
| `student.py`, `forge.py`, `gates.py` | Unchanged: they read structure from the model and never name an element. Two exceptions: the field names in `gates.conformance` (ReceiverID, ProductTypeCode, PlanID) and the planted defects in `forge._planted` name stand-in paths; move them to official paths too. |

## Steps

1. Download the LDEx package (free account): <https://www.limra.com/en/solutions-and-services/data-exchange-standards/standards-download/>.
   Keep it out of git unless your LIMRA terms allow redistribution.
2. Point `usecase.xml` `model=` at the official BEM XSD.
3. Run `python3 -m unittest discover -s tests`. The model-order test will fail; extend `model.py`
   until the walker lists the official leaves.
4. Rewrite `oracle.py` paths and the test case paths. Run `python3 -m ldexforge check-oracle` until it
   passes.
5. Validate one of LIMRA's own sample files with `xmllint --schema`, then run the oracle's output
   for the same event through it.
6. Run `sh scripts/prove.sh`. The loop, gate and falsifiers need no other changes.
