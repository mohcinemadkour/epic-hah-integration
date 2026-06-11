# Epic Connectivity & Go-Live

What changes between the local stack and a real health-system Epic connection,
and how to navigate Epic's developer program (current as of 2026).

## The program has been renamed — App Orchard is gone

The job posting references "App Orchard / Connection Hub," but App Orchard no
longer exists. The current structure:

- **Epic Showroom** — the public-facing marketplace (the old App Orchard
  gallery) where health systems discover integration-ready apps.
- **Connection Hub** — the technical backend where you register products,
  manage OAuth2 client IDs, and access the sandbox. A Connection Hub *listing*
  requires at least one live customer connection and is optional — it adds
  discoverability but is not a technical prerequisite for connecting.
- **Vendor Services** — the (paid) tier providing expanded sandboxes, test
  harnesses, tutorials, and support; effectively the official route for
  production integrations.
- **open.epic / fhir.epic.com** — the free, vendor-neutral entry point with
  public docs, the sandbox, and self-service app registration. Epic is
  vendor-neutral: no special relationship is required to build or deploy.

Practical note for the founders: start Vendor Services registration on day one,
not after the build — review queues are backlogged and run weeks long.

## Authentication: SMART Backend Services

This integration is a backend/system-to-system app, so it uses OAuth2
`client_credentials` with a **signed JWT assertion** (no client secret on the
wire):

1. Generate an RSA key pair; publish the public key as a JWKS and register it in
   Connection Hub against your client id.
2. The engine builds a short-lived JWT (`RS384`, ≤5 min) and POSTs it to Epic's
   token endpoint as `client_assertion`.
3. Epic returns a ~1-hour bearer token, cached until expiry.

Implementation: [`app/fhir_layer/smart_auth.py`](../integration-service/app/fhir_layer/smart_auth.py).
The local stack uses HAPI FHIR with auth disabled; flip `use_epic_auth=True` on
the `FhirClient` and point `FHIR_BASE_URL` at the site's endpoint to go live.

## Every Epic is configured differently

There is no single "Epic integration." Per site, expect different:
- FHIR base URL,
- MRN assigning authority / system OID (set `mappers.MRN_SYSTEM`),
- set of locally available FHIR resources and custom SmartData elements,
- IT governance and approval chain.

Treat the per-site values as configuration, never hard-code beyond the example
OID in the mapper.

## Realistic timelines (industry, 2026)

- Read-only FHIR, single site: ~2–4 months to go-live.
- Bidirectional with write access: ~6–10 months.
- HL7 v2 + FHIR event-driven (this design): ~8–14 months.

These include Vendor Services review, per-site IT governance, vendor test
environment testing, and UAT — not just development. Each additional site adds
configuration + governance overhead.

## FHIR scope

Epic maintains one of the largest FHIR API portfolios of any major EHR
(hundreds of R4 APIs across dozens of resources). For this platform the core
set is Patient, Encounter, Condition, Observation, and CarePlan — all available
on R4 endpoints. The sandbox at fhir.epic.com is the place to validate resource
shapes before a customer connection.
