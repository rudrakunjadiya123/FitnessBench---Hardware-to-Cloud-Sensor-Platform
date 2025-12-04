# FitnessBench push-up pipeline: stack decisions and interview guide

**Shared-device update:** use [ARCHITECTURE.md](ARCHITECTURE.md) and [schema_v1.sql](schema_v1.sql) for the current multi-user design. This guide retains the stack trade-offs and interview answers.

Status: proposed architecture, 7 November 2026. The Nano firmware and bench display exist; the phone app, API, database, analysis service, and report UI described here have **not** been built or deployed. See [SYSTEM_ARCHITECTURE.md](SYSTEM_ARCHITECTURE.md) for the schema, data contract, and metric definitions. [PROJECT_PLAN.md](PROJECT_PLAN.md) adds a foreground-only Android Chrome PWA pilot option; native Android remains the recommendation when reliable background collection is required.

## The product we are building

A fixed ultrasonic sensor observes distance during a push-up session. The Nano 33 BLE measures the echo and sends each ping outcome to a phone over Bluetooth Low Energy (BLE). The phone saves readings locally, uploads them over the internet, and retrieves a server-generated push-up report for the user.

```text
Sensor -> Nano 33 BLE -> Android phone -> HTTPS API -> PostgreSQL
                              |                              |
                         local SQLite                   push-up analysis
                              |                              |
                         live display <------ report API ----+
```

**Working assumption:** Android is the first phone platform. It is not yet a confirmed product requirement. If iPhone support is required at launch, revisit the mobile choice before implementation. The selected stack below is an engineering recommendation, not a claim that these products were previously chosen.

## Final stack selection for version 1

| Layer | Selected technology | Why it fits this project |
| --- | --- | --- |
| Sensor and firmware | Existing ultrasonic sensor + Arduino Nano 33 BLE, Arduino C++ and ArduinoBLE | Hardware and BLE reading path already exist. Revise the notification protocol to include every ping's status, sequence, device uptime, raw value, and filtered value. |
| BLE protocol | Versioned, compact binary measurement packet plus run metadata on connect | Avoids brittle text parsing and keeps notifications small. Sequence/run identity exposes gaps and restarts. Keep serial text for bench diagnosis. |
| Mobile app | Native Android, Kotlin, Jetpack Compose, Android BLE APIs | The hardest client problem is reliable BLE collection across app lifecycle changes. Native APIs give direct control; Compose provides the report/live UI. Android recommends Compose for new apps. [Android architecture guidance](https://developer.android.com/topic/architecture/recommendations) |
| Active collection | GATT notification collector, with a `connectedDevice` foreground service when the session must continue while the app is not visible | A visible, user-started push-up session needs sustained BLE reception. Android documents foreground service or companion-device approaches for long-running BLE notification listening. Do not use WorkManager as a permanent BLE listener. [Android BLE background guidance](https://developer.android.com/develop/connectivity/bluetooth/ble/background), [foreground-service types](https://developer.android.com/develop/background-work/services/fgs/service-types) |
| Phone storage | Room over SQLite | Commit each received sample before calling it recorded; support offline sessions, process restart, and upload retries. Room provides SQLite access, query checks, and migrations. [Android Room documentation](https://developer.android.com/training/data-storage/room) |
| Upload scheduling | WorkManager for draining the persisted queue, with HTTPS client such as OkHttp | Upload is deferrable and must survive app restart; WorkManager persists scheduled work and supports retry. Queue rows, not WorkManager tasks, remain the source of truth for what needs upload. [Android WorkManager documentation](https://developer.android.com/develop/background-work/background-tasks/persistent) |
| Authentication | Firebase Authentication on phone; backend verifies Firebase ID token and maps its UID to the server user | Avoids building password storage/reset flows. The backend still enforces session and device ownership after token verification. [Android auth setup](https://firebase.google.com/docs/auth/android/start), [server token verification](https://firebase.google.com/docs/auth/admin/verify-id-tokens) |
| API | Python FastAPI with Pydantic request/response models | Push-up analysis will likely be written and tested in Python. FastAPI gives request validation and OpenAPI documentation without another backend language. [FastAPI features](https://fastapi.tiangolo.com/features/) |
| Database and migrations | PostgreSQL, SQLAlchemy, Alembic | Sessions, devices, measurements, and reports are relational. Unique sample keys and transactions make upload retries safe; migrations make schema changes explicit. [PostgreSQL constraints](https://www.postgresql.org/docs/current/ddl-constraints.html), [PostgreSQL conflict handling](https://www.postgresql.org/docs/current/sql-insert.html), [Alembic](https://alembic.sqlalchemy.org/en/latest/) |
| Push-up analysis | Versioned pure-Python module in the backend, invoked after session close | The initial data volume is small and the analysis should be reproducible from stored raw outcomes. Keep algorithm code separate from API/database code. Run it synchronously for bounded sessions first; move it to a durable worker when duration or load warrants it. |
| Report UI | The same Android app using Compose, calling a report read API | One user-facing client is enough for the first release. A separate website would add authentication, deployment, and UI duplication without solving a current requirement. |
| Deployment | Dockerized FastAPI on Cloud Run; managed PostgreSQL on Cloud SQL; Firebase Auth | A concrete managed deployment with minimal server administration. Cloud Run can scale the API with request demand; Cloud SQL operates PostgreSQL. This introduces Google Cloud cost and vendor dependency, so use local containers during development and provision cloud resources only for an actual remote pilot. [Cloud Run scaling](https://docs.cloud.google.com/run/docs/about-instance-autoscaling), [Cloud SQL PostgreSQL](https://docs.cloud.google.com/sql/docs/postgres) |
| Verification | Firmware bench traces; Android BLE and offline/restart tests; Python `pytest` for analysis and ingestion; PostgreSQL integration tests | The important tests cover missed notifications, duplicate upload after a lost acknowledgment, stale display, late samples, and known push-up traces. A successful compile does not prove a correct rep count. [pytest documentation](https://docs.pytest.org/en/latest/getting-started.html) |

**Deployment caveat:** Managed PostgreSQL may cost more than the rest of a tiny prototype. Local PostgreSQL is appropriate until a real remote user needs the service. If cloud cost or an existing company platform dominates, retain the protocol, API, and schema concepts while revisiting the hosting provider.

## Architecture decision explanations

### 1. Native Android versus Flutter or React Native

**Problem first:** A push-up session may continue while the user locks the screen or switches apps. If collection stops, a report can miss reps even though the sensor still measured them. BLE reconnection and app lifecycle behavior are therefore central, not peripheral UI details.

| Approach | Benefit | Cost |
| --- | --- | --- |
| Native Android/Kotlin **selected** | Direct platform BLE and lifecycle control; one language for collector and UI; fewer abstraction layers when debugging lost readings | Android only; iOS requires a separate client later |
| Flutter | One UI codebase for Android and iOS | BLE/background behavior still requires platform-specific work; shared UI does not remove the hard platform problem |
| React Native | Shared UI and broad web/JS skills | Native BLE modules and background behavior still need platform-specific integration |
| Phone web app | Easy distribution | Cannot be assumed to provide the persistent BLE collection behavior needed for this product across phones and background states |

**Decision:** Build Android first and prove end-to-end collection. **Change if:** iOS is a launch requirement and the team can support platform-specific BLE code beneath a shared UI, or if a pre-existing cross-platform app must be extended.

### 2. Phone SQLite queue versus direct forwarding

**Problem first:** The phone can receive sample 100 while the internet is down. If it immediately POSTs and discards the BLE notification, the sample is gone. A process crash between receiving and uploading has the same effect.

| Approach | Benefit | Cost |
| --- | --- | --- |
| Room/SQLite queue **selected** | Local transaction, offline collection, recoverable retries | Local schema and sync state to maintain |
| Direct BLE -> HTTP | Fast to prototype | Data loss during outages and process termination |
| Cloud database SDK offline cache | Less custom sync in some products | Less control over exact sample identity, validation, and analysis ingestion contract; vendor model shapes the backend |

**Decision:** Persist every received sample locally, then upload batches. WorkManager schedules retries; acknowledgment updates queue state. **Change if:** the phone is only a non-persistent live display and reports no longer require complete history.

### 3. PostgreSQL versus document or time-series storage

**Problem first:** A retry can resend the same sample. Sessions, owners, devices, runs, samples, analysis versions, and reports must stay linked consistently. We need to query a session timeline and enforce one row per sample identity.

| Approach | Benefit | Cost |
| --- | --- | --- |
| PostgreSQL **selected** | Unique constraints, transactions, relational queries, JSON for flexible derived evidence | Database operations and schema migrations |
| MongoDB/document store | Flexible document structure | Relationships, ownership, and duplicate-safe ingestion still require deliberate constraints and query design |
| Time-series database | Strong for very high telemetry volume and aggregate windows | Extra infrastructure; weak fit as the only store for users, sessions, and report lifecycle |
| SQLite on the server | Very simple local pilot | Less convenient for concurrent remote API writers and managed multi-instance deployment |

**Decision:** PostgreSQL is the primary server store. At a nominal two measurements per second, one hour is about 7,200 attempts; start with ordinary indexed tables. **Change if:** measured ingest/query volume exceeds the relational design's capacity or the organization already has a suitable operated store.

### 4. Python/FastAPI versus Node/NestJS or a managed backend

**Problem first:** The server must validate batches and implement a versioned push-up algorithm. Putting analysis in request handlers without structure makes it hard to re-run old sessions after a rule changes.

| Approach | Benefit | Cost |
| --- | --- | --- |
| Python/FastAPI + separate analysis module **selected** | One language for API and signal-analysis experiments; typed validation and OpenAPI | Python concurrency/CPU characteristics need attention at scale |
| Node.js/NestJS | Strong typed service structure and broad web ecosystem | Signal analysis may still move to Python, adding a second runtime |
| Managed backend with direct client writes | Very fast CRUD prototype | Harder to own the ingestion transaction, validation, analysis revision, and report authorization in one explicit boundary |

**Decision:** One FastAPI service initially. Push-up detection is a pure function of an immutable input snapshot plus algorithm version/parameters. **Change if:** the team is already standardized on another server stack or analysis becomes heavy enough to need a separate worker runtime.

### 5. Synchronous finalization versus a job queue

**Problem first:** When a session closes, the server must read its samples, count supported push-ups, save a report, and return a result. A process crash during this operation must not leave a falsely completed report.

| Approach | Benefit | Cost |
| --- | --- | --- |
| Bounded synchronous analysis on close **selected initially** | Few moving parts; likely quick for a short 2 Hz session | Long analyses could time out; retry and concurrency control are required |
| Durable PostgreSQL job table + worker | Retries and independent execution without a new broker | Worker lifecycle and job leases need implementation |
| Redis/Celery or message broker | Good for many heavy concurrent jobs | Additional service, delivery semantics, and operations before volume requires it |
| FastAPI `BackgroundTasks` | Easy for small noncritical after-response work | Do not make report completion depend solely on in-process background execution; a durable state/job is needed for recovery. FastAPI recommends larger tools for heavy tasks. [FastAPI background-task guidance](https://fastapi.tiangolo.com/tutorial/background-tasks/) |

**Decision:** Finalization is an idempotent endpoint with a session lock or equivalent transaction rule. It inserts an `analysis_run` and report for a declared input cutoff, then marks completion only after commit. If the client loses the response, a retry returns the committed result. **Change if:** analysis latency approaches request timeout, concurrent sessions increase, or reports require expensive models; then use a durable jobs table and worker before adding a broker.

### 6. Firebase Auth versus custom auth or anonymous sessions

**Problem first:** A user must only see their own push-up reports. The server cannot infer identity from a BLE address or client-supplied `user_id`.

| Approach | Benefit | Cost |
| --- | --- | --- |
| Firebase Auth **selected** | Managed login/token lifecycle; Android SDK; backend can verify tokens | External dependency, vendor account model, configuration and cost review |
| Custom passwords/JWTs | Full control | Password storage, reset, abuse protection, token rotation, and account recovery become project work |
| Anonymous local sessions | Fastest bench demo | No secure cross-device user reports; migration to accounts later |

**Decision:** Use Firebase Auth for real remote users. The API maps verified UID to server ownership and checks every session/report access. **Change if:** an existing OIDC identity provider must be used, or if the initial pilot intentionally has no accounts and no private remote history.

### 7. Managed cloud versus self-hosting

**Problem first:** A report service must be reachable from a phone over the internet, keep data through restarts, and receive security updates and backups. A laptop-run server is excellent for testing but fragile for real users.

| Approach | Benefit | Cost |
| --- | --- | --- |
| Cloud Run + Cloud SQL **selected for remote pilot** | Managed deployment and PostgreSQL; consistent with Firebase Auth ecosystem | Provider dependency and ongoing database cost; connection pool and region configuration needed |
| One VM with Docker Compose | Low entry cost and full control | Server patching, TLS, backup, monitoring, and recovery are the team's responsibility |
| Other managed container + managed PostgreSQL | Similar architecture, less Google dependency | May require more integration work depending on identity/network setup |

**Decision:** Develop locally; deploy the same API container to Cloud Run and use Cloud SQL when remote testing starts. **Change if:** budget, region, compliance, or an existing hosting platform dictates another provider.

## Essential request and state flow

1. The user starts a push-up session in the Android app. The app generates a session UUID, records mount configuration, and connects to the Nano.
2. The Nano sends a versioned outcome for **each ping**: run ID, sequence, uptime, status, raw distance when valid, filtered display value, and filter version/run metadata.
3. The phone records receive time and connection state, validates the packet, and writes it to Room. The UI reads from Room and expires stale values.
4. WorkManager uploads queued samples in HTTPS batches with a verified user token. The API checks ownership and payload bounds, inserts with a unique `(device, run, sequence)` identity, commits, and acknowledges. Retries cannot multiply rows.
5. The phone closes the session when the user finishes. After pending uploads are acknowledged or an explicit cutoff is chosen, it requests finalization.
6. The backend computes accepted and indeterminate push-up candidates from raw samples, stores an algorithm-versioned report and quality metrics, then serves it to the authenticated app.
7. Late uploads trigger a new report revision; the previous report remains attributable to its input cutoff.

**Critical limitation:** The present firmware transmits only filtered text over BLE and holds a previous display value after one missed ping. Step 2 is a required protocol change. Sensor placement, distance calibration, and labeled push-up traces must validate that two samples per second resolve complete reps before the report claims an accurate count.

## Metric decisions to explain in an interview

First release: sequence gaps and gap lengths, outcome rates and failure runs, BLE connection intervals, live staleness, local queue depth/oldest pending age, upload outcomes, raw-versus-filtered divergence, plausibility flags, uninterrupted valid segments, movement-window density after the detector is validated, and a report quality label with transparent component metrics. These are defined in [SYSTEM_ARCHITECTURE.md](SYSTEM_ARCHITECTURE.md#metrics-to-include-in-the-first-release).

Defer a weighted gap-impact score, precise device/phone clock-drift claim, velocity/acceleration features, and exact measurement-to-server latency. Missing samples can hide movement; one-way BLE timing cannot prove exact clock offset; differentiating a noisy 2 Hz signal can create false motion. These metrics become worthwhile only after validation or a concrete live-feedback requirement.

## Ten interview questions with answers

### 1. Why does an HTTP retry require a stable per-sample key even when every request has a batch ID?

A batch is a transport envelope. The phone may regroup the same queued samples into a different batch after a restart, or a server may have accepted some samples from an earlier request. A stable `(device, run, sequence)` key identifies the measurement itself. A database unique constraint prevents duplicate rows regardless of how uploads are batched. A batch ID remains useful for tracing a request.

### 2. What does a sequence gap prove, and what can it not prove?

Receiving sequences 41 and 44 from the same device run proves that outcomes 42 and 43 are absent from the phone's received stream. It does not prove that the sensor failed or identify whether the loss happened before notification, over BLE, or inside the phone app. It also does not reveal the size of an unbounded gap at the start/end without another observed endpoint. Device-side replay would be needed to recover missing outcomes.

### 3. Why are device time, phone receive time, and server ingestion time all retained?

Device uptime orders measurements and exposes spacing within a boot run. Phone receive time relates them to the user's session and live display. Server ingestion time records when durable remote storage happened and helps diagnose backlog. A phone clock can shift, and network delays can be long, so server ingestion time is not the exercise time. Exact cross-device latency requires synchronization or a bounded estimate.

### 4. How can the server avoid showing a stale distance as a current one?

The live query returns a value only if the connection is active and the latest valid measurement is younger than a tested freshness limit. Otherwise it returns `unknown/stale` with the last-seen time. Historical queries show the last observation and the subsequent gap separately. A held filtered display value is marked as held, never treated as a new valid measurement.

### 5. Why should `no_echo` be stored differently from a missing notification and from `0 mm`?

`no_echo` means the device attempted a ping and observed no valid echo. A missing notification means the phone lacks the attempt's outcome. `0 mm` would be a numeric distance, physically implausible for this setup. Combining them would turn sensor, transport, and physical conditions into one false data point and could produce an incorrect rep count.

### 6. What happens if the server commits a batch but its acknowledgment never reaches the phone?

The phone keeps those rows unacknowledged and retries. The server detects the same sample keys and treats them as already stored, then acknowledges them again. The phone marks them uploaded only after receiving that acknowledgment. This is at-least-once transmission with duplicate-safe storage, rather than a claim of exactly-once network delivery.

### 7. How would a report change if late samples arrive after it was generated?

The old report remains immutable with its algorithm version and input revision. A late batch advances `sessions.data_revision`; the latest-report response marks the old result stale. Finalizing again creates a new report for the new revision, while history still exposes the earlier one. Quietly overwriting the old result would make it impossible to audit or reproduce.

### 8. Why is the filtered value insufficient for rerunning an improved analysis algorithm?

A median filter can hide a spike, retain an older value after a missed ping, and delay a real transition. A later algorithm cannot reconstruct the original pulse outcome from only the filtered number. Store each raw outcome and its status alongside the filter version and display value; reanalysis begins from immutable raw evidence.

### 9. Which evidence would justify adding device-side replay or a message broker?

Add device replay if measured BLE gaps frequently cross push-up transitions, materially alter validated rep counts, and a bounded device buffer can recover them. Add a broker if measured API volume, analysis latency, or the number of independent consumers exceeds what transactional PostgreSQL ingestion and a simple worker can handle. Neither follows merely from the existence of a sensor pipeline.

### 10. What would make a rep count or exercise-quality claim unsupported even if the distance stream is complete?

The sensor might point at the wrong surface, reflect from the floor or nearby object, or observe only motion unrelated to a completed push-up. Two samples per second may miss top/bottom phases of fast reps. Thresholds might not generalize across people and mounting positions. A complete stream is necessary but not sufficient: compare recorded traces with human-observed ground truth across valid push-ups and confounding motions. Do not claim form or exercise quality from one distance axis without separate validation.

## Understanding debt and decisions to revisit

- Confirm Android-first versus iOS-at-launch. If iOS is required immediately, revisit the mobile implementation strategy before coding.
- Fix and document sensor placement, echo direction, power supply, and calibration. Collect labeled slow/fast push-ups and non-push-up motions.
- Define acceptable false-positive, false-negative, and indeterminate-rep rates before calling the count reliable.
- Define session maximum duration and offline retention, which determine queue limits and whether synchronous finalization remains safe.
- Decide account enrollment and privacy/retention policy before storing real user sessions.
- Track cloud cost during a pilot; managed PostgreSQL may dominate a tiny workload.

The strongest interview explanation is the causal chain: **a BLE or internet interruption creates missing or duplicate observations; the protocol identifies attempts, the phone persists them, the database deduplicates retries, and the report says when its evidence is insufficient.**

## Part 5 interview review — reports before validated counting

**Why does a complete upload still return `rep_count: null`?** Complete delivery only proves that recorded outcomes reached the server. No labeled push-up traces yet establish that this sensor mount, echo target, and 2 Hz stream distinguish completed push-ups from other motion. `0` would assert that the exercise occurred and no reps were completed; `null` says the count is unsupported.

**What prevents a late upload from changing an already published result?** Finalization locks the session, reads only measurements and events through the current `data_revision`, and stores that revision with an algorithm version in an immutable report row. Later ingestion increments the revision and makes the old report stale. A second finalization creates another row.

**Why can the chart request `through_revision`?** If the chart used current measurements while the report used an older revision, the visible evidence could contradict the result. The cutoff keeps the timeline and report on the same stored input.

**What would justify replacing the current quality-only analyzer with a rep detector?** Collect fixed-mount traces with human-observed complete, incomplete, slow, fast, and confounding movements. Define acceptable false counts and indeterminate outcomes, then validate a versioned algorithm on held-out traces. The current synthetic tests only check software behavior; they are not sensor validation.
