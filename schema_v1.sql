-- FitnessBench shared-device PostgreSQL schema draft, 7 November 2026.
-- Design artifact only: not applied to any database. See ARCHITECTURE.md.
-- UUIDs are supplied by the client/API. Migrations may refine names and policies.

CREATE TABLE users (
    id uuid PRIMARY KEY,
    auth_subject text NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE devices (
    id uuid PRIMARY KEY,
    hardware_id text NOT NULL UNIQUE,
    display_name text NOT NULL,
    claim_code_hash text,
    claimed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT claim_state CHECK (
        (claimed_at IS NULL AND claim_code_hash IS NOT NULL)
        OR (claimed_at IS NOT NULL AND claim_code_hash IS NULL)
    )
);

CREATE TABLE device_memberships (
    device_id uuid NOT NULL REFERENCES devices(id),
    user_id uuid NOT NULL REFERENCES users(id),
    role text NOT NULL CHECK (role IN ('manager', 'member')),
    granted_at timestamptz NOT NULL DEFAULT now(),
    revoked_at timestamptz,
    granted_by uuid REFERENCES users(id),
    revoked_by uuid REFERENCES users(id),
    PRIMARY KEY (device_id, user_id),
    CONSTRAINT membership_dates CHECK (revoked_at IS NULL OR revoked_at >= granted_at)
);

CREATE INDEX active_memberships_by_user
    ON device_memberships (user_id, device_id)
    WHERE revoked_at IS NULL;

CREATE TABLE device_invites (
    id uuid PRIMARY KEY,
    device_id uuid NOT NULL REFERENCES devices(id),
    code_hash text NOT NULL UNIQUE,
    role text NOT NULL DEFAULT 'member' CHECK (role = 'member'),
    expires_at timestamptz NOT NULL,
    used_at timestamptz,
    redeemed_by uuid REFERENCES users(id),
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE sessions (
    id uuid PRIMARY KEY,
    device_id uuid NOT NULL REFERENCES devices(id),
    participant_user_id uuid NOT NULL REFERENCES users(id),
    exercise_type text NOT NULL DEFAULT 'push_up' CHECK (exercise_type = 'push_up'),
    state text NOT NULL CHECK (state IN ('collecting', 'uploading', 'finalized', 'interrupted')),
    mount_snapshot_json jsonb NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    collection_ended_at timestamptz,
    client_collection_ended_at timestamptz,
    stop_received_at timestamptz,
    stop_reason text,
    collection_deadline_at timestamptz NOT NULL,
    upload_deadline_at timestamptz,
    data_revision bigint NOT NULL DEFAULT 0 CHECK (data_revision >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, device_id),
    CONSTRAINT session_time_order CHECK (
        collection_deadline_at > started_at
        AND (collection_ended_at IS NULL OR collection_ended_at >= started_at)
        AND (upload_deadline_at IS NULL OR upload_deadline_at > started_at)
    )
);

CREATE UNIQUE INDEX one_collecting_session_per_device
    ON sessions (device_id)
    WHERE state = 'collecting';

CREATE INDEX sessions_for_participant
    ON sessions (participant_user_id, started_at DESC, id);

CREATE TABLE device_runs (
    id uuid PRIMARY KEY,
    device_id uuid NOT NULL REFERENCES devices(id),
    run_token text NOT NULL,
    firmware_version text NOT NULL,
    filter_version text NOT NULL,
    protocol_version integer NOT NULL CHECK (protocol_version > 0),
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (device_id, run_token),
    UNIQUE (id, device_id)
);

CREATE TABLE ingest_batches (
    session_id uuid NOT NULL REFERENCES sessions(id),
    batch_id uuid NOT NULL,
    body_hash text NOT NULL,
    data_revision bigint NOT NULL CHECK (data_revision >= 0),
    new_sample_count integer NOT NULL CHECK (new_sample_count >= 0),
    duplicate_count integer NOT NULL CHECK (duplicate_count >= 0),
    new_event_count integer NOT NULL CHECK (new_event_count >= 0),
    committed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, batch_id)
);

CREATE TABLE measurements (
    device_run_id uuid NOT NULL,
    sequence bigint NOT NULL CHECK (sequence >= 0),
    device_id uuid NOT NULL,
    session_id uuid NOT NULL,
    connection_id uuid NOT NULL,
    device_uptime_ms bigint NOT NULL CHECK (device_uptime_ms >= 0),
    status text NOT NULL CHECK (status IN ('valid', 'no_echo', 'invalid_echo')),
    raw_distance_mm integer,
    filtered_distance_mm integer,
    filtered_held boolean NOT NULL DEFAULT false,
    phone_received_at timestamptz NOT NULL,
    phone_elapsed_ms bigint NOT NULL CHECK (phone_elapsed_ms >= 0),
    ingest_revision bigint NOT NULL CHECK (ingest_revision >= 0),
    ingested_at timestamptz NOT NULL DEFAULT now(),
    payload_hash text NOT NULL,
    PRIMARY KEY (device_run_id, sequence),
    FOREIGN KEY (device_run_id, device_id) REFERENCES device_runs(id, device_id),
    FOREIGN KEY (session_id, device_id) REFERENCES sessions(id, device_id),
    CONSTRAINT measurement_status_shape CHECK (
        (status = 'valid' AND raw_distance_mm IS NOT NULL AND raw_distance_mm > 0)
        OR (status IN ('no_echo', 'invalid_echo') AND raw_distance_mm IS NULL)
    ),
    CONSTRAINT filtered_value_shape CHECK (
        filtered_distance_mm IS NULL OR filtered_distance_mm > 0
    ),
    CONSTRAINT held_value_shape CHECK (
        NOT filtered_held OR (status <> 'valid' AND filtered_distance_mm IS NOT NULL)
    )
);

CREATE INDEX measurements_for_session_time
    ON measurements (session_id, device_run_id, device_uptime_ms);

CREATE INDEX measurements_for_session_revision
    ON measurements (session_id, ingest_revision);

CREATE TABLE collector_events (
    event_id uuid PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES sessions(id),
    connection_id uuid,
    event_type text NOT NULL CHECK (event_type IN (
        'ble_connected', 'ble_disconnected', 'page_hidden', 'page_resumed',
        'storage_error', 'collector_restarted'
    )),
    phone_occurred_at timestamptz NOT NULL,
    phone_elapsed_ms bigint NOT NULL CHECK (phone_elapsed_ms >= 0),
    details_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    ingest_revision bigint NOT NULL CHECK (ingest_revision >= 0),
    ingested_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX collector_events_for_session_revision
    ON collector_events (session_id, ingest_revision);

CREATE TABLE session_state_events (
    id uuid PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES sessions(id),
    from_state text,
    to_state text NOT NULL,
    reason text NOT NULL,
    actor_user_id uuid REFERENCES users(id),
    occurred_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX session_state_events_for_session
    ON session_state_events (session_id, occurred_at);

CREATE TABLE analysis_runs (
    id uuid PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES sessions(id),
    input_revision bigint NOT NULL CHECK (input_revision >= 0),
    algorithm_version text NOT NULL,
    parameters_json jsonb NOT NULL,
    parameters_hash text NOT NULL,
    status text NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
    started_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    UNIQUE (session_id, input_revision, algorithm_version, parameters_hash)
);

CREATE TABLE rep_candidates (
    id uuid PRIMARY KEY,
    analysis_run_id uuid NOT NULL REFERENCES analysis_runs(id),
    device_run_id uuid NOT NULL REFERENCES device_runs(id),
    start_device_uptime_ms bigint NOT NULL CHECK (start_device_uptime_ms >= 0),
    end_device_uptime_ms bigint NOT NULL CHECK (end_device_uptime_ms >= start_device_uptime_ms),
    decision text NOT NULL CHECK (decision IN ('accepted', 'rejected', 'indeterminate')),
    reason_flags_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    evidence_json jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX rep_candidates_for_analysis
    ON rep_candidates (analysis_run_id, start_device_uptime_ms);

CREATE TABLE reports (
    id uuid PRIMARY KEY,
    analysis_run_id uuid NOT NULL UNIQUE REFERENCES analysis_runs(id),
    status text NOT NULL CHECK (status IN ('usable', 'limited', 'insufficient_data')),
    rep_count integer CHECK (rep_count IS NULL OR rep_count >= 0),
    quality_metrics_json jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    superseded_at timestamptz,
    CONSTRAINT insufficient_count_unknown CHECK (
        status <> 'insufficient_data' OR rep_count IS NULL
    )
);

-- Transactional application rules not expressible as simple table checks:
-- 1. Claim/redeem codes are hashed, single-use, and rate-limited.
-- 2. Start locks the device row, expires a prior overdue collecting session,
--    checks active membership, and inserts the session in one transaction.
-- 3. Ingestion and finalization lock the session row. A batch increments
--    data_revision once only when it inserts new measurements/events.
-- 4. Existing sample/event identity with a different payload or session is
--    rejected, never treated as an idempotent retry.
-- 5. One active manager must remain; access and report reads are checked
--    against authenticated identity in the API.
-- 6. Client-supplied times, firmware metadata, and claim of physical origin
--    are not trusted as proof of device authenticity.
