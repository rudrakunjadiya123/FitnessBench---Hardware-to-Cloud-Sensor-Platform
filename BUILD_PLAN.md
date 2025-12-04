# FitnessBench implementation plan

Status: implementation roadmap, updated 8 November 2026. The firmware, phone collector, session/upload API, and evidence report are implemented. Live provider/phone testing and validated push-up counting remain open. [ARCHITECTURE.md](ARCHITECTURE.md) explains the system decisions. [SYSTEM_ARCHITECTURE.md](SYSTEM_ARCHITECTURE.md#metrics-to-include-in-the-first-release) defines the metrics. The larger [schema_v1.sql](schema_v1.sql) is a design draft, **not** the migration to apply.

**16 November 2026 production update:** Locked-phone collection is required, so the PWA below is a pilot tool and a native Android collector is the release path. See [PRODUCTION_READINESS.md](PRODUCTION_READINESS.md) for the current architecture and gates. The server now has a workout deletion API and four migrations; the historical part-by-part notes below describe the earlier build sequence.

**10 November 2026 update:** The PWA's labeled JSON export now has a server-side validation tool (`python -m app.labeled_traces`) with consistency checks and sampling/quality summaries. No labeled captures exist yet, so counting remains disabled. A live Android/provider pilot still requires an accessible phone, Nano, and provider-issued test token.

## Product and first-release assumptions

One ultrasonic sensor connects to one Nano 33 BLE. Several registered people may use that device, but one person collects at a time. An Android Chrome PWA receives BLE notifications while kept open, stores them locally, uploads them to a FastAPI server, and shows a report for that person's push-up session. A session starts while online so the server can reserve the shared device. It may continue collecting during an internet outage. A manager or administrator assigns device memberships manually in the first release; self-service claim codes and invitations come later.

The firmware now sends a versioned binary sample alongside the earlier human-readable text. The user has read the run value and observed changing sample notifications in nRF Connect on a phone. The PWA's own receive-and-persist path still needs verification. No labeled push-up dataset establishes counting accuracy. The first analysis may therefore return `insufficient_data` rather than a rep count.

### Success criteria for the whole pipeline

1. A member can start a session; a second person receives `DEVICE_BUSY` for the same Nano until collection stops or expires.
2. The phone records every received ping outcome before acknowledging it locally, survives page reload, and does not upload one user's queue under another user's identity.
3. Retrying an HTTP upload after a lost response leaves exactly one stored row per physical sample. A duplicate key with different content fails visibly.
4. The user's report shows its algorithm version, input revision, count when supported, and reasons when evidence is insufficient. Another member cannot read it.
5. A foreground PWA interruption, BLE loss, sensor failure, and server/network outage appear as different conditions in the data and report.

## Stack and responsibility boundaries

| Layer | First-release choice | Its job |
| --- | --- | --- |
| Firmware | Existing Arduino C++ and ArduinoBLE on Nano 33 BLE | Emit one versioned status/raw/filtered record per ping; keep BLE polling responsive. |
| Phone | React + TypeScript + Vite PWA in Android Chrome | BLE connection, live display, account-bound local queue, HTTPS sync, report view. Node is build tooling, not a second API. Vite supports a React/TypeScript template. [Vite guide](https://vite.dev/guide/) |
| Phone storage | IndexedDB | Persist sessions, samples, events, and pending uploads while offline. |
| API | Python FastAPI + Pydantic | Validate requests, authenticate users, enforce membership and report privacy, coordinate transactions, expose OpenAPI. FastAPI generates OpenAPI from its route and model definitions, so do not maintain a second handwritten API schema. [FastAPI features](https://fastapi.tiangolo.com/features/) |
| Persistence | PostgreSQL + SQLAlchemy 2 + Alembic | Enforce one collecting session per device, stable sample identity, foreign keys, and migrations. Use one database transaction per logical write. [SQLAlchemy session guidance](https://docs.sqlalchemy.org/en/20/orm/session_basics.html), [Alembic documentation](https://alembic.sqlalchemy.org/en/latest/) |
| Analysis | Pure Python function called after collection ends and uploads drain | Turn immutable measurements into a versioned push-up report. Keep it independent of FastAPI/ORM so recorded traces can test it directly. |
| Authentication | Server-verified managed sign-in token; Firebase Auth is the current candidate | Derive the user from the token. Never accept a `participant_user_id` from the phone as proof of identity. Configure the provider before a remote pilot. |

The PWA is a foreground-only collector. Browser service workers cannot provide dependable BLE collection after the page is suspended. If locked-screen or iPhone BLE collection becomes mandatory, replace the collector with a native app while preserving the packet, API, and database contracts.

## Parts and build order

Each part should produce a runnable or inspectable result. Do not create every proposed file at once. Add a file when its responsibility is needed; split it only when it becomes hard to read.

### Part 1 — Measurement evidence and BLE contract

**Progress (7 November 2026):** The binary BLE contract is documented in [protocol/ble-v1.md](protocol/ble-v1.md), the sketch compiles and is uploaded, and serial per-ping output is verified. A boot-token change was observed across uploads. A phone nRF Connect capture confirms the 20-byte run read and changing 16-byte sample notifications. Simultaneous serial comparison and labeled push-up traces remain open; Part 1 is not fully validated yet.

**Problem:** A text notification such as `distance 456 mm` loses the raw ping outcome, timing, and identity. If two packets are missed, the phone cannot tell. A rep counter built from the displayed median may misread a held value as a new movement.

**Write:**

| File | What belongs in it |
| --- | --- |
| `protocol/ble-v1.md` | Existing service/characteristic UUIDs, versioned packet fields and byte order, units, status codes, sequence and reboot/run-token rules, characteristic notification behavior, and two or three exact example packets. Decide whether run metadata is a separate read characteristic or part of a first notification. |
| `fitness_bench/fitness_bench.ino` | Surgical firmware changes: one outcome per ping, sequence increment for every attempt, uptime, raw distance/status, and filtered display value. Preserve serial diagnosis and BLE responsiveness. Do not add rep counting to the Nano. |
| `samples/labeled_pushups/` | Timestamped capture files plus a small note for each set: sensor placement, manually observed rep count, pace, and obvious invalid motions. Do not record personal video unless needed and consented. |

**Verify:** A stationary target produces ordered records; a no-echo ping is represented as `no_echo`, not zero; a reboot changes run identity; a missed sequence is detectable from a saved trace. Record slow and fast push-ups before deciding whether 2 Hz supports counting. **Gate:** if top and bottom positions are not reliably visible, change sensing/sampling before building a confident counter.

### Part 2 — PWA BLE and storage feasibility

**Progress (7 November 2026):** The local collector prototype is implemented in [phone-pwa/](phone-pwa/README.md). Its TypeScript production build and protocol example tests pass. nRF Connect confirmed the binary GATT characteristics on a phone. The user then opened the PWA on the phone and reported 153 pending samples; this is evidence that the receive-and-persist path ran, but no before/after reload count or timing trace was supplied. Background, reload, and offline checks below remain open, so the Part 2 gate has not passed.

**Problem:** The browser can connect while visible, but may stop collection when hidden or the phone locks. A network outage must not discard BLE samples.

**Write:**

| File | What belongs in it |
| --- | --- |
| `phone-pwa/package.json` | Only the dependencies and scripts actually needed to build, run, and test the PWA. Pin versions when the project is initialized. |
| `phone-pwa/index.html`, `phone-pwa/src/main.tsx`, `phone-pwa/src/App.tsx` | Small app shell with Connect, Start/Stop, current distance/status, and pending upload count. No large UI framework or dashboard yet. |
| `phone-pwa/src/ble.ts` | Request the known device/service after a user gesture, read run metadata, subscribe to notifications, decode packets, and emit typed samples/events. No React rendering or HTTP calls here. |
| `phone-pwa/src/localStore.ts` | IndexedDB transactions for account-scoped sessions, samples, events, and pending/acknowledged state. One received packet is committed before the UI labels it recorded. |
| `phone-pwa/src/collection.ts` | Start/stop state, one active collector tab, page-hidden/resumed and BLE-disconnected events, sample freshness. It coordinates `ble.ts` and `localStore.ts`. |

**Verify on the actual phone:** Receive and persist a full short set, reload the PWA and see the saved records, switch tabs/lock the screen and record the observed interruption, and ensure the display becomes stale rather than holding a false live value. This part can use a local test session before the API exists. **Gate:** if foreground collection is unacceptable, switch to native collection before expanding the PWA.

### Part 3 — Lean database and FastAPI foundation

**Progress (7 November 2026):** Implemented in [server/](server/README.md). The eight-table migration applied to an isolated PostgreSQL 18 test cluster; `alembic check` found no model drift. Integration tests cover shared membership, participant-only access, simultaneous starts, expiry recovery, database constraints, token signature/claims, and health/OpenAPI. No public session or ingestion routes exist yet. An identity provider still needs real project configuration before protected routes are exposed.

**Problem:** Several people share a device, but one person's report must remain private. Two simultaneous Start requests need one winner. A server process restart must not erase a session.

**First migration:** eight tables: `users`, `devices`, `device_memberships`, `sessions`, `device_runs`, `measurements`, `collector_events`, and `reports`. Keep the unique partial index for one `collecting` session per device and the unique `(device_run_id, sequence)` measurement key. Include `data_revision` on sessions and `input_revision` plus `algorithm_version` on reports. Leave `device_invites`, `ingest_batches`, `session_state_events`, `analysis_runs`, and `rep_candidates` out of the first migration. If any later proves necessary, add it through a new migration rather than putting speculative columns in v1.

**Write:**

| File | What belongs in it |
| --- | --- |
| `server/pyproject.toml` | FastAPI, server runner, Pydantic, SQLAlchemy, PostgreSQL driver, Alembic, and test dependencies; formatter/type-checker only if used. No unused packages. |
| `server/app/main.py` | Construct the FastAPI app, register routes, expose `/v1/health`. Keep business logic out of the app constructor. |
| `server/app/config.py` | Read required environment settings (database URL, auth issuer/audience, allowed PWA origin). Fail clearly when required production values are absent. |
| `server/app/database.py` | Engine/session factory and request-scoped session dependency. Transactions should be explicit and short; never share a SQLAlchemy Session across concurrent requests. |
| `server/app/models.py` | SQLAlchemy models reflecting the first migration. No analysis algorithm here. |
| `server/app/schemas.py` | Pydantic request/response types with explicit millimetre/millisecond fields and bounded batch sizes. Separate API validation from ORM models. |
| `server/app/auth.py` | Verify bearer token and resolve current user; separate membership/participant checks. A local development identity must be isolated from production configuration. |
| `server/migrations/versions/0001_initial.py` | Reviewed migration for eight tables, keys, checks, and indexes. Do not apply the exploratory root `schema_v1.sql` verbatim. |

**Verify:** Migration applies to an empty local PostgreSQL database and can be reviewed as SQL. Tests show two users may be members of one device, only the participant can read their session, and two simultaneous session starts cannot both succeed. The API serves generated OpenAPI from the code.

### Part 4 — Session and ingestion API

**Implementation status (7 November 2026):** The FastAPI routes, second migration for batch receipts, admin provisioner, phone account-scoped queue, and upload adapter are implemented. `GET /v1/me` provides the verified account UUID, and `GET /v1/sessions/{id}/metrics` exposes initial transport evidence. PostgreSQL integration tests and the phone build pass. The live identity provider and Android phone-to-server path remain unverified; complete those gates before calling Part 4 operationally complete. See [learnings.md](learnings.md) for the failure-mode review.

**Problem:** The phone may upload twice after a lost response, stop while offline, or send a packet from another device/session. Server-side validation and database constraints must agree.

**Write:** `server/app/routes/devices.py`, `sessions.py`, and `ingest.py` only as their endpoints are added; keep related transaction code close to its route until a separate service function clearly reduces duplication. Add `server/tests/test_sessions.py` and `test_ingest.py` for the races and retries below. On the phone, add `src/api.ts` for typed requests and `src/sync.ts` for bounded batches, backoff, and acknowledgment.

**Endpoint contract for v1:**

| Method and path | Request and result | Core rule |
| --- | --- | --- |
| `GET /v1/health` | `200 {"status":"ok"}` | No personal data or secret configuration. |
| `GET /v1/devices` | `200` list of devices the signed-in user may use, with availability snapshot | Availability is advisory; Start is authoritative. |
| `POST /v1/sessions` | Client UUID, device UUID, mount snapshot -> `201` session and deadline; exact retry -> `200` | Require active membership. Lock device row and enforce one collecting session. Different payload with same UUID -> `409`. |
| `GET /v1/sessions` | Cursor/limit -> participant's session summaries | No other member's sessions. |
| `GET /v1/sessions/{id}` | State, deadline, data revision, upload/report state | Participant only; used after PWA reload. |
| `POST /v1/sessions/{id}/batches` | One device run, bounded samples and collector events -> committed/duplicate counts and new revision | Atomic insert; identical sample/event retries succeed; same identity with changed content/session -> `409`. Acknowledge only after commit. |
| `POST /v1/sessions/{id}/stop` | Client stop time/reason -> `200` uploading state | Participant only; release the device even while samples remain queued. Exact retry is safe. |

Initial setup uses an administrator-only provisioning command or seed script for devices and memberships. There is no public claim/invitation API in v1. The provisioner must be local/admin-only and tested against duplicate device/member input before remote deployment.

**Verify:** Simulate a lost HTTP response after commit, then resend the same batch; sample count remains one. Send the same sample key with a changed distance or different session; receive `409`. Start from two users concurrently; one gets `DEVICE_BUSY`. Stop while the PWA is offline; pending stop is persisted and retried. A session deadline eventually releases a crashed collector. Membership never grants report access to another participant.

### Part 5 — Push-up analysis and report API

**Implementation status (7 November 2026):** Report finalization, immutable input revisions, participant-only reads, paged measurements, and a phone evidence timeline are implemented. The pure analysis function reports coverage and quality reasons. The user confirmed there are no labeled push-up traces yet, so `rep_count` deliberately remains `null` and every current report is `insufficient_data`. A validated rep detector and its candidate-window metrics are a measurement-validation gate, not completed code.

**Problem:** A complete upload can still contain reflections, gaps at turning points, or too few samples for a rep. A report needs to say what it can and cannot support.

**Write:**

| File | What belongs in it |
| --- | --- |
| `server/app/pushups.py` | Pure function from ordered raw outcomes, mount snapshot, and explicit algorithm parameters to candidates, count or null, and quality reasons. No database or FastAPI imports. Use a top -> bottom -> top state machine only after labeled traces justify thresholds. |
| `server/app/routes/reports.py` | Finalize a stopped session at a locked `data_revision`, persist one immutable report for algorithm/version/input revision, and return the latest or historical report. A late upload advances revision and can create a new report. |
| `server/tests/test_pushups.py` | Labeled traces that include valid reps, no reps, noise spikes, no-echo bursts, gaps at turning points, and fast motion. Assert product behavior, not internal implementation steps. |
| `phone-pwa/src/ReportPage.tsx` | Count when supported, distance timeline with gaps, quality reasons, pending-upload state, and report revision. Do not describe an insufficient report as zero reps. |

**Endpoints:**

| Method and path | Request and result | Core rule |
| --- | --- | --- |
| `POST /v1/sessions/{id}/finalize` | Queue-drained claim -> `200` report ID/status/input revision | Participant only, stopped/interrupted session only. Server still checks evidence and may return `insufficient_data`. Same input/algorithm returns the same report. |
| `GET /v1/sessions/{id}/report` | Latest report or `200 {"status":"pending","report":null}` | Participant only. Return nullable `rep_count`, algorithm version, quality metrics and flags. |
| `GET /v1/sessions/{id}/measurements` | Cursor/limit -> ordered, paged measurements | Participant only. Used for timeline; never return an unbounded session. |
| `GET /v1/sessions/{id}/reports` | Historical report revisions | Participant only; lets us explain a changed count after late data or a new algorithm. |

**Verify:** The same input and algorithm produce the same result; a gap through a crucial top/bottom transition produces an indeterminate candidate; two users cannot read each other's reports; a late accepted batch creates a new input revision without rewriting the previous report. Do not set a `usable` threshold until real push-up traces support it.

### Part 6 — End-to-end pilot and operations

**Implementation status (8 November 2026):** [PILOT.md](PILOT.md) contains the local setup, failure drills, evidence collection, observability, and pass criteria. An HTTP integration test exercises signed-token verification, two members sharing a device, upload retry, Stop, report generation, and privacy against PostgreSQL. The phone now shows oldest pending age and can export its local queue, while the report page can download a full labeled trace. ADB reported no connected Android device during this run; a real identity provider and labeled push-up traces are also unavailable. Therefore the live pilot and rep-count validation are **not complete**.

**Problem:** Unit tests can pass while the browser loses BLE notifications or the sensor measures the wrong surface. The complete route needs observation on the actual board and phone.

**Write only when needed:** local run instructions, environment example without secrets, small deployment configuration, and structured logs for `session_id`, `device_id`, batch result, connection loss, and analysis version. Add no broker, Redis, time-series database, or second server for the initial two-pings-per-second workload.

**Verify:** One person records a labeled set, closes the session, receives a report; another member uses the same device afterward but cannot see the first report. Test no internet during a set, page reload, BLE disconnect, server restart after commit, and changed account with queued data. Compare the rep count against manually observed ground truth before calling it accurate.

## Endpoint behavior shared by all routes

Except `/v1/health`, require a verified bearer token. Resolve the user on the server; never accept an arbitrary `participant_user_id` as authority. Use `401` for missing/invalid token, `403` for a known user lacking permission, `404` for hidden/not-found resources, `409` for device busy, invalid state, or duplicate identity with different content, `413` for oversized batch, `422` for invalid fields, `429` for rate limiting, and `5xx` for transient server faults. The PWA retries only transient errors and 429 with bounded backoff. Keep error responses shaped consistently as `{ "error": { "code": "...", "message": "..." } }`.

The API source of truth is FastAPI's route/Pydantic definitions and generated OpenAPI. Review the generated contract whenever a route changes; do not hand-edit a second copy that can drift. For local tests, use seeded users/devices and a test authentication dependency; do not deploy a bypass.

## Metrics to implement with each part

Do not create a separate metrics platform first. Capture the fields that make later metrics possible, then compute only useful outputs:

- **Part 1:** raw versus filtered divergence, `valid`/`no_echo`/`invalid_echo` outcomes, sequence gaps.
- **Part 2:** connection intervals, page-hidden intervals, live sample age, local queue depth and oldest pending age.
- **Part 4:** upload retries, successful commits, permanent rejections, sequence gap distribution per session.
- **Part 5:** valid continuous segments, gaps near candidate push-ups, indeterminate candidates, report completeness reasons. Candidate-window density only after the detector is validated.

Defer a single unexplained quality score, precise clock-drift claims, velocity/acceleration noise-floor claims, and exact measurement-to-server latency until measurement and clock synchronization support them.

## Decisions, trade-offs, and understanding debt

**Must solve now:** one collecting session per device; one report owner; per-ping status and sequence; local persistence before upload; duplicate-safe ingestion; incomplete evidence visible in reports.

**Should solve soon:** manually labeled push-up traces and a fixed mounting protocol; actual PWA lifecycle behavior on the target phone; token provider and device provisioning; session deadline/upload grace values; browser storage retention.

**Scale concern:** native background collection, device-side replay, independent analysis worker, additional exercise types, and high-volume database partitioning. Add them after a measured requirement appears.

**Unnecessary in v1:** self-service device claim codes/invites, manager report access, a Node API beside FastAPI, microservices, message broker, and a separate analysis-job schema for a bounded push-up session.

**Important invariants:** A missing BLE packet is not `no_echo`. A stored sample's identity is stable across retries. A device membership grants use, not access to another person's report. A report references an immutable input revision and algorithm version. A rep count is null if evidence is insufficient, never silently zero.

**Understanding debt:** The Nano's run token/sequence contract is implemented and has a phone nRF Connect capture, but the PWA path and reboot behavior need fuller phone verification. The sensor position and 2 Hz adequacy for push-ups are unvalidated. The foreground PWA constraint may be unacceptable if users lock their phones. These are explicit gates, not details to hide in implementation.

## Coding standard for this project

Use the supplied Karpathy guidelines: state assumptions before significant changes, make the smallest change that solves the current part, preserve existing firmware behavior outside that part, and verify observable outcomes. Prefer descriptive names and ordinary control flow over abstraction for its own sake. Each module above has one reason to exist; split a module when its responsibilities actually diverge. Keep formatting consistent with the language's standard formatter, and add tests for real failure modes rather than tests that repeat the implementation.
