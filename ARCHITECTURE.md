# FitnessBench: canonical shared-device architecture

Status: design specification, 7 November 2026. [BUILD_PLAN.md](BUILD_PLAN.md) is the current implementation order and selects a lean eight-table first migration. The larger schema below and [schema_v1.sql](schema_v1.sql) remain design references, not migrations to apply. This document supersedes the single-owner schema in [SYSTEM_ARCHITECTURE.md](SYSTEM_ARCHITECTURE.md) and the earlier endpoint sketch in [PROJECT_PLAN.md](PROJECT_PLAN.md). The firmware, phone collector, session/upload API, and conservative report flow are implemented; validated rep counting and the end-to-end pilot remain future work.

## Scope and assumptions

- Several registered people may use **one physical Nano/sensor**, in separate sessions. One participant owns each push-up session and its report. Simultaneous people cannot be identified by one distance sensor.
- One device has **at most one collecting session** at a time. Previous sessions may still be uploading or under analysis while another person starts collecting.
- The first collector is an Android Chrome PWA used in the foreground. If screen-lock/background collection or iPhone BLE collection is required, replace the collector with a native app; keep the protocol and server contracts. See [PWA constraints](PROJECT_PLAN.md#can-the-phone-be-a-pwa).
- Starting a session requires internet access, so the server can reserve the shared device. An already started session may collect and queue data while the internet is down. This is a deliberate simplicity trade-off.
- Push-ups are the only exercise in v1. A rep count is shown only after sensor placement and the counting algorithm pass labeled-trace validation. A report can instead say `insufficient_data`.
- Proposed stack: Arduino C++/ArduinoBLE; React/TypeScript PWA with Web Bluetooth and IndexedDB; FastAPI/Python; PostgreSQL. Node runs the PWA build, not a second API. Cloud hosting is optional until a remote pilot.

## Problem and non-negotiable invariants

A single-user design might put `owner_user_id` on `devices` and use it for every report. With a shared device, that would either block other people or expose one person's workout to everyone who can use the board. A second problem appears when two phones start sessions at once: each might attribute the same stream to a different person. Finally, a user can stop while offline, leaving the server thinking the device is occupied.

**Invariants:**

1. Device access grants permission to start a session; it does **not** grant access to other participants' reports.
2. A session has exactly one participant and one device. The signed-in collector is the participant in v1. A coach-operated session needs a later, explicit consent model.
3. Only one session per device has state `collecting`. This is enforced by PostgreSQL, not only by a UI check.
4. Each received measurement has a stable `(device_run_id, sequence)` identity. The same identity with different content or session is an error.
5. A stopped, timed-out, or interrupted session releases the device for the next participant. Uploading and reporting do not hold the physical device lock.
6. `no_echo`, `invalid_echo`, missing notification, and zero distance are distinct. Missing evidence never becomes “no movement.”
7. Raw measurements and report inputs are immutable. New data or a new algorithm creates a new report revision.
8. Local queued records remain associated with the account that collected them. Logging in as another person must never upload the first person's queue under the second identity.

## End-to-end architecture

```mermaid
flowchart LR
  Sensor[Ultrasonic sensor] --> Nano[Nano BLE firmware]
  Nano -->|versioned GATT notifications| Browser[Android Chrome PWA collector]
  Browser -->|transaction| Local[(IndexedDB per account)]
  Local -->|HTTPS batch retry| API[FastAPI monolith]
  API --> DB[(PostgreSQL)]
  DB --> Analyze[Versioned push-up analysis]
  Analyze --> DB
  API -->|report API| Browser
```

The Nano measures and classifies each ping; it does not identify a user or count reps. The PWA binds the stream to the authenticated participant's active session, persists it, and retries uploads. The API owns access control, session reservation, duplicate-safe ingestion, and versioned report generation. The database is the server source of truth. The PWA shows a provisional live distance and a server report, with upload and freshness states visible.

### Device identity and membership

The firmware exposes a stable `hardware_id` in a BLE metadata characteristic; do not use a BLE address as the database key. A one-time claim code is provisioned for each device and stored as a hash on the server. A manager claims it, then invites members. A member can see the device and start their **own** session. Managers can add/remove members and see device availability, but cannot see members' reports by default. A participant retains access to their own historical reports after device membership is removed, subject to the product's retention policy.

For this prototype, a server-verified account plus physical proximity to the BLE device is adequate. A copied `hardware_id` alone is not proof that a real Nano produced a measurement. If reports become consequential, add a device-authentication protocol rather than treating BLE names/addresses as secrets.

### Session state and shared-device contention

```text
collecting --stop--> uploading --finalize--> finalized
     |                  |                     |
     +--timeout--------> interrupted          +--late input--> new report revision
```

`collecting` reserves the device. The start endpoint locks the device row, expires a stale collecting session if its deadline has passed, and inserts a new session. A partial unique index on `sessions(device_id) WHERE state = 'collecting'` is a second guard against a race. PostgreSQL supports unique partial indexes and row locks. [Partial indexes](https://www.postgresql.org/docs/current/indexes-partial.html), [row locks](https://www.postgresql.org/docs/current/explicit-locking.html)

The initial session limit is 30 minutes (a policy value to confirm); `collection_deadline_at` is set at start. The phone tries to stop earlier. If it goes offline while stopping, its stop intent remains in IndexedDB, and the device appears busy to others until the stop reaches the server or the deadline expires. On expiry, the old session becomes `interrupted`, the next person may start, and the old participant can still upload queued samples within a bounded upload grace period. A manager may explicitly interrupt a stuck session, with an audit event and a visible warning to the participant. Do not silently steal a live session merely because a BLE scan finds the device.

The server reservation prevents two **server-recognized** collecting sessions. It cannot physically prevent an uncooperative or stale phone from connecting to BLE after its session expires. The PWA must check its deadline and stop labeling new data as part of the old session. If a late batch conflicts with a sample assigned to the new session, reject it and flag both sessions for review.

### Phone account switching

IndexedDB is origin-scoped, not automatically separated by signed-in user. Partition every local key by authenticated `user_id`; keep a single active collector tab per account/device. On logout, stop collection and show the pending upload count. Keep the pending records under the original account and upload them only when that same account signs in again. Never rewrite their `session_id` or participant. If the product must support several people sharing one phone offline, add an explicit local account-switch protocol and privacy review; that is outside v1.

## Measurement and time contract

The existing BLE string `distance N mm` is a bench format, not the server contract. Firmware v1 must emit one versioned outcome **for every ping** with `device_run_token`, monotonic `sequence`, `device_uptime_ms`, `status`, `raw_distance_mm` (valid only), `filtered_distance_mm` (display), and filter/firmware version metadata. The phone attaches `connection_id`, phone receive UTC, and phone monotonic elapsed time. The server attaches ingestion time and revision. A boot creates a new run token and resets the sequence; the firmware must use a run-token strategy tested for uniqueness. See [measurement contract](SYSTEM_ARCHITECTURE.md#measurement-contract-before-database-tables).

The phone can infer gaps only **between** received sequence values in one run. It cannot recover missing BLE data or know the size of an unbounded tail. The server never uses HTTP arrival order as exercise order. In analysis, use device uptime/sequence within a run and mark reboot/connection gaps. A filtered value retained after a failed ping is explicitly marked `filtered_held`; it is not a new valid raw measurement.

## PostgreSQL schema v1

This is the expanded logical schema considered during design. The complete unapplied SQL draft is [schema_v1.sql](schema_v1.sql); the excerpt below highlights critical constraints. The first migration will use the lean eight-table subset in [BUILD_PLAN.md](BUILD_PLAN.md#part-3--lean-database-and-fastapi-foundation). Identifiers are UUIDs generated by the client where offline retry needs stable identity and by the server elsewhere. Timestamps are `timestamptz`; device time is milliseconds since boot, not wall time.

| Table | Columns and keys | Purpose |
| --- | --- | --- |
| `users` | `id PK`, `auth_subject UNIQUE`, `created_at` | Local identity mapped from a verified managed-auth token. No client-supplied user ID is trusted. |
| `devices` | `id PK`, `hardware_id UNIQUE`, `display_name`, `claim_code_hash`, `claimed_at`, `created_at` | Physical shared board; claim code used once during enrollment. |
| `device_memberships` | `(device_id,user_id) PK`, `role` (`manager`/`member`), `granted_at`, `revoked_at`, `granted_by`, `revoked_by` | Many users can use one device. Only active membership grants a new session. Keep history rather than deleting a row. |
| `device_invites` | `id PK`, `device_id`, `code_hash`, `expires_at`, `used_at`, `created_by`, `redeemed_by` | One-time invitation to join a shared device. Hash the secret; never return it again after creation. |
| `sessions` | `id PK`, `device_id`, `participant_user_id`, `state`, `exercise_type='push_up'`, `mount_snapshot_json`, `started_at`, `collection_ended_at`, `client_collection_ended_at`, `stop_received_at`, `stop_reason`, `collection_deadline_at`, `upload_deadline_at`, `data_revision`, `created_at` | One participant's workout and device reservation. Server end time controls availability; client end time is untrusted timing evidence. Snapshot sensor placement so later edits cannot reinterpret old sessions. |
| `device_runs` | `id PK`, `(device_id,run_token) UNIQUE`, `firmware_version`, `filter_version`, `protocol_version`, `first_seen_at` | Sequence namespace across Nano reboots. |
| `ingest_batches` | `(session_id,batch_id) PK`, `body_hash`, `data_revision`, `new_sample_count`, `duplicate_count`, `committed_at` | Exact retry result and audit. Same batch ID with a different body is rejected. |
| `measurements` | `(device_run_id,sequence) PK`, `session_id`, `device_id`, `connection_id`, `device_uptime_ms`, `status`, `raw_distance_mm`, `filtered_distance_mm`, `filtered_held`, `phone_received_at`, `phone_elapsed_ms`, `ingest_revision`, `ingested_at`, `payload_hash` | Immutable measurement attempts received by a phone. Unique globally within a run, even if two users accidentally claim the same sample. |
| `collector_events` | `event_id PK`, `session_id`, `connection_id`, `event_type`, `phone_occurred_at`, `phone_elapsed_ms`, `details_json`, `ingest_revision` | BLE connect/disconnect, page hidden/resumed, storage error, and other collection evidence. |
| `session_state_events` | `id PK`, `session_id`, `from_state`, `to_state`, `reason`, `actor_user_id`, `occurred_at` | Server audit of start, stop, timeout, manager interrupt, and finalization. Distinct from phone-observed events. |
| `analysis_runs` | `id PK`, `session_id`, `input_revision`, `algorithm_version`, `parameters_json`, `parameters_hash`, `status`, `started_at`, `completed_at`, unique `(session_id,input_revision,algorithm_version,parameters_hash)` | Reproducible analysis of one immutable input revision. |
| `rep_candidates` | `id PK`, `analysis_run_id`, `device_run_id`, `start_device_uptime_ms`, `end_device_uptime_ms`, `decision`, `reason_flags_json`, `evidence_json` | Accepted, rejected, or indeterminate push-up cycles within one device run; derived, never raw. Reboot boundaries are gaps. |
| `reports` | `id PK`, `analysis_run_id UNIQUE`, `status`, `rep_count NULLABLE`, `quality_metrics_json`, `created_at`, `superseded_at` | User-visible conclusion with explicit evidence quality and revision history. |

Key SQL constraints (illustrative migration excerpt):

```sql
CREATE UNIQUE INDEX one_collecting_session_per_device
  ON sessions (device_id)
  WHERE state = 'collecting';

CREATE INDEX measurements_for_session_time
  ON measurements (session_id, device_run_id, device_uptime_ms);

ALTER TABLE measurements
  ADD CONSTRAINT measurement_status_shape CHECK (
    (status = 'valid' AND raw_distance_mm IS NOT NULL AND raw_distance_mm > 0)
    OR
    (status IN ('no_echo', 'invalid_echo') AND raw_distance_mm IS NULL)
  );

ALTER TABLE sessions
  ADD CONSTRAINT session_exercise_v1 CHECK (exercise_type = 'push_up');
```

Database foreign keys must ensure `measurements.device_id` equals both its `session.device_id` and `device_run.device_id` (for example, composite foreign keys with supporting unique keys). The API also validates this before insert. Index `(participant_user_id, started_at DESC)` for a user's history, `(device_id, state)` for availability, and `(session_id, ingest_revision)` for reproducible analysis. The last manager cannot be revoked without an explicit transfer or device retirement transaction.

**Why `data_revision`:** Ingestion locks the session row, increments `sessions.data_revision` once for a batch containing new samples/events, and stamps new rows with that revision. Finalization also locks the session row and records the current revision. Therefore a report at revision 7 can be reproduced from rows with `ingest_revision <= 7` even if late data creates revision 8. This is clearer than using server timestamps as a cutoff. Identical retries add no new rows and do not advance the revision.

**Why the device-run primary key:** `UNIQUE(session_id, sequence)` is insufficient when a Nano reboots or when multiple people share it. `(device_run_id, sequence)` identifies the physical attempt across all sessions. A conflicting payload or different session under that key is a data-integrity error, not a harmless retry. PostgreSQL unique constraints and conflict handling make this atomic. [PostgreSQL constraints](https://www.postgresql.org/docs/current/ddl-constraints.html), [INSERT conflict handling](https://www.postgresql.org/docs/current/sql-insert.html)

### PWA local schema

IndexedDB stores `local_sessions`, `local_measurements`, `local_events`, and `upload_batches`. Every record contains `account_id` and `session_id`. Measurements use the same `(device_id, run_token, sequence)` logical key as the server, plus upload state (`pending`, `acknowledged`, `permanent_error`). Persist before displaying as recorded. Batch upload and stop/finalize intents are retried after page restart. Browser storage quotas and eviction must be tested; unacknowledged records are never silently discarded.

## HTTP API v1

All routes use HTTPS and `/v1`. Except health, requests require a verified bearer token. The server derives `user_id` from that token. JSON numbers use millimetres and milliseconds as named; no implicit unit conversion. UUID fields are strings. All write operations return an error object such as `{"error":{"code":"DEVICE_BUSY","message":"Device has an active session"}}`. Use `400` malformed syntax, `401` missing/invalid authentication, `403` authenticated but not allowed, `404` hidden/not found resource, `409` state or identity conflict, `413` batch too large, `422` semantically invalid payload, `429` rate limit, and `5xx` transient server failure. The phone retries only transient failures and 429 with backoff.

### Enrollment and access

| Endpoint | Request | Success | Authorization and failure behavior |
| --- | --- | --- | --- |
| `POST /v1/devices/claim` | `{ "hardware_id": "FB-001", "claim_code": "...", "display_name": "Bench 1" }` | `201 {"device_id":"uuid","role":"manager"}` | One-time claim. Invalid/used code -> 409 or 422 without revealing secret validity in detail; rate-limit attempts. |
| `GET /v1/devices` | None | `200 {"devices":[{"id":"uuid","display_name":"Bench 1","role":"member","availability":"free"}]}` | Only active memberships. Availability is a snapshot; start is authoritative. |
| `POST /v1/devices/{device_id}/invites` | `{ "role":"member", "expires_in_minutes":60 }` | `201 {"invite_code":"one-time-secret","expires_at":"..."}` | Manager only. Code shown once, stored hashed. V1 does not allow manager invitations via this route without an explicit policy. |
| `POST /v1/device-invites/redeem` | `{ "invite_code":"..." }` | `200 {"device_id":"uuid","role":"member"}` | Signed-in user becomes member; duplicate redemption by same user is idempotent; expired/used invite fails. |
| `GET /v1/devices/{device_id}/members` | None | `200 {"members":[{"user_id":"uuid","role":"member"}]}` | Manager only; expose minimal identity. No report access follows from this endpoint. |
| `DELETE /v1/devices/{device_id}/members/{user_id}` | None | `204` | Manager only; cannot remove last manager. Revocation blocks *new* sessions. A current session follows an explicit interrupt policy rather than disappearing silently. |
| `POST /v1/sessions/{id}/interrupt` | `{ "reason":"device_handover" }` | `200 {"state":"interrupted"}` | Device manager only; records an audit event, releases device, and warns the participant on next sync. Idempotent retry returns the interrupted state. Does not erase queued data or a report. |

Device claim-code provisioning is an operator step for v1, not a public “create arbitrary hardware” endpoint. A code should be unique, one-time, and kept off BLE advertisements. The exact printed-label/provisioning mechanism is an implementation decision to validate with the physical board.

### Session lifecycle

| Endpoint | Request | Success | Rules |
| --- | --- | --- | --- |
| `POST /v1/sessions` | `{ "id":"client-uuid", "device_id":"uuid", "exercise_type":"push_up", "mount":{"position":"floor","target":"chest","distance_direction":"decreases_on_descent"} }` | `201 {"id":"uuid","state":"collecting","collection_deadline_at":"..."}`; identical retry -> `200` | Active device member only; online start; device row locked. Different request under same ID -> 409. Another collecting session -> `409 DEVICE_BUSY` with a safe availability hint, no other participant details. |
| `GET /v1/sessions/{id}` | None | `200 {"id":"uuid","state":"collecting","data_revision":4,"collection_deadline_at":"...","pending_report":true}` | Participant only. Used for restart reconciliation. |
| `POST /v1/sessions/{id}/stop` | `{ "client_collection_ended_at":"phone-utc", "reason":"user_finished" }` | `200 {"state":"uploading","upload_deadline_at":"..."}` | Participant only. Stops collection and releases device. Identical retry is idempotent; conflicting second stop -> 409. Server records its own effective end and receipt time; client time is evidence, not authority. |
| `POST /v1/sessions/{id}/finalize` | `{ "client_queue_drained":true }` | `200 {"report_id":"uuid","input_revision":7,"status":"usable|limited|insufficient_data"}` | Participant only; requires stopped/interrupted state. Client should drain local queue first. Server still computes gaps and may return insufficient data. Same revision/algorithm returns same report. Late input permits a new revision. |
| `GET /v1/sessions` | `?limit=20&cursor=...` | `200 {"items":[...],"next_cursor":"..."}` | Participant's own sessions only, independent of later device-membership revocation. |

A 30-minute collection deadline and a 24-hour upload grace are **starting policies**, not sensor facts. They need product confirmation and real-session testing. A stopped session may still receive delayed batch uploads within grace; finalization is not a data lock. A late accepted batch advances revision and makes the prior report superseded. After the grace period, return `409 UPLOAD_WINDOW_CLOSED` with a recovery/support path rather than silently dropping data.

### Ingestion

`POST /v1/sessions/{id}/batches` accepts one bounded atomic batch (initial limit: 100 measurements plus 100 events and a request-byte cap to be measured). The body includes a client-generated `batch_id`, protocol version, run metadata, samples, and connection/page events. Each sample batch refers to one device run. An event-only batch is valid and may omit run metadata when the phone has not yet connected to the Nano.

```json
{
  "batch_id": "9b2b1d3e-...",
  "protocol_version": 1,
  "device_run": {"run_token":"boot-token","firmware_version":"1.1","filter_version":"median3-v1"},
  "samples": [
    {"sequence":1042,"device_uptime_ms":521000,"status":"valid",
     "raw_distance_mm":211,"filtered_distance_mm":211,"filtered_held":false,
     "connection_id":"connection-uuid","phone_received_at":"2026-11-07T10:00:00Z",
     "phone_elapsed_ms":22000}
  ],
  "events": [
    {"event_id":"event-uuid","connection_id":"connection-uuid","type":"ble_connected",
     "phone_occurred_at":"2026-11-07T09:59:38Z","phone_elapsed_ms":0}
  ]
}
```

Response after database commit:

```json
{"batch_id":"9b2b1d3e-...","committed":true,"data_revision":7,
 "inserted_samples":1,"already_present_samples":0,"inserted_events":1}
```

The API locks the session row, validates membership/session/device/run, checks identical duplicates, inserts new rows and an `ingest_batches` receipt, increments revision only if there is new data, then commits. It returns the same receipt for an identical batch retry. The same batch ID with changed content or the same sample key with changed content/session returns `409 IDENTITY_CONFLICT`. A network timeout leaves the PWA queue pending; a retry is safe. The server does not claim to recover a BLE notification that never reached the PWA.

### Reports and data reads

| Endpoint | Request | Success | Rules |
| --- | --- | --- | --- |
| `GET /v1/sessions/{id}/report` | None | `200` latest report with `report_id`, `input_revision`, `algorithm_version`, `status`, nullable `rep_count`, quality reasons, metrics, `supersedes_report_id`; before the first report: `200 {"status":"pending","report":null}` | Participant only. A missing session is 404; a known session with pending analysis is a valid state. |
| `GET /v1/sessions/{id}/reports` | None | `200 {"items":[{"report_id":"...","input_revision":7,"created_at":"..."}]}` | Participant only; audit revisions and late-data changes. |
| `GET /v1/sessions/{id}/measurements` | `?limit=500&cursor=...` | `200 {"items":[...],"next_cursor":"..."}` | Participant only; cursor pagination and response size limit. The PWA can render distance and gaps without loading an unbounded session. |
| `GET /v1/health` | None | `200 {"status":"ok"}` | No user data; deployment health only. Do not expose database or secret details. |

Recommended report body:

```json
{
  "report_id":"uuid", "session_id":"uuid", "input_revision":7,
  "algorithm_version":"pushup-v1", "status":"limited", "rep_count":8,
  "quality":{"valid_fraction":0.88,"sequence_gap_count":2,
    "no_echo_count":4,"disconnected_ms":1200,
    "indeterminate_candidate_count":1,
    "reason_flags":["gap_near_turnaround"]},
  "generated_at":"2026-11-07T10:05:00Z", "supersedes_report_id":null
}
```

The example numbers illustrate shape only. The server must not set a `usable` threshold or promise accurate reps until labeled push-up tests justify it. For `insufficient_data`, `rep_count` is `null`, never zero by default.

## File and module layout

```text
A:/arduino/
  ARCHITECTURE.md                 # this canonical specification
  SYSTEM_ARCHITECTURE.md          # reasoning, metrics, earlier schema history
  PROJECT_PLAN.md                 # staged implementation and PWA feasibility
  interview.md                    # alternatives and interview explanations
  fitness_bench/                  # current firmware and bench tools
  protocol/
    ble-v1.md                     # packet/metadata, status codes, units, fixtures
    # FastAPI generates /openapi.json from implemented routes and schemas
  phone-pwa/src/
    ble/                           # connect, decode, run/sequence state
    collection/                    # session lifecycle, visibility, single-tab ownership
    storage/                       # IndexedDB, per-account queue
    sync/                          # batch upload, backoff, acknowledgment
    features/live/                 # stale/current display
    features/reports/              # report and evidence-quality UI
  server/app/
    auth/                          # token verification and ownership
    devices/                       # claim, membership, invitations
    sessions/                      # reservation, stop, expiry
    ingest/                        # validation, deduplication, revision
    analysis/pushups/              # versioned pure detector
    reports/                       # finalization, revision reads
    db/                            # transactions and models
  server/migrations/               # schema migration history
  server/tests/                    # race, retry, access, analysis fixtures
  samples/labeled_pushups/         # consented validation traces
```

Use one FastAPI application with modules, not separate device/session/analysis microservices. A report finalization can run synchronously for bounded sessions initially. If it approaches request timeouts or analysis becomes expensive, add a durable PostgreSQL jobs table and worker. Node is useful for building the PWA; a Node API is an alternative to FastAPI, not an extra required layer.

**Part 4 implementation note:** The directory tree above is the intended logical grouping, not the current on-disk layout. The FastAPI routes are `server/app/routes/devices.py`, `sessions.py`, and `ingest.py`, with shared authentication dependencies in `common.py`; reservation and local provisioning are separate small modules. The phone currently uses `src/localStore.ts`, `src/collection.ts`, `src/api.ts`, and `src/sync.ts`. `server/migrations/versions/0002_ingest_and_stop.py` adds batch receipts and durable Stop fields. See [BUILD_PLAN.md](BUILD_PLAN.md) for status and [learnings.md](learnings.md) for trade-offs.

## Must solve now, soon, and later

**Must solve now in design:** shared-device access and report privacy, one collecting session per device, session deadline, per-ping identity, account-isolated local queue, conflict-safe ingestion, reproducible report revision, and the foreground-only PWA contract. Validate actual push-up traces before counting.

**Should solve soon:** physical enrollment/claim-code design, manager interrupt policy, sensor placement calibration, 2 Hz adequacy, collection deadline/upload grace, browser storage and lifecycle tests, and phone restart/account switch tests.

**Scale concerns:** native background collector, offline session starts with reconciliation, independent analysis workers, device replay, partitioning very large measurement tables, multi-exercise schema.

**Unnecessary here:** a separate Node and Python API, a message broker, a time-series database, live server streaming, or a shared report dashboard for managers without an explicit privacy requirement.

## Adversarial review and understanding debt

- **Two people start together:** server row lock and unique partial index yield one winner. The loser receives `DEVICE_BUSY`; a prior availability read cannot guarantee the next start.
- **Old phone uploads after a new participant starts:** global run/sequence uniqueness prevents the same physical attempt from being stored in both sessions. Detect and investigate other overlap by session time/connection evidence; a malicious client remains possible without device authentication.
- **Offline stop:** the PWA stores stop intent, the server reservation persists until delivery/deadline, and the session may become `interrupted`. A report reflects the uncertain interval.
- **Lost HTTP acknowledgment:** identical batch retries return the recorded receipt. Queue rows clear only after acknowledged commit.
- **Late data after report:** revision increments; a new report is created. The old report remains attributable to its input revision.
- **Manager tries to read member report:** membership grants device use, not report access. Report queries require participant identity.
- **User changes account on shared phone:** pending samples stay bound to their original account and are not uploaded with another person's token.
- **Physically complete but unusable trace:** reflections, mounting changes, or 2 Hz undersampling can produce false reps. A complete transport record is not proof of exercise correctness.

**Understanding debt:** Confirm whether everyone uses their own phone/account; whether managers ever need report access and under what consent; how claim codes are printed/provisioned; actual push-up mount geometry; acceptable error and missing-data rates; deadline and offline policy; and whether the PWA's foreground constraint is acceptable. These are product decisions that may change the chosen collector or access model, not reasons to omit correctness constraints now.
