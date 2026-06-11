"""Idempotency on the HL7 message control id (MSH-10).

Epic interfaces re-send on missing ACK, so the same logical event can arrive
multiple times. We record every control id we have fully processed; a second
arrival short-circuits before any FHIR write. This is what guarantees the
posting's "messages aren't dropped or duplicated".
"""
from __future__ import annotations

from sqlalchemy import select

from app.domain.db import ProcessedId


def already_processed(session, control_id: str) -> bool:
    stmt = select(ProcessedId).where(ProcessedId.control_id == control_id)
    return session.execute(stmt).first() is not None


def mark_processed(session, control_id: str) -> None:
    session.add(ProcessedId(control_id=control_id))
    session.commit()
