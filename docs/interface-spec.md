# Interface Specification

Field-level mapping from Epic HL7 v2 to FHIR R4 (R4B). This is the document you
hand a health-system Epic analyst to confirm segment availability and the
site-specific MRN assigning authority.

## Conventions

- HL7 references use `SEG-field.component` (1-based), e.g. `PID-5.1` = family name.
- "AA" = assigning authority (HL7 component 4 of an identifier).
- Site-specific values (MRN OID, facility codes) are flagged **[per-site]**.

## ADT → FHIR Patient

| FHIR path | Source | Notes |
|-----------|--------|-------|
| `identifier[MR].value` | `PID-3.1` where AA = `EPIC` or id-type = `MRN` | MRN system OID is **[per-site]** |
| `identifier[MR].system` | constant | `urn:oid:…` supplied by Epic analyst |
| `name[0].family` | `PID-5.1` | |
| `name[0].given` | `PID-5.2` | |
| `gender` | `PID-8` | M→male, F→female, O→other, U/blank→unknown |
| `birthDate` | `PID-7` | `YYYYMMDD` → `YYYY-MM-DD` |
| `address[0].line` | `PID-11.1` (+ `.2`) | |
| `address[0].city/state/postalCode/country` | `PID-11.3/.4/.5/.6` | |
| `telecom[phone]` | `PID-13.1` | |
| *(not mapped)* | `PID-19` SSN | Parsed but **intentionally not propagated** — minimum necessary |

## ADT → FHIR Encounter

| FHIR path | Source | Notes |
|-----------|--------|-------|
| `status` | trigger event | A01/A08→in-progress, A03→finished |
| `class.code` | `PV1-2` | I→IMP, O→AMB, E→EMER, P→PRENC |
| `subject.reference` | linked Patient | `Patient/{id}` from conditional create |
| `identifier` | `MSH-10` | message control id, ties Encounter to source message |
| `period.start` | `PV1-44` or `MSH-7` | admit datetime |
| `period.end` | `MSH-7` on A03 | discharge datetime |
| `participant[ATND]` | `PV1-7` | attending; NPI in `.1`, name in `.2/.3` |

## ADT → FHIR Condition (admit diagnosis)

| FHIR path | Source | Notes |
|-----------|--------|-------|
| `code.coding[icd-10-cm].code` | `DG1-3.1` | |
| `code.coding.display` / `code.text` | `DG1-3.2` | |
| `clinicalStatus` | constant `active` | |
| `subject` / `encounter` | linked refs | |

## ADT → FHIR CarePlan (Hospital-at-Home plan, opened on admit)

| FHIR path | Source | Notes |
|-----------|--------|-------|
| `status` | constant `active` | |
| `intent` | constant `plan` | |
| `category` | constant | US Core `assess-plan` + SNOMED 736271009 (home care) |
| `subject` / `encounter` | linked refs | from the admit Patient/Encounter |
| `addresses` | linked Condition ref | the admit diagnosis |
| `description` | `DG1-3.2` | "Home-based care for {diagnosis}" |
| `identifier` | `MSH-10` | ties the plan to the source message |

## Outbound (implemented): ORU^R01 → FHIR Observation

Home-collected vitals flow the other direction — platform → Epic — posted to
`POST /hl7/oru` and written via the FHIR client (SMART Backend Services in
production; see [epic-connectivity.md](epic-connectivity.md)). The handler
resolves the target patient by MRN (`Patient?identifier=…`) and writes one
vital-signs Observation per OBX.

| FHIR path | Source | Notes |
|-----------|--------|-------|
| `Observation.code.coding[LOINC]` | `OBX-3.1` | OBX already carries LOINC in HaH feeds |
| `Observation.valueQuantity.value` | `OBX-5` | |
| `Observation.valueQuantity.unit` | `OBX-6` | |
| `Observation.referenceRange.text` | `OBX-7` | |
| `Observation.interpretation` | `OBX-8` | N/H/L/A |
| `Observation.status` | `OBX-11` | F→final, P→preliminary |
| `Observation.subject` | `PID-3` MRN | resolved to Epic Patient id via search |
| `Observation.effectiveDateTime` | `OBR-7` | |

Example vitals message: [`samples/oru_r01_vitals.hl7`](../samples/oru_r01_vitals.hl7)
(HR 8867-4, systolic 8480-6, diastolic 8462-4, SpO2 59408-5).

## ACK / error semantics

| Condition | Engine response | Mirth → Epic |
|-----------|-----------------|--------------|
| Parsed + processed | `200 admitted/updated/...` | ACK (AA) |
| Duplicate (MSH-10 seen) | `200 duplicate` | ACK (AA) — safe to drop |
| Malformed HL7 | `422` | NACK (AR) — do not resend |
| Downstream FHIR failure after retries | `502` + DLQ | NACK (AE) — parked for replay |
