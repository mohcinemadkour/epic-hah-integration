# Architecture

## Context

A Hospital-at-Home (HaH) care-coordination platform (React + Python + PostgreSQL
on Azure) needs reliable, bidirectional clinical data exchange with health-system
Epic instances. This integration layer is the bridge: it ingests Epic HL7 v2
feeds and FHIR data, normalizes them, and keeps the platform's care records in
sync — while meeting HIPAA technical safeguards and producing SOC 2 evidence.

## Design principle: thin transport, fat engine

We split responsibilities along the line each tool is best at.

- **Mirth Connect** owns the wire: MLLP framing, connection handling, the HL7
  ACK back to Epic, and per-interface monitoring. This is where Mirth is
  strongest and where re-implementing in Python would be wasted effort.
- **Python / FastAPI integration service** owns everything clinical and
  stateful: HL7 → FHIR mapping, FHIR validation, the idempotency ledger,
  retry/dead-letter logic, the HIPAA audit trail, and the HaH domain records.
  It is just another Python service in the existing Azure stack, so it deploys,
  scales, and is observed the same way as the rest of the platform.

This keeps the per-site Epic idiosyncrasies (different MRN OIDs, available
resources, interface specs) absorbed at well-tested boundaries rather than
scattered through Mirth JavaScript.

## Component view

```mermaid
flowchart LR
    subgraph Epic["Health System (Epic)"]
        E1[Bridges / Interconnect\nHL7 v2 ADT/ORU/ORM]
        E2[FHIR R4 endpoint\nOAuth2 / SMART]
    end

    subgraph Edge["Integration Layer"]
        M[Mirth Connect\nMLLP 6661 + ACK]
        S[Integration Service\nFastAPI]
        DB[(PostgreSQL\nlog / dedup / DLQ\naudit / episodes)]
        F[(HAPI FHIR\n= Epic FHIR in prod)]
        P[Prometheus]
    end

    subgraph Platform["HaH Platform"]
        API[Care Coordination API\nPython]
        UI[React UI]
    end

    E1 -- MLLP --> M
    M -- "ACK" --> E1
    M -- "HTTP POST raw HL7" --> S
    S <--> DB
    S -- "create/read FHIR" --> F
    S -- "outbound: Observation write\n(SMART backend OAuth2)" --> E2
    S -- /metrics --> P
    API <--> DB
    API --> UI
```

## Inbound admit sequence (the wired flow)

```mermaid
sequenceDiagram
    participant Epic
    participant Mirth
    participant Svc as Integration Service
    participant DB
    participant FHIR

    Epic->>Mirth: ADT^A01 (MLLP)
    Mirth-->>Epic: ACK (AA)
    Mirth->>Svc: POST /hl7/adt (raw HL7)
    Svc->>Svc: parse -> IR
    Svc->>DB: log message
    Svc->>DB: dedup check (MSH-10)
    alt duplicate
        DB-->>Svc: already processed
        Svc-->>Mirth: 200 {status: duplicate}
    else new
        Svc->>FHIR: conditional-create Patient (If-None-Exist: MRN)
        FHIR-->>Svc: Patient/{id}
        Svc->>FHIR: create Encounter + Condition
        Svc->>DB: open CareEpisode (active)
        Svc->>DB: audit events (MRN hashed)
        Svc->>DB: mark processed
        Svc-->>Mirth: 200 {status: admitted}
    end
```

## Outbound vitals sequence (platform → Epic)

```mermaid
sequenceDiagram
    participant Plat as HaH Platform
    participant Svc as Integration Service
    participant FHIR as Epic FHIR

    Plat->>Svc: POST /hl7/oru (ORU^R01 vitals)
    Svc->>Svc: parse OBX -> ObservationIR[]
    Svc->>Svc: dedup check (MSH-10)
    Svc->>FHIR: GET Patient?identifier=MRN
    FHIR-->>Svc: Patient/{id}
    loop each OBX (HR, BP, SpO2)
        Svc->>FHIR: POST Observation (vital-signs)
        Svc->>Svc: audit + retry on transient
    end
    Svc-->>Plat: 200 {results_written, observation_refs}
```

## Trigger-event handling

| Event | Meaning | Handler | Effect |
|-------|---------|---------|--------|
| A01 / A04 | Admit / register | `_admit` | Create Patient + Encounter + Condition + CarePlan, open CareEpisode (**fully wired**) |
| A03 | Discharge | `_discharge` | Close the CareEpisode |
| A08 | Update demographics | `_update_demographics` | Conditional-create → patch Patient |
| ORU^R01 | Vitals/results (outbound) | `process_oru` | **Fully wired:** resolve patient by MRN → map OBX → write FHIR Observations to Epic |
| ORM^O01 | Orders | *documented, stubbed* | Map to ServiceRequest |

See [interface-spec.md](interface-spec.md) for field-level mappings.

## Reliability model

- **No drops:** every inbound message is logged before processing; failures are
  parked in `dead_letter` for replay, never silently lost.
- **No duplicates:** the `processed_ids` table enforces idempotency on MSH-10.
  A re-sent message short-circuits before any FHIR write. The FHIR layer adds a
  second guard via conditional create (`If-None-Exist` on MRN).
- **Transient failures** (FHIR 5xx, network) are retried with exponential
  backoff; permanent failures (malformed HL7, 4xx) go straight to the DLQ and
  the source is NACKed so Epic stops resending.

In production the in-process retry is replaced by a durable queue (Azure Service
Bus) so redelivery survives a service restart — see [runbook.md](runbook.md).

## Why FHIR R4B

`fhir.resources` exposes the R4 line as **R4B**, the maintenance release that
Epic's R4 endpoints and the US Core profiles align to. Resources are validated
on construction (pydantic), so a bad mapping fails loudly in our service rather
than at the FHIR server.

## Future extensibility

The parser emits an EHR-agnostic intermediate representation (IR); the FHIR
mappers consume the IR, not raw HL7. A Cerner/Oracle Health or MEDITECH feed can
reuse the entire FHIR + persistence + audit path by emitting the same IR — the
only new code is a vendor-specific parser.
