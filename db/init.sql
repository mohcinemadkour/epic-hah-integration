-- Schema for the Epic <-> Hospital-at-Home integration store.
-- The application also auto-creates these via SQLAlchemy metadata on startup;
-- this file documents the contract and adds operational indexes for the
-- monitoring/troubleshooting queries in the runbook.

CREATE TABLE IF NOT EXISTS message_log (
    id               SERIAL PRIMARY KEY,
    control_id       VARCHAR(64)  NOT NULL,
    trigger_event    VARCHAR(8),
    sending_facility VARCHAR(64),
    status           VARCHAR(24)  DEFAULT 'received',
    attempts         INTEGER      DEFAULT 0,
    error            TEXT,
    received_at      TIMESTAMPTZ  DEFAULT now(),
    updated_at       TIMESTAMPTZ  DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_message_log_control_id ON message_log (control_id);
CREATE INDEX IF NOT EXISTS ix_message_log_status     ON message_log (status);

CREATE TABLE IF NOT EXISTS processed_ids (
    id           SERIAL PRIMARY KEY,
    control_id   VARCHAR(64) NOT NULL,
    processed_at TIMESTAMPTZ DEFAULT now(),
    CONSTRAINT uq_control_id UNIQUE (control_id)   -- dedup guarantee
);

CREATE TABLE IF NOT EXISTS dead_letter (
    id          SERIAL PRIMARY KEY,
    control_id  VARCHAR(64),
    raw_message TEXT NOT NULL,
    error       TEXT,
    failed_at   TIMESTAMPTZ DEFAULT now(),
    replayed    INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_dead_letter_replayed ON dead_letter (replayed);

CREATE TABLE IF NOT EXISTS audit_event (
    id                SERIAL PRIMARY KEY,
    occurred_at       TIMESTAMPTZ DEFAULT now(),
    actor             VARCHAR(64),
    action            VARCHAR(32),
    resource_type     VARCHAR(32),
    resource_ref      VARCHAR(96),
    patient_mrn_hash  VARCHAR(64),   -- SHA-256, never the raw MRN
    source_control_id VARCHAR(64),
    outcome           VARCHAR(16)
);
CREATE INDEX IF NOT EXISTS ix_audit_occurred_at ON audit_event (occurred_at);
CREATE INDEX IF NOT EXISTS ix_audit_mrn_hash    ON audit_event (patient_mrn_hash);

CREATE TABLE IF NOT EXISTS care_episode (
    id                  SERIAL PRIMARY KEY,
    patient_fhir_ref    VARCHAR(96),
    encounter_fhir_ref  VARCHAR(96),
    careplan_fhir_ref   VARCHAR(96),
    status              VARCHAR(24) DEFAULT 'enrolling',
    admit_diagnosis     VARCHAR(255),
    created_at          TIMESTAMPTZ DEFAULT now(),
    updated_at          TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_care_episode_patient ON care_episode (patient_fhir_ref);
CREATE INDEX IF NOT EXISTS ix_care_episode_status  ON care_episode (status);
