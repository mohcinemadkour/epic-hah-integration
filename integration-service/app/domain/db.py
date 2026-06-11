"""Persistence layer.

Five tables back the reliability + compliance requirements from the posting:

  message_log   every inbound message, its control id, processing status
  processed_ids dedup ledger (idempotency on MSH-10) -> "not dropped or duplicated"
  dead_letter   messages that exhausted retries, for replay
  audit_event   HIPAA audit trail (who/what/when on PHI access)
  care_episode  the Hospital-at-Home domain record created on admit
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import (Column, DateTime, Integer, String, Text, create_engine,
                        UniqueConstraint)
from sqlalchemy.orm import declarative_base, sessionmaker

from app.config import get_settings

Base = declarative_base()


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class MessageLog(Base):
    __tablename__ = "message_log"
    id = Column(Integer, primary_key=True)
    control_id = Column(String(64), index=True, nullable=False)
    trigger_event = Column(String(8))
    sending_facility = Column(String(64))
    status = Column(String(24), default="received")  # received|processed|failed|dead
    attempts = Column(Integer, default=0)
    error = Column(Text, nullable=True)
    received_at = Column(DateTime(timezone=True), default=_utcnow)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class ProcessedId(Base):
    __tablename__ = "processed_ids"
    __table_args__ = (UniqueConstraint("control_id", name="uq_control_id"),)
    id = Column(Integer, primary_key=True)
    control_id = Column(String(64), nullable=False)
    processed_at = Column(DateTime(timezone=True), default=_utcnow)


class DeadLetter(Base):
    __tablename__ = "dead_letter"
    id = Column(Integer, primary_key=True)
    control_id = Column(String(64), index=True)
    raw_message = Column(Text, nullable=False)
    error = Column(Text)
    failed_at = Column(DateTime(timezone=True), default=_utcnow)
    replayed = Column(Integer, default=0)


class AuditEvent(Base):
    __tablename__ = "audit_event"
    id = Column(Integer, primary_key=True)
    occurred_at = Column(DateTime(timezone=True), default=_utcnow, index=True)
    actor = Column(String(64))            # service principal / interface
    action = Column(String(32))           # CREATE/READ/UPDATE
    resource_type = Column(String(32))    # Patient/Encounter/...
    resource_ref = Column(String(96))
    patient_mrn_hash = Column(String(64)) # hashed MRN, never store raw MRN here
    source_control_id = Column(String(64))
    outcome = Column(String(16))          # success/failure


class CareEpisode(Base):
    __tablename__ = "care_episode"
    id = Column(Integer, primary_key=True)
    patient_fhir_ref = Column(String(96), index=True)
    encounter_fhir_ref = Column(String(96))
    careplan_fhir_ref = Column(String(96))
    status = Column(String(24), default="enrolling")  # enrolling|active|discharged
    admit_diagnosis = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


_engine = None
_Session = None


def init_engine(database_url: str | None = None):
    global _engine, _Session
    url = database_url or get_settings().database_url
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    _engine = create_engine(url, future=True, connect_args=connect_args)
    Base.metadata.create_all(_engine)
    _Session = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    return _engine


def get_session():
    if _Session is None:
        init_engine()
    return _Session()
