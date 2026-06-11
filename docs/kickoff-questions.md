# Engagement Kickoff — Questions & Discussion Plan

A working agenda for the first conversations. Three audiences, three agendas —
run them in this order: **founders** (scope, contracts, environment) → **health-system
Epic analysts + IT** (technical reality, per site) → **clinical operations**
(what data actually matters). Don't combine them; analysts rathole on transport
while founders care about timeline.

Bring the prototype and `interface-spec.md` to every call. Demo the live
pipeline early to settle architecture in minutes instead of slides, and use the
interface spec as a draft mapping the analysts mark up.

---

## A note on HIPAA & SOC 2 (say this out loud)

Neither is a property of the code — both are properties of the organization and
its environment.

- **HIPAA:** the integration layer implements the §164.312 *technical
  safeguards* (access control, audit controls, integrity, transmission
  security). Full HIPAA compliance lives in the BAA, the Azure environment,
  governance, breach procedures, and training — owned by the platform.
- **SOC 2:** not a checkbox but an independent audit over a time window
  (Type I = design at a point in time; Type II = operating effectiveness over
  6–12 months). A prototype cannot "be SOC 2 compliant." It can be **SOC 2-ready**:
  produce the evidence the audit consumes (audit trail, DLQ accounting, scoped
  OAuth, hardened containers — see `security-hipaa.md`).

Correct phrasing: "implements HIPAA technical safeguards" and "designed to
produce SOC 2 evidence," never "HIPAA/SOC 2 compliant."

---

## 1. Founders — scope, compliance, environment

- Is the BAA with each health-system partner signed, or in flight? (Gates everything.)
- SOC 2 — Type I or II? Which Trust Services Criteria are in scope, is an auditor
  engaged, and is this integration inside the audit boundary?
- Azure landing zone — existing HIPAA controls, who owns infra, is there a
  security/compliance lead I'd work with?
- How many health systems, which Epic builds, any Community Connect arrangements?
- What does "bidirectional" mean to you beyond vitals — orders, notes,
  flowsheet data written back?
- Is Mirth a hard requirement, or are you open to the hybrid (Mirth + Python)
  I've prototyped?
- Expected message volume, latency SLAs, and the clinical impact of a delayed
  message?
- Contract logistics: 3–6 month scope boundaries, success criteria for the
  contract-to-hire conversion, rate, availability.

## 2. Health-system Epic analysts / IT — technical reality (per site)

- Which interfaces are available — HL7 v2 feeds (ADT, ORU, ORM?) via
  Bridges/Interconnect, and/or a FHIR R4 endpoint? Which resources, US Core?
- What is this site's MRN assigning authority / system OID? (Drives my
  conditional-create matching.)
- App registration path — on Vendor Services? Is backend OAuth (SMART Backend
  Services) supported, and can I get sandbox access?
- Transport and termination — site-to-site VPN, MLLPS/TLS, IP allowlisting?
- Do you permit an external system *writing* Observations / orders into Epic,
  and what is the review/governance for that?
- Is there a non-prod / POC environment, and what's the timeline to access it?
- Your interface-spec format, change-control process, and go-live/UAT
  expectations — who signs off?

## 3. Clinical operations — what data actually matters

- Which clinical data drives the Hospital-at-Home workflow — which vitals, what
  thresholds trigger action?
- What must flow back to Epic for the legal medical record and for billing?
- Order workflows — what orders, who places them, expected round-trip?
- Do you model the care plan in Epic CarePlan or elsewhere?
- If a message is delayed or fails, what's the patient-safety impact? (This sets
  the real SLA and alerting thresholds — not an engineering guess.)

---

## Running the engagement

- **Anchor on the prototype + interface spec.** Live demo aligns architecture
  fast; the spec gives analysts something concrete to correct.
- **Build a per-site config checklist from day one** — FHIR base URL, MRN OID,
  available resources, transport. That checklist *is* the project plan, because
  every Epic is configured differently and the variance is where timelines die.
- **Push Epic-side access early.** Vendor Services registration and POC-environment
  access are the long pole; request them in the first technical session.
- **Sequence the work:** confirm BAA + environment → per-site interface spec →
  inbound ADT in POC → outbound writes → monitoring/alerting wiring → go-live UAT.
