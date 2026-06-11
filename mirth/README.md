# Mirth Connect channels

`channels/ADT_Inbound_Epic_to_IntegrationAPI.xml` is the inbound ADT pipeline:

```
Epic  --MLLP/TCP 6661-->  Mirth (frame + ACK)  --HTTP POST-->  integration-service:8000/hl7/adt
```

Mirth owns the wire concerns the Python engine should not: MLLP framing
(`<VT>...<FS><CR>`), connection management, and the HL7 ACK back to Epic.
The engine owns clinical mapping, FHIR writes, dedup, audit, and persistence.

## Importing

1. Open Mirth Connect Administrator (https://localhost:8443, admin/admin on first run).
2. Channels -> Import Channel -> select the XML.
3. Deploy.

> **Note:** This export is structurally faithful to the 4.5.2 schema but has not
> been round-tripped through a live server. Import it once on your actual 4.5.2
> instance; if it rejects any property, re-create the two connectors in the GUI
> (TCP Listener on 6661 + HTTP Sender to the engine) — about 5 minutes — and
> re-export to get a canonical copy. 4.5.2 is the last open-source release;
> 4.6+ is commercial-only.

## Why hybrid (Mirth + Python) and not Mirth-only

Mirth's JavaScript transformers can build FHIR, but the mapping logic, FHIR
validation, retries, dedup ledger, and HIPAA audit are far easier to unit-test
and evolve in Python — and the platform's backend is already Python/Azure, so
the engine deploys as just another service. Mirth stays thin: the part it is
best at (HL7 transport + ACK + monitoring of interfaces).
