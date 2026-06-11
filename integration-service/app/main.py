"""FastAPI integration service.

Endpoints
  POST /hl7/adt        receive an ADT message (text/plain HL7) from Mirth
  GET  /health         liveness/readiness
  GET  /metrics        Prometheus scrape
  GET  /ops/dead-letters       list parked messages
  POST /ops/dead-letters/{id}/replay   re-process a parked message
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response, HTTPException
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.config import get_settings
from app.domain import db, onboarding
from app.domain.db import DeadLetter
from app.hl7_ingest.parser import parse_adt, parse_oru, HL7ParseError
from app.observability import metrics


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_engine()
    yield


app = FastAPI(title="Epic <-> Hospital-at-Home Integration", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok", "service": get_settings().service_name}


@app.get("/metrics")
async def prometheus():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/hl7/adt")
async def receive_adt(request: Request):
    raw = (await request.body()).decode("utf-8", errors="replace")
    try:
        ir = parse_adt(raw)
    except HL7ParseError as exc:
        # Bad syntax is a permanent error: NACK so Mirth routes it to its own
        # error queue rather than retrying forever.
        raise HTTPException(status_code=422, detail=str(exc))

    session = db.get_session()
    try:
        result = await onboarding.process_adt(ir, session)
        return {"control_id": ir.message_control_id, **result.as_dict()}
    except Exception as exc:  # noqa: BLE001 - already logged + dead-lettered
        raise HTTPException(status_code=502,
                            detail=f"Downstream failure: {exc}")
    finally:
        session.close()


@app.post("/hl7/oru")
async def receive_oru(request: Request):
    """OUTBOUND: platform vitals (ORU^R01) -> FHIR Observations on Epic."""
    raw = (await request.body()).decode("utf-8", errors="replace")
    try:
        ir = parse_oru(raw)
    except HL7ParseError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    session = db.get_session()
    try:
        result = await onboarding.process_oru(ir, session)
        return {"control_id": ir.message_control_id, **result.as_dict()}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Downstream failure: {exc}")
    finally:
        session.close()


@app.get("/ops/dead-letters")
async def dead_letters():
    from sqlalchemy import select
    session = db.get_session()
    try:
        rows = session.execute(
            select(DeadLetter).where(DeadLetter.replayed == 0)).scalars().all()
        metrics.dead_letters.set(len(rows))
        return [{"id": r.id, "control_id": r.control_id, "error": r.error,
                 "failed_at": r.failed_at.isoformat()} for r in rows]
    finally:
        session.close()


@app.post("/ops/dead-letters/{dl_id}/replay")
async def replay(dl_id: int):
    session = db.get_session()
    try:
        dl = session.get(DeadLetter, dl_id)
        if not dl:
            raise HTTPException(404, "Dead letter not found")
        ir = parse_adt(dl.raw_message)
        result = await onboarding.process_adt(ir, session)
        dl.replayed = 1
        session.commit()
        return {"replayed": dl_id, **result.as_dict()}
    finally:
        session.close()
