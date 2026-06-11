"""Tests. Run: cd integration-service && PYTHONPATH=. pytest -q

The onboarding tests inject a FakeFhirClient so the full orchestration path
(parse -> dedup -> map -> persist -> audit) is exercised without a live FHIR
server. The integration test against a real HAPI server lives in the
docker-compose make target (`make smoke`).
"""
import asyncio
import os
import tempfile

import pytest

os.environ["DATABASE_URL"] = "sqlite+pysqlite:///:memory:"

from app.config import get_settings  # noqa: E402
from app.domain import db  # noqa: E402
from app.hl7_ingest.parser import parse_adt, fhir_encounter_class  # noqa: E402
from app.fhir_layer import mappers  # noqa: E402


SAMPLE_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "samples")


def _load(name):
    with open(os.path.join(SAMPLE_DIR, name)) as fh:
        return fh.read()


# ---- Parser ----------------------------------------------------------------

def test_parse_adt_a01_core_fields():
    ir = parse_adt(_load("adt_a01_admit.hl7"))
    assert ir.trigger_event == "A01"
    assert ir.message_control_id == "MSG00001A01"
    assert ir.patient.mrn == "E1000001"          # picked by EPIC authority
    assert ir.patient.family == "DOE"
    assert ir.patient.given == "JOHN"
    assert ir.patient.birth_date == "1958-02-12"
    assert ir.patient.gender == "male"
    assert ir.patient.city == "PLANO"
    assert ir.encounter.patient_class == "I"
    assert ir.encounter.diagnosis_code == "I50.9"


def test_encounter_class_mapping():
    assert fhir_encounter_class("I") == "IMP"
    assert fhir_encounter_class("O") == "AMB"
    assert fhir_encounter_class("E") == "EMER"


def test_parse_rejects_non_hl7():
    with pytest.raises(Exception):
        parse_adt("this is not a message")


# ---- Mappers ---------------------------------------------------------------

def test_to_patient_valid_fhir():
    ir = parse_adt(_load("adt_a01_admit.hl7"))
    pat = mappers.to_patient(ir)
    assert pat.__resource_type__ == "Patient"
    assert pat.identifier[0].value == "E1000001"
    assert pat.name[0].family == "DOE"
    # minimum necessary: SSN parsed but NOT emitted
    assert all("ssn" not in (idf.system or "").lower() for idf in pat.identifier)


def test_to_encounter_links_patient():
    ir = parse_adt(_load("adt_a01_admit.hl7"))
    enc = mappers.to_encounter(ir, "Patient/123")
    assert enc.subject.reference == "Patient/123"
    assert enc.class_fhir.code == "IMP"
    assert enc.status == "in-progress"


def test_to_condition_from_dg1():
    ir = parse_adt(_load("adt_a01_admit.hl7"))
    cond = mappers.to_condition(ir, "Patient/123", "Encounter/9")
    assert cond.code.coding[0].code == "I50.9"


# ---- End-to-end onboarding (fake FHIR) -------------------------------------

class FakeFhirClient:
    """Stand-in for FhirClient: records writes, returns stable refs."""
    def __init__(self, patient_exists: bool = True):
        self.created = []
        self._counter = 0
        self.patient_exists = patient_exists

    async def conditional_create_patient(self, http, body, system, mrn):
        self.created.append(("Patient", mrn))
        return "Patient/pt-1"

    async def create(self, http, resource_type, body):
        self._counter += 1
        self.created.append((resource_type, body))
        return f"{resource_type}/{resource_type.lower()}-{self._counter}"

    async def search_patient_by_identifier(self, http, system, mrn):
        return "Patient/pt-1" if self.patient_exists else None


def _fresh_db():
    # file-based sqlite so the same engine is shared across the test
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    db.init_engine(f"sqlite+pysqlite:///{path}")
    return path


def test_admit_creates_patient_encounter_and_episode():
    from app.domain import onboarding
    _fresh_db()
    ir = parse_adt(_load("adt_a01_admit.hl7"))
    fake = FakeFhirClient()
    session = db.get_session()
    result = asyncio.run(onboarding.process_adt(ir, session, fhir=fake))
    assert result.status == "admitted"
    assert result.patient_ref == "Patient/pt-1"
    assert result.episode_id is not None
    types = [c[0] for c in fake.created]
    assert "Patient" in types and "Encounter" in types and "Condition" in types
    assert "CarePlan" in types
    session.close()


def test_duplicate_message_is_skipped():
    from app.domain import onboarding
    _fresh_db()
    ir = parse_adt(_load("adt_a01_admit.hl7"))
    fake = FakeFhirClient()
    s1 = db.get_session()
    asyncio.run(onboarding.process_adt(ir, s1, fhir=fake))
    s1.close()
    # same control id again
    s2 = db.get_session()
    again = asyncio.run(onboarding.process_adt(ir, s2, fhir=fake))
    s2.close()
    assert again.status == "duplicate"
    # no second patient write
    assert [c for c in fake.created if c[0] == "Patient"] == [("Patient", "E1000001")]


def test_audit_trail_written_and_mrn_hashed():
    from app.domain import onboarding
    from app.domain.db import AuditEvent
    from sqlalchemy import select
    _fresh_db()
    ir = parse_adt(_load("adt_a01_admit.hl7"))
    session = db.get_session()
    asyncio.run(onboarding.process_adt(ir, session, fhir=FakeFhirClient()))
    events = session.execute(select(AuditEvent)).scalars().all()
    assert len(events) >= 2
    # raw MRN must never appear in the audit table
    assert all(e.patient_mrn_hash != "E1000001" for e in events)
    assert all(len(e.patient_mrn_hash) == 64 for e in events)  # sha256 hex
    session.close()


# ---- Outbound ORU -> Observation (platform -> Epic) ------------------------

def test_parse_oru_vitals():
    from app.hl7_ingest.parser import parse_oru
    ir = parse_oru(_load("oru_r01_vitals.hl7"))
    assert ir.patient_mrn == "E1000001"
    assert len(ir.observations) == 4
    codes = {o.loinc_code for o in ir.observations}
    assert {"8867-4", "8480-6", "8462-4", "59408-5"} == codes


def test_to_observations_valuequantity():
    from app.hl7_ingest.parser import parse_oru
    ir = parse_oru(_load("oru_r01_vitals.hl7"))
    obs = mappers.to_observations(ir, "Patient/pt-1")
    assert len(obs) == 4
    hr = obs[0]
    assert hr.code.coding[0].code == "8867-4"
    assert hr.valueQuantity.value == 72
    assert hr.category[0].coding[0].code == "vital-signs"


def test_process_oru_writes_observations():
    from app.hl7_ingest.parser import parse_oru
    from app.domain import onboarding
    _fresh_db()
    ir = parse_oru(_load("oru_r01_vitals.hl7"))
    fake = FakeFhirClient(patient_exists=True)
    session = db.get_session()
    result = asyncio.run(onboarding.process_oru(ir, session, fhir=fake))
    assert result.status == "results_written"
    assert result.patient_ref == "Patient/pt-1"
    assert len(result.observation_refs) == 4
    assert [c[0] for c in fake.created].count("Observation") == 4
    session.close()


def test_process_oru_no_patient_dead_letters():
    from app.hl7_ingest.parser import parse_oru
    from app.domain import onboarding
    from app.domain.db import DeadLetter
    from sqlalchemy import select
    _fresh_db()
    ir = parse_oru(_load("oru_r01_vitals.hl7"))
    fake = FakeFhirClient(patient_exists=False)   # MRN not found on FHIR server
    session = db.get_session()
    try:
        asyncio.run(onboarding.process_oru(ir, session, fhir=fake))
        assert False, "should have raised"
    except ValueError:
        pass
    dls = session.execute(select(DeadLetter)).scalars().all()
    assert len(dls) == 1            # parked for replay, not silently dropped
    session.close()


def test_to_careplan_links_patient_and_condition():
    ir = parse_adt(_load("adt_a01_admit.hl7"))
    cp = mappers.to_careplan(ir, "Patient/pt-1", "Encounter/e-1", "Condition/c-1")
    assert cp.status == "active"
    assert cp.intent == "plan"
    assert cp.subject.reference == "Patient/pt-1"
    assert cp.addresses[0].reference == "Condition/c-1"
    assert "Heart failure" in cp.description
