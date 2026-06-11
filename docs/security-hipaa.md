# Security, HIPAA & SOC 2

How the integration layer satisfies the posting's "HIPAA-compliant data
handling… encryption in transit, audit logging, minimum necessary access," and
the SOC 2 evidence expectations.

## HIPAA technical safeguards

### Encryption in transit
- **Epic ↔ Mirth:** MLLP over a site-to-site VPN or TLS-wrapped MLLP (MLLPS).
  Health systems typically require the connection to terminate inside their
  network perimeter.
- **Mirth ↔ engine, engine ↔ FHIR, engine ↔ DB:** TLS 1.2+. In the local stack
  these run on the Docker network; in Azure they are private-endpoint / mTLS.
- **At rest:** Postgres on Azure uses TDE; secrets in Key Vault.

### Minimum necessary
- SSN (`PID-19`) is parsed but **never written** to the outbound FHIR resource
  or the platform — enforced in `mappers.to_patient` and asserted by a test.
- FHIR scopes are narrow: `system/Patient.read system/Observation.write`, not
  blanket access.
- The audit table stores a **salted SHA-256 hash of the MRN**, not the raw MRN,
  so the audit log is not itself a fresh PHI store while still supporting
  "show every access for this patient."

### Audit logging
Every create/read/update against PHI writes an immutable `audit_event` row:
actor (service principal), action, resource type + reference, hashed MRN, the
source message control id, and outcome. This is the spine of both HIPAA access
accounting and SOC 2 evidence. Failures are audited too (outcome = `failure`).

### Access control
- The engine authenticates to Epic as a **registered backend service** using a
  signed JWT assertion (no shared secret on the wire); the private key lives in
  Key Vault and pairs with the JWKS registered in Connection Hub.
- The container runs as a non-root user (uid 10001) with no shell tooling.

## SOC 2 evidence this design produces

| Trust Services criterion | Evidence emitted |
|--------------------------|------------------|
| CC6 (logical access) | OAuth2 backend tokens, scoped FHIR access, non-root containers |
| CC7 (system operations) | `/metrics`, Prometheus alerts, dead-letter audit trail |
| CC7.3 (incident handling) | DLQ + replay endpoint with audit of every replay |
| Processing integrity | dedup ledger + conditional create = exactly-once effect |
| Confidentiality | TLS everywhere, MRN hashing, minimum-necessary field mapping |

## What is NOT in the prototype (and how to close it)

- **Token/secret management** is via env + mounted key file locally; production
  uses Azure Key Vault references and managed identity.
- **mTLS between services** is assumed at the platform mesh layer, not coded here.
- **Field-level encryption** of the `dead_letter.raw_message` column (it contains
  raw PHI) should be enabled before any non-local deployment — flagged in the
  runbook as a go-live gate.
