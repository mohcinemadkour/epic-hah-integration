"""Operational metrics, exposed at /metrics for Prometheus scrape.

These are the signals the runbook's alerts fire on: message throughput,
processing errors, dead-letter growth, and FHIR write latency.
"""
from prometheus_client import Counter, Histogram, Gauge

messages_received = Counter(
    "hoh_messages_received_total", "Inbound HL7 messages", ["trigger"])
messages_processed = Counter(
    "hoh_messages_processed_total", "Successfully processed messages", ["trigger"])
messages_duplicate = Counter(
    "hoh_messages_duplicate_total", "Messages skipped as duplicates")
messages_failed = Counter(
    "hoh_messages_failed_total", "Messages that failed processing", ["reason"])
dead_letters = Gauge(
    "hoh_dead_letter_queue_size", "Current dead-letter queue depth")
fhir_write_latency = Histogram(
    "hoh_fhir_write_seconds", "FHIR write round-trip latency", ["resource"])
