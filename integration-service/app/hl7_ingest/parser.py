"""HL7 v2.x parsing.

Mirth handles MLLP framing and ACK on the wire; by the time a message reaches
this service it is a clean HL7 string delivered over HTTPS. We re-parse here
(rather than trusting Mirth's JSON) so the integration engine owns a single,
testable source of truth for field semantics, and so the same code path works
if HL7 ever arrives from a channel other than Mirth.

The parser produces a small, EHR-agnostic intermediate representation (IR).
Mapping IR -> FHIR lives in fhir_layer/mappers.py. Keeping parse and map
separate means a Cerner/Oracle Health feed can reuse the FHIR mappers by
emitting the same IR (the posting's "future extensibility" bonus).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import hl7


# --- Intermediate representation -------------------------------------------------

@dataclass
class PatientIR:
    mrn: Optional[str] = None
    ssn: Optional[str] = None
    family: Optional[str] = None
    given: Optional[str] = None
    birth_date: Optional[str] = None          # FHIR date (YYYY-MM-DD)
    gender: str = "unknown"
    address_line: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    postal_code: Optional[str] = None
    country: Optional[str] = None
    phone: Optional[str] = None


@dataclass
class EncounterIR:
    patient_class: str = "I"                  # I/O/E -> IMP/AMB/EMER
    location: Optional[str] = None
    attending_npi: Optional[str] = None
    attending_name: Optional[str] = None
    admit_datetime: Optional[str] = None      # FHIR dateTime
    diagnosis_code: Optional[str] = None
    diagnosis_text: Optional[str] = None


@dataclass
class AdtMessageIR:
    message_control_id: str                   # MSH-10, the idempotency key
    trigger_event: str                        # A01 / A03 / A08 ...
    sending_app: str
    sending_facility: str
    message_datetime: Optional[str]
    patient: PatientIR = field(default_factory=PatientIR)
    encounter: EncounterIR = field(default_factory=EncounterIR)
    raw: str = ""


@dataclass
class ObservationIR:
    loinc_code: Optional[str] = None
    display: Optional[str] = None
    value: Optional[str] = None
    unit: Optional[str] = None
    reference_range: Optional[str] = None
    interpretation: Optional[str] = None      # N / H / L / A
    status: str = "final"                      # from OBX-11 (F/P/...)
    value_type: str = "NM"                     # OBX-2 (NM numeric, ST string)


@dataclass
class OruMessageIR:
    """Outbound result message (platform -> Epic). Carries the MRN to resolve
    the target patient and one ObservationIR per OBX."""
    message_control_id: str
    sending_app: str
    sending_facility: str
    message_datetime: Optional[str]
    patient_mrn: Optional[str] = None
    effective_datetime: Optional[str] = None   # OBR-7 collection time
    observations: list = field(default_factory=list)
    raw: str = ""


# --- Helpers --------------------------------------------------------------------

_GENDER = {"M": "male", "F": "female", "O": "other", "U": "unknown"}
_CLASS = {"I": "IMP", "O": "AMB", "E": "EMER", "P": "PRENC"}


def _hl7_date(value) -> Optional[str]:
    s = str(value or "")[:8]
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]}" if len(s) == 8 else None


def _hl7_datetime(value) -> Optional[str]:
    s = str(value or "")
    if len(s) < 8:
        return None
    d = f"{s[0:4]}-{s[4:6]}-{s[6:8]}"
    if len(s) >= 14:
        return f"{d}T{s[8:10]}:{s[10:12]}:{s[12:14]}+00:00"
    return d


def _component(field_val, idx: int) -> Optional[str]:
    """Return component `idx` (1-based) of an HL7 field as text, or None."""
    try:
        comps = str(field_val).split("^")
        v = comps[idx - 1].strip()
        return v or None
    except (IndexError, AttributeError):
        return None


# --- Public API -----------------------------------------------------------------

class HL7ParseError(ValueError):
    pass


def parse_adt(raw: str) -> AdtMessageIR:
    """Parse an ADT message string into the AdtMessageIR. Segment terminator is
    normalized to <CR> per the HL7 spec before parsing."""
    if not raw or "MSH" not in raw:
        raise HL7ParseError("Not an HL7 message (no MSH segment)")
    normalized = raw.replace("\r\n", "\r").replace("\n", "\r")
    try:
        msg = hl7.parse(normalized)
    except Exception as exc:  # noqa: BLE001 - surface as domain error
        raise HL7ParseError(f"HL7 parse failure: {exc}") from exc

    msh = msg.segment("MSH")
    msg_type = str(msh[9])                       # e.g. ADT^A01
    trigger = msg_type.split("^")[1] if "^" in msg_type else msg_type

    ir = AdtMessageIR(
        message_control_id=str(msh[10]),
        trigger_event=trigger,
        sending_app=str(msh[3]),
        sending_facility=str(msh[4]),
        message_datetime=_hl7_datetime(str(msh[7])),
        raw=normalized,
    )

    _parse_pid(msg, ir.patient)
    _parse_pv1(msg, ir.encounter)
    _parse_dg1(msg, ir.encounter)
    return ir


def _parse_pid(msg, p: PatientIR) -> None:
    try:
        pid = msg.segment("PID")
    except KeyError:
        raise HL7ParseError("ADT message missing PID segment")

    # PID-3: repeating identifier list separated by ~. Pull MRN by the EPIC
    # assigning authority (component 4); fall back to first identifier.
    for rep in str(pid[3]).split("~"):
        comps = rep.split("^")
        authority = comps[3] if len(comps) > 3 else ""
        id_type = comps[4] if len(comps) > 4 else ""
        if authority.upper() == "EPIC" or id_type.upper() == "MRN":
            p.mrn = comps[0]
        if id_type.upper() == "SS" or authority.upper() == "USSSA":
            p.ssn = comps[0]
    if p.mrn is None:
        p.mrn = str(pid[3]).split("^")[0].split("~")[0] or None

    p.family = _component(pid[5], 1)
    p.given = _component(pid[5], 2)
    p.birth_date = _hl7_date(pid[7])
    p.gender = _GENDER.get(str(pid[8]).strip().upper(), "unknown")

    addr = pid[11]
    p.address_line = _component(addr, 1)
    p.city = _component(addr, 3)
    p.state = _component(addr, 4)
    p.postal_code = _component(addr, 5)
    p.country = _component(addr, 6)
    p.phone = _component(pid[13], 1) if len(pid) > 13 else None


def _parse_pv1(msg, e: EncounterIR) -> None:
    try:
        pv1 = msg.segment("PV1")
    except KeyError:
        return
    e.patient_class = (str(pv1[2]).strip().upper() or "I")[:1]
    e.location = _component(pv1[3], 1)
    if len(pv1) > 7:
        e.attending_npi = _component(pv1[7], 1)
        last = _component(pv1[7], 2) or ""
        first = _component(pv1[7], 3) or ""
        e.attending_name = (f"{first} {last}").strip() or None
    if len(pv1) > 44:
        e.admit_datetime = _hl7_datetime(pv1[44])


def _parse_dg1(msg, e: EncounterIR) -> None:
    try:
        dg1 = msg.segment("DG1")
    except KeyError:
        return
    if len(dg1) > 3:
        e.diagnosis_code = _component(dg1[3], 1)
        e.diagnosis_text = _component(dg1[3], 2)


def fhir_encounter_class(patient_class: str) -> str:
    return _CLASS.get(patient_class.upper(), "IMP")


# --- ORU (outbound results: platform -> Epic) -----------------------------------

_OBX_STATUS = {"F": "final", "P": "preliminary", "C": "corrected", "X": "cancelled"}


def parse_oru(raw: str) -> OruMessageIR:
    """Parse an ORU^R01 result message into OruMessageIR. Each OBX becomes one
    ObservationIR; OBR-7 supplies the collection datetime; PID-3 the MRN used to
    resolve the target patient on the FHIR server."""
    if not raw or "MSH" not in raw:
        raise HL7ParseError("Not an HL7 message (no MSH segment)")
    normalized = raw.replace("\r\n", "\r").replace("\n", "\r")
    try:
        msg = hl7.parse(normalized)
    except Exception as exc:  # noqa: BLE001
        raise HL7ParseError(f"HL7 parse failure: {exc}") from exc

    msh = msg.segment("MSH")
    ir = OruMessageIR(
        message_control_id=str(msh[10]),
        sending_app=str(msh[3]),
        sending_facility=str(msh[4]),
        message_datetime=_hl7_datetime(str(msh[7])),
        raw=normalized,
    )

    try:
        pid = msg.segment("PID")
        for rep in str(pid[3]).split("~"):
            comps = rep.split("^")
            authority = comps[3] if len(comps) > 3 else ""
            id_type = comps[4] if len(comps) > 4 else ""
            if authority.upper() == "EPIC" or id_type.upper() == "MRN":
                ir.patient_mrn = comps[0]
        if ir.patient_mrn is None:
            ir.patient_mrn = str(pid[3]).split("^")[0].split("~")[0] or None
    except KeyError:
        raise HL7ParseError("ORU message missing PID segment")

    try:
        obr = msg.segment("OBR")
        ir.effective_datetime = _hl7_datetime(obr[7]) if len(obr) > 7 else None
    except KeyError:
        pass

    for obx in msg.segments("OBX"):
        o = ObservationIR()
        o.value_type = str(obx[2]).strip() or "NM"
        o.loinc_code = _component(obx[3], 1)
        o.display = _component(obx[3], 2)
        o.value = str(obx[5]).strip() if len(obx) > 5 else None
        o.unit = _component(obx[6], 1) if len(obx) > 6 else None
        o.reference_range = str(obx[7]).strip() if len(obx) > 7 else None
        o.interpretation = str(obx[8]).strip() if len(obx) > 8 else None
        if len(obx) > 11:
            o.status = _OBX_STATUS.get(str(obx[11]).strip().upper(), "final")
        ir.observations.append(o)

    if not ir.observations:
        raise HL7ParseError("ORU message has no OBX result segments")
    return ir
