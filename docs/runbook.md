# Runbook

Operating the integration layer: what to watch, what fires, and how to recover.

## Health & monitoring

| Signal | Where | Healthy |
|--------|-------|---------|
| Liveness | `GET /health` | `{"status":"ok"}` |
| Throughput | `hoh_messages_received_total` | rises with admit volume |
| Success rate | `hoh_messages_processed_total / received` | ≈ 1.0 |
| Duplicates | `hoh_messages_duplicate_total` | low, non-zero is normal (Epic resends) |
| Failures | `hoh_messages_failed_total{reason}` | flat |
| DLQ depth | `hoh_dead_letter_queue_size` | 0 |
| FHIR latency | `hoh_fhir_write_seconds` | p95 < 1s |

## Alerts (Prometheus → on-call)

```
# any dead letters
hoh_dead_letter_queue_size > 0                      for 5m   -> page
# failure spike
rate(hoh_messages_failed_total[5m]) > 0.1           for 10m  -> page
# Epic FHIR slow/unreachable
histogram_quantile(0.95, hoh_fhir_write_seconds) > 3 for 10m -> warn
# silence = a dropped interface (no messages when there should be)
rate(hoh_messages_received_total[15m]) == 0         for 30m  -> warn (business hours)
```

## Common incidents

### Dead letters appearing
1. `GET /ops/dead-letters` — read the `error` field.
2. Triage by error:
   - **FHIR validation / 4xx** → mapping or data issue; fix mapper, redeploy,
     then replay.
   - **Auth (401/403)** → Epic token expired or scope changed; check Key Vault
     key + Connection Hub registration.
   - **Connectivity / 5xx** → Epic endpoint or network; once recovered, replay.
3. Replay: `POST /ops/dead-letters/{id}/replay`. Replay is idempotent — the
   dedup ledger prevents a double-write if the original partially succeeded.

### Duplicate count climbing
Expected when Epic resends on a slow ACK. Confirm the engine is ACKing within
Mirth's timeout; if duplicates correlate with latency spikes, the engine is the
bottleneck, not Epic — scale out.

### "Messages not arriving"
1. Mirth Dashboard → is the channel deployed and the MLLP listener green?
2. `nc -z <mirth-host> 6661` from the Epic-side network.
3. Check Mirth's own error queue — a NACK from the engine (422/502) lands there.

### Patient created twice in FHIR
Should not happen: conditional create uses `If-None-Exist: identifier=<sys>|<mrn>`.
If it does, the site's MRN system OID in `mappers.MRN_SYSTEM` is wrong or the
feed's assigning authority differs — confirm with the Epic analyst.

## Production hardening checklist (go-live gates)

- [ ] Replace in-process retry with **Azure Service Bus** (durable redelivery).
- [ ] Encrypt `dead_letter.raw_message` (contains raw PHI).
- [ ] MLLPS/TLS on the Epic ↔ Mirth link; confirm with health-system IT.
- [ ] Key Vault + managed identity for the Epic signing key and DB creds.
- [ ] Per-site config (FHIR base URL, MRN OID, facility codes) externalized.
- [ ] Load test at expected admit volume; set HPA on the engine.
- [ ] Backup/restore tested for the audit table (retention per BAA).
