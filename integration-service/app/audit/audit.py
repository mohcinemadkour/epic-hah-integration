"""HIPAA audit trail.

Every create/read/update against PHI writes an immutable audit row. We store a
SHA-256 hash of the MRN (salted) rather than the raw identifier so the audit
table itself is not a fresh PHI honeypot, while still allowing "show me every
access for this patient" by hashing the query MRN the same way.

Maps to the posting's "audit logging" and SOC 2 evidence requirements.
"""
from __future__ import annotations

import hashlib
import os

from app.domain.db import AuditEvent

_SALT = os.environ.get("AUDIT_MRN_SALT", "local-dev-salt").encode()


def hash_mrn(mrn: str | None) -> str | None:
    if not mrn:
        return None
    return hashlib.sha256(_SALT + mrn.encode()).hexdigest()


def record(session, *, actor: str, action: str, resource_type: str,
           resource_ref: str | None, mrn: str | None,
           source_control_id: str | None, outcome: str = "success") -> None:
    session.add(AuditEvent(
        actor=actor, action=action, resource_type=resource_type,
        resource_ref=resource_ref, patient_mrn_hash=hash_mrn(mrn),
        source_control_id=source_control_id, outcome=outcome,
    ))
    session.commit()
