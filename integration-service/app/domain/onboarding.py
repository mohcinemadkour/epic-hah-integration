"""Hospital-at-Home patient onboarding orchestration.

This is the end-to-end flow wired for the prototype:

  Epic ADT^A01 (admit)  ->  Mirth (MLLP/ACK)  ->  this service
     -> parse to IR
     -> dedup check (MSH-10)
     -> map IR -> FHIR Patient + Encounter + Condition
     -> conditional-create Patient on FHIR store (idempotent by MRN)
     -> create Encounter + Condition
     -> open a CareEpisode (the platform's Hospital-at-Home record)
     -> write audit events, mark processed
  A03 (discharge) closes the episode; A08 (update) patches demographics.

Other trigger events and outbound flows (ORU vitals -> Observation back to
Epic, ORM orders, CarePlan sync) are stubbed in handlers below and documented
in docs/interface-spec.md.
"""
from __future__ import annotations

import time

import httpx

from app.audit import audit
from app.config import get_settings
from app.domain.db import CareEpisode, MessageLog
from app.fhir_layer import mappers
from app.fhir_layer.client import FhirClient
from app.fhir_layer.mappers import MRN_SYSTEM
from app.hl7_ingest.parser import AdtMessageIR
from app.observability import metrics
from app.reliability import dedup, dlq, retry


class OnboardingResult:
    def __init__(self, status: str, patient_ref: str | None = None,
                 episode_id: int | None = None, detail: str | None = None):
        self.status = status
        self.patient_ref = patient_ref
        self.episode_id = episode_id
        self.detail = detail

    def as_dict(self):
        return {"status": self.status, "patient_ref": self.patient_ref,
                "episode_id": self.episode_id, "detail": self.detail}


async def process_adt(ir: AdtMessageIR, session,
                      fhir: FhirClient | None = None,
                      http: httpx.AsyncClient | None = None) -> OnboardingResult:
    s = get_settings()
    fhir = fhir or FhirClient(s)
    metrics.messages_received.labels(trigger=ir.trigger_event).inc()

    log = MessageLog(control_id=ir.message_control_id,
                     trigger_event=ir.trigger_event,
                     sending_facility=ir.sending_facility, status="received")
    session.add(log)
    session.commit()

    # 1. Idempotency
    if dedup.already_processed(session, ir.message_control_id):
        metrics.messages_duplicate.inc()
        log.status = "duplicate"
        session.commit()
        return OnboardingResult("duplicate", detail=ir.message_control_id)

    owns_http = http is None
    http = http or httpx.AsyncClient(timeout=15.0)
    try:
        result = await _dispatch(ir, session, fhir, http, log)
        dedup.mark_processed(session, ir.message_control_id)
        log.status = "processed"
        session.commit()
        metrics.messages_processed.labels(trigger=ir.trigger_event).inc()
        return result
    except Exception as exc:  # noqa: BLE001
        log.status = "failed"
        log.error = str(exc)
        log.attempts = (log.attempts or 0) + 1
        session.commit()
        metrics.messages_failed.labels(reason=type(exc).__name__).inc()
        dlq.dead_letter(session, ir.message_control_id, ir.raw, str(exc))
        audit.record(session, actor=s.service_name, action="CREATE",
                     resource_type="Patient", resource_ref=None,
                     mrn=ir.patient.mrn,
                     source_control_id=ir.message_control_id, outcome="failure")
        raise
    finally:
        if owns_http:
            await http.aclose()


async def _dispatch(ir, session, fhir, http, log) -> OnboardingResult:
    if ir.trigger_event in ("A01", "A04"):
        return await _admit(ir, session, fhir, http)
    if ir.trigger_event == "A03":
        return _discharge(ir, session)
    if ir.trigger_event == "A08":
        return await _update_demographics(ir, session, fhir, http)
    # Documented-but-stubbed events still ACK so Epic does not re-send forever.
    return OnboardingResult("ignored", detail=f"No handler for {ir.trigger_event}")


async def _admit(ir, session, fhir, http) -> OnboardingResult:
    s = get_settings()
    patient = mappers.to_patient(ir)

    async def _create_patient():
        with metrics.fhir_write_latency.labels(resource="Patient").time():
            return await fhir.conditional_create_patient(
                http, patient.model_dump(mode="json", exclude_none=True), MRN_SYSTEM, ir.patient.mrn or "")

    patient_ref = await retry.with_retry(
        _create_patient, max_retries=s.max_retries,
        base_delay=s.retry_base_delay_seconds)
    audit.record(session, actor=s.service_name, action="CREATE",
                 resource_type="Patient", resource_ref=patient_ref,
                 mrn=ir.patient.mrn, source_control_id=ir.message_control_id)

    encounter = mappers.to_encounter(ir, patient_ref)
    enc_ref = await retry.with_retry(
        lambda: fhir.create(http, "Encounter", encounter.model_dump(mode="json", exclude_none=True)),
        max_retries=s.max_retries, base_delay=s.retry_base_delay_seconds)
    audit.record(session, actor=s.service_name, action="CREATE",
                 resource_type="Encounter", resource_ref=enc_ref,
                 mrn=ir.patient.mrn, source_control_id=ir.message_control_id)

    condition = mappers.to_condition(ir, patient_ref, enc_ref)
    condition_ref = None
    if condition is not None:
        condition_ref = await fhir.create(
            http, "Condition", condition.model_dump(mode="json", exclude_none=True))

    careplan = mappers.to_careplan(ir, patient_ref, enc_ref, condition_ref)
    careplan_ref = await retry.with_retry(
        lambda: fhir.create(http, "CarePlan", careplan.model_dump(mode="json", exclude_none=True)),
        max_retries=s.max_retries, base_delay=s.retry_base_delay_seconds)
    audit.record(session, actor=s.service_name, action="CREATE",
                 resource_type="CarePlan", resource_ref=careplan_ref,
                 mrn=ir.patient.mrn, source_control_id=ir.message_control_id)

    episode = CareEpisode(patient_fhir_ref=patient_ref, encounter_fhir_ref=enc_ref,
                          careplan_fhir_ref=careplan_ref,
                          status="active",
                          admit_diagnosis=ir.encounter.diagnosis_text)
    session.add(episode)
    session.commit()
    return OnboardingResult("admitted", patient_ref=patient_ref,
                            episode_id=episode.id)


def _discharge(ir, session) -> OnboardingResult:
    from sqlalchemy import select
    ep = session.execute(
        select(CareEpisode).where(CareEpisode.status == "active")
        .order_by(CareEpisode.id.desc())).scalars().first()
    if ep:
        ep.status = "discharged"
        session.commit()
        return OnboardingResult("discharged", episode_id=ep.id)
    return OnboardingResult("no_active_episode")


async def _update_demographics(ir, session, fhir, http) -> OnboardingResult:
    # A08: re-runs the conditional create which, on an MRN match, lets us PATCH
    # demographics. Full PATCH semantics documented in interface-spec.md.
    s = get_settings()
    patient = mappers.to_patient(ir)
    patient_ref = await fhir.conditional_create_patient(
        http, patient.model_dump(mode="json", exclude_none=True), MRN_SYSTEM, ir.patient.mrn or "")
    audit.record(session, actor=s.service_name, action="UPDATE",
                 resource_type="Patient", resource_ref=patient_ref,
                 mrn=ir.patient.mrn, source_control_id=ir.message_control_id)
    return OnboardingResult("updated", patient_ref=patient_ref)


# --- Outbound results: ORU vitals -> FHIR Observations (platform -> Epic) --------

class ObservationResult:
    def __init__(self, status: str, patient_ref: str | None = None,
                 observation_refs: list | None = None, detail: str | None = None):
        self.status = status
        self.patient_ref = patient_ref
        self.observation_refs = observation_refs or []
        self.detail = detail

    def as_dict(self):
        return {"status": self.status, "patient_ref": self.patient_ref,
                "observation_refs": self.observation_refs, "detail": self.detail}


async def process_oru(ir, session, fhir: FhirClient | None = None,
                      http: httpx.AsyncClient | None = None) -> ObservationResult:
    """OUTBOUND: home vitals -> FHIR Observations written to Epic's FHIR store.

    Resolves the target patient by MRN (a vitals feed never creates patients),
    maps each OBX to an Observation, and writes them with retry. Idempotent on
    the ORU control id.
    """
    from app.fhir_layer import mappers
    from app.fhir_layer.mappers import MRN_SYSTEM

    s = get_settings()
    fhir = fhir or FhirClient(s)
    metrics.messages_received.labels(trigger="ORU").inc()

    log = MessageLog(control_id=ir.message_control_id, trigger_event="ORU",
                     sending_facility=ir.sending_facility, status="received")
    session.add(log)
    session.commit()

    if dedup.already_processed(session, ir.message_control_id):
        metrics.messages_duplicate.inc()
        log.status = "duplicate"
        session.commit()
        return ObservationResult("duplicate", detail=ir.message_control_id)

    owns_http = http is None
    http = http or httpx.AsyncClient(timeout=15.0)
    try:
        patient_ref = await fhir.search_patient_by_identifier(
            http, MRN_SYSTEM, ir.patient_mrn or "")
        if patient_ref is None:
            raise ValueError(
                f"No patient found for MRN {ir.patient_mrn}; vitals not written")
        audit.record(session, actor=s.service_name, action="READ",
                     resource_type="Patient", resource_ref=patient_ref,
                     mrn=ir.patient_mrn, source_control_id=ir.message_control_id)

        observations = mappers.to_observations(ir, patient_ref)
        refs = []
        for obs in observations:
            async def _create(obs=obs):
                with metrics.fhir_write_latency.labels(resource="Observation").time():
                    return await fhir.create(
                        http, "Observation", obs.model_dump(mode="json",
                                                             exclude_none=True))
            ref = await retry.with_retry(_create, max_retries=s.max_retries,
                                         base_delay=s.retry_base_delay_seconds)
            refs.append(ref)
            audit.record(session, actor=s.service_name, action="CREATE",
                         resource_type="Observation", resource_ref=ref,
                         mrn=ir.patient_mrn,
                         source_control_id=ir.message_control_id)

        dedup.mark_processed(session, ir.message_control_id)
        log.status = "processed"
        session.commit()
        metrics.messages_processed.labels(trigger="ORU").inc()
        return ObservationResult("results_written", patient_ref=patient_ref,
                                 observation_refs=refs)
    except Exception as exc:  # noqa: BLE001
        log.status = "failed"
        log.error = str(exc)
        session.commit()
        metrics.messages_failed.labels(reason=type(exc).__name__).inc()
        dlq.dead_letter(session, ir.message_control_id, ir.raw, str(exc))
        raise
    finally:
        if owns_http:
            await http.aclose()
