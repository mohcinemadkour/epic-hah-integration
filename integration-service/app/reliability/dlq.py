"""Dead-letter handling. After retries are exhausted (or on a permanent error)
the raw message is parked for human review and one-click replay."""
from __future__ import annotations

from sqlalchemy import select

from app.domain.db import DeadLetter


def dead_letter(session, control_id: str, raw: str, error: str) -> None:
    session.add(DeadLetter(control_id=control_id, raw_message=raw, error=error))
    session.commit()


def list_dead_letters(session, limit: int = 100):
    stmt = select(DeadLetter).where(DeadLetter.replayed == 0).limit(limit)
    return list(session.execute(stmt).scalars())
