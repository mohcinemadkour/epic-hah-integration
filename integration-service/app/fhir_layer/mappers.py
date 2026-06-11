"""Map the EHR-agnostic IR to FHIR R4 (R4B) resources.

We target R4B because that is the R4-line release Epic's endpoints and the
US Core profiles align to. Resources are validated on construction by
fhir.resources (pydantic), so a malformed mapping fails fast and loudly here
rather than at the FHIR server.
"""
from __future__ import annotations

from typing import Optional

from fhir.resources.R4B.patient import Patient
from fhir.resources.R4B.encounter import Encounter
from fhir.resources.R4B.condition import Condition
from fhir.resources.R4B.observation import Observation
from fhir.resources.R4B.careplan import CarePlan

from app.hl7_ingest.parser import AdtMessageIR, OruMessageIR, fhir_encounter_class

# Identifier systems. In production the MRN system OID is supplied per health
# system by their Epic analyst (it is site-specific).
MRN_SYSTEM = "urn:oid:1.2.840.114350.1.13.0.1.7.5.737384.0"  # example Epic MRN OID
SSN_SYSTEM = "http://hl7.org/fhir/sid/us-ssn"
ICD10_SYSTEM = "http://hl7.org/fhir/sid/icd-10-cm"
ACTCODE_SYSTEM = "http://terminology.hl7.org/CodeSystem/v3-ActCode"
LOINC_SYSTEM = "http://loinc.org"
UCUM_SYSTEM = "http://unitsofmeasure.org"
INTERP_SYSTEM = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"
VITALS_CATEGORY = "http://terminology.hl7.org/CodeSystem/observation-category"


def to_patient(ir: AdtMessageIR) -> Patient:
    p = ir.patient
    identifiers = []
    if p.mrn:
        identifiers.append({"use": "usual", "system": MRN_SYSTEM, "value": p.mrn,
                            "type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203",
                                                 "code": "MR"}]}})
    # SSN is PHI we generally do NOT propagate to the platform (minimum necessary).
    # It is parsed but intentionally omitted from the outbound resource by default.

    data = {
        "resourceType": "Patient",
        "identifier": identifiers,
        "active": True,
    }
    if p.family or p.given:
        data["name"] = [{"use": "official", "family": p.family,
                         "given": [g for g in [p.given] if g]}]
    if p.gender:
        data["gender"] = p.gender
    if p.birth_date:
        data["birthDate"] = p.birth_date
    if any([p.address_line, p.city, p.state, p.postal_code]):
        data["address"] = [{
            "use": "home",
            "line": [l for l in [p.address_line] if l],
            "city": p.city, "state": p.state,
            "postalCode": p.postal_code, "country": p.country,
        }]
    if p.phone:
        data["telecom"] = [{"system": "phone", "value": p.phone, "use": "home"}]
    return Patient(**data)


def to_encounter(ir: AdtMessageIR, patient_ref: str) -> Encounter:
    e = ir.encounter
    status = {"A01": "in-progress", "A03": "finished", "A08": "in-progress"} \
        .get(ir.trigger_event, "in-progress")
    data = {
        "resourceType": "Encounter",
        "status": status,
        "class": {"system": ACTCODE_SYSTEM,
                  "code": fhir_encounter_class(e.patient_class)},
        "subject": {"reference": patient_ref},
        "identifier": [{"system": "urn:hoh:encounter-msgid",
                        "value": ir.message_control_id}],
    }
    if e.admit_datetime or ir.message_datetime:
        data["period"] = {"start": e.admit_datetime or ir.message_datetime}
    if ir.trigger_event == "A03" and ir.message_datetime:
        data.setdefault("period", {})["end"] = ir.message_datetime
    if e.attending_npi or e.attending_name:
        data["participant"] = [{
            "type": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v3-ParticipationType",
                                  "code": "ATND"}]}],
            "individual": {"display": e.attending_name,
                           "identifier": {"system": "http://hl7.org/fhir/sid/us-npi",
                                          "value": e.attending_npi} if e.attending_npi else None},
        }]
    return Encounter(**data)


def to_condition(ir: AdtMessageIR, patient_ref: str,
                 encounter_ref: Optional[str] = None) -> Optional[Condition]:
    e = ir.encounter
    if not e.diagnosis_code:
        return None
    data = {
        "resourceType": "Condition",
        "clinicalStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical",
                                       "code": "active"}]},
        "code": {"coding": [{"system": ICD10_SYSTEM, "code": e.diagnosis_code,
                             "display": e.diagnosis_text}],
                 "text": e.diagnosis_text},
        "subject": {"reference": patient_ref},
    }
    if encounter_ref:
        data["encounter"] = {"reference": encounter_ref}
    return Condition(**data)


def to_observations(ir: OruMessageIR, patient_ref: str,
                    encounter_ref: str | None = None) -> list[Observation]:
    """Map each OBX in an ORU into a FHIR Observation (vital-signs category).

    This is the OUTBOUND direction: home-collected vitals from the platform are
    written back to Epic via the FHIR client (system/Observation.write scope).
    """
    out: list[Observation] = []
    for o in ir.observations:
        data = {
            "resourceType": "Observation",
            "status": o.status,
            "category": [{"coding": [{"system": VITALS_CATEGORY,
                                      "code": "vital-signs",
                                      "display": "Vital Signs"}]}],
            "code": {"coding": [{"system": LOINC_SYSTEM, "code": o.loinc_code,
                                 "display": o.display}],
                     "text": o.display},
            "subject": {"reference": patient_ref},
        }
        if ir.effective_datetime:
            data["effectiveDateTime"] = ir.effective_datetime
        if encounter_ref:
            data["encounter"] = {"reference": encounter_ref}

        # Numeric -> valueQuantity; otherwise valueString.
        if o.value_type.upper() == "NM" and o.value is not None:
            try:
                data["valueQuantity"] = {
                    "value": float(o.value),
                    "unit": o.unit,
                    "system": UCUM_SYSTEM,
                    "code": o.unit,
                }
            except ValueError:
                data["valueString"] = o.value
        elif o.value is not None:
            data["valueString"] = o.value

        if o.interpretation:
            data["interpretation"] = [{"coding": [{"system": INTERP_SYSTEM,
                                                    "code": o.interpretation}]}]
        if o.reference_range:
            data["referenceRange"] = [{"text": o.reference_range}]

        out.append(Observation(**data))
    return out


CAREPLAN_CATEGORY = "http://hl7.org/fhir/us/core/CodeSystem/careplan-category"
SNOMED_SYSTEM = "http://snomed.info/sct"


def to_careplan(ir: AdtMessageIR, patient_ref: str,
                encounter_ref: str | None = None,
                condition_ref: str | None = None) -> CarePlan:
    """A Hospital-at-Home care plan opened on admit. Links the patient, the
    admit encounter, and (when present) the admit diagnosis as an addressed
    condition. Category uses the US Core 'assess-plan' tag plus a home-health
    SNOMED code so it surfaces correctly in Epic's care-plan views."""
    data = {
        "resourceType": "CarePlan",
        "status": "active",
        "intent": "plan",
        "category": [
            {"coding": [{"system": CAREPLAN_CATEGORY, "code": "assess-plan"}]},
            {"coding": [{"system": SNOMED_SYSTEM, "code": "736271009",
                         "display": "Outpatient care plan"}],
             "text": "Hospital-at-Home care plan"},
        ],
        "title": "Hospital-at-Home Care Plan",
        "subject": {"reference": patient_ref},
        "identifier": [{"system": "urn:hoh:careplan-msgid",
                        "value": ir.message_control_id}],
    }
    if encounter_ref:
        data["encounter"] = {"reference": encounter_ref}
    if ir.message_datetime:
        data["period"] = {"start": ir.message_datetime}
    if condition_ref:
        data["addresses"] = [{"reference": condition_ref}]
    if ir.encounter.diagnosis_text:
        data["description"] = f"Home-based care for {ir.encounter.diagnosis_text}"
    return CarePlan(**data)
