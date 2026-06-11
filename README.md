# Epic ↔ Hospital-at-Home Integration Layer

A working prototype of a bidirectional HL7 v2 / FHIR R4 integration layer between
**Epic** and a **Hospital-at-Home care-coordination platform** (React + Python +
PostgreSQL on Azure). Built to the spec of an Epic Integration Engineer
engagement: reliable message exchange, HIPAA-compliant handling, and SOC 2
evidence, with a hybrid **Mirth Connect + Python/FastAPI** architecture.

> **Architecture in one line:** Mirth owns HL7 transport + ACK; a Python engine
> owns FHIR mapping, idempotency, retries, audit, and the care-coordination
> domain. See [`docs/architecture.md`](docs/architecture.md).

## What's wired end-to-end

**Inbound (Epic → platform):**
```
Epic  ──MLLP──►  Mirth  ──HTTP──►  FastAPI engine  ──FHIR──►  HAPI FHIR (≙ Epic FHIR)
 ADT^A01           ACK              parse → dedup →             Patient + Encounter
                                    map → persist → audit       + Condition + CarePlan + CareEpisode
```

**Outbound (platform → Epic):**
```
HaH platform  ──ORU^R01──►  FastAPI engine  ──FHIR──►  Epic FHIR
 home vitals    POST /hl7/oru  parse OBX → resolve patient   Observation × N
                               by MRN → map → write          (vital-signs)
```

The **ADT → Hospital-at-Home patient onboarding** flow is fully implemented and
tested: admit (A01) creates Patient + Encounter + Condition + CarePlan and opens a care episode,
discharge (A03) closes it, demographic update (A08) patches the patient. The
**outbound vitals flow** (ORU^R01 → FHIR `Observation`) is fully implemented and
tested: it resolves the patient by MRN on the FHIR server and writes one
vital-signs Observation per OBX (HR, BP, SpO2). Both directions deduplicate on
the HL7 control id, retry on transient failure, dead-letter on permanent
failure, and write a HIPAA audit trail.

## What's documented + stubbed

Inbound orders (ORM^O01 → FHIR `ServiceRequest`) have a handler stubbed
with field mappings in [`docs/interface-spec.md`](docs/interface-spec.md).
The outbound write targets local HAPI FHIR in the demo; flipping it to a real
Epic endpoint is a config change (`use_epic_auth=True` + the site's base URL) —
see [`docs/epic-connectivity.md`](docs/epic-connectivity.md).

## Quickstart

```bash
# 1. Run the tests (no external services needed)
make test

# 2. Bring up the full local stack (engine + Mirth + HAPI FHIR + Postgres + Prometheus)
make up

# 3. Import the Mirth channel (see mirth/README.md), then send a test admit
make send MSG=samples/adt_a01_admit.hl7

# 4. End-to-end inbound: admit, then read the patient back from the FHIR server
make smoke

# 5. Outbound: send home vitals -> Observations written back to the FHIR server
curl -X POST http://localhost:8000/hl7/oru --data-binary @samples/oru_r01_vitals.hl7
curl "http://localhost:8080/fhir/Observation?subject.identifier=E1000001"
```

Without Docker, you can exercise the engine directly:

```bash
cd integration-service
PYTHONPATH=. DATABASE_URL=sqlite+pysqlite:///:memory: pytest -q
PYTHONPATH=. uvicorn app.main:app --reload         # then POST samples to /hl7/adt
```

## Layout

```
integration-service/    Python/FastAPI engine
  app/hl7_ingest/       HL7 v2 parser → EHR-agnostic IR
  app/fhir_layer/       IR → FHIR R4B mappers, FHIR client, SMART backend auth
  app/domain/           DB models, onboarding orchestration
  app/reliability/      dedup, retry/backoff, dead-letter
  app/audit/            HIPAA audit trail (MRN hashed)
  app/observability/    Prometheus metrics
  tests/                parser, mappers, end-to-end onboarding (9 tests)
mirth/channels/         Mirth MLLP→HTTP channel export
samples/                ADT A01/A03/A08 + ORU vitals
db/init.sql             Postgres schema + indexes
docs/                   architecture, interface spec, security/HIPAA, runbook, Epic go-live
docker-compose.yml      full local stack
```

## Documentation

| Doc | Covers |
|-----|--------|
| [architecture.md](docs/architecture.md) | components, sequence diagrams, reliability model |
| [interface-spec.md](docs/interface-spec.md) | HL7 segment → FHIR field mappings, ACK semantics |
| [security-hipaa.md](docs/security-hipaa.md) | encryption, audit, minimum-necessary, SOC 2 |
| [runbook.md](docs/runbook.md) | monitoring, alerts, DLQ replay, go-live gates |
| [epic-connectivity.md](docs/epic-connectivity.md) | Showroom/Connection Hub/Vendor Services, SMART auth |
| [kickoff-questions.md](docs/kickoff-questions.md) | founder/IT/clinical questions, HIPAA vs SOC 2 framing |

## Tech

Python 3.12 · FastAPI · `hl7` · `fhir.resources` (R4B) · SQLAlchemy · PyJWT ·
Prometheus · Mirth Connect 4.5.2 · HAPI FHIR · PostgreSQL · Docker Compose.

## Notes & honest limitations

- FHIR target is local HAPI FHIR; flip `use_epic_auth=True` and set the site's
  `FHIR_BASE_URL` to talk to a real Epic endpoint.
- In-process retry is fine for the prototype; production swaps in Azure Service
  Bus for durable redelivery (see runbook go-live gates).
- The Mirth channel XML is structurally faithful but should be imported once on
  a live 4.5.2 instance to canonicalize (see [`mirth/README.md`](mirth/README.md)).
