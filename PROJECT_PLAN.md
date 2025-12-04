# FitnessBench push-up project plan

**Shared-device update:** [ARCHITECTURE.md](ARCHITECTURE.md) is the current architecture, database, and API contract. This file retains the staged implementation and PWA decision analysis.

Status: architecture plan, 7 November 2026. No phone or server implementation exists yet. This plan treats an Android Chrome PWA as a **foreground-only pilot** option. It does not replace the native Android recommendation for reliable background collection in [interview.md](interview.md).

## Product boundary and user journey

The user positions a fixed ultrasonic sensor, opens the phone collector, starts a push-up session, performs push-ups, ends the session, waits for any queued data to upload, and views a server-generated report. The first report covers push-ups only and must show when data quality is insufficient for a trustworthy count.

```text
ultrasonic sensor -> Nano 33 BLE -> phone BLE collector -> HTTPS API
                                               |                 |
                                          local queue       PostgreSQL
                                               |                 |
                                          live distance    versioned analysis
                                               |                 |
                                               +------ report UI +
```

The sensor's mounting position and reflection target are part of the measurement configuration. A change in mounting geometry can change the distance pattern without changing the exercise. Validate the device against manually counted slow, normal, fast, and invalid push-up examples before promising a rep count. The current nominal 2 Hz rate may be insufficient for fast repetitions.

## Can the phone be a PWA?

**Yes, for a constrained Android Chrome pilot:** the user starts collection with a tap, keeps the PWA open and visible during the set, and accepts that hiding the app or locking the phone may interrupt collection. Chrome for Android supports Web Bluetooth GATT notifications, but the API requires HTTPS and user interaction to request a device. [Chrome Web Bluetooth documentation](https://developer.chrome.com/docs/capabilities/bluetooth)

**No, as the sole dependable collector if the product requires locked-screen/background sessions or iPhone BLE support.** Web Bluetooth is unavailable in web workers, so a PWA service worker cannot keep reading the Nano after the page is suspended. Browser background behavior is restricted; treat a hidden/closed page as a possible data gap, not as guaranteed ongoing collection. Web Bluetooth has limited browser availability, and WebKit has not supported it in Safari on iOS. [MDN Web Bluetooth](https://developer.mozilla.org/en-US/docs/Web/API/Web_Bluetooth_API), [MDN Page Visibility](https://developer.mozilla.org/en-US/docs/Web/API/Page_Visibility_API), [WebKit position](https://webkit.org/tracking-prevention/)

**Pilot decision:** build a PWA only if Android Chrome and foreground collection are acceptable. Put a clear “keep this screen open during the set” instruction in the UI. Record page-hidden, BLE-disconnected, and page-resumed events. Mark the affected report interval unknown. Never claim a complete set merely because the page later reopens. The PWA remains usable for viewing reports on other browsers even where BLE collection is unavailable.

**Exit criterion:** if real sessions regularly lose data when the user locks the screen, switches apps, or carries an iPhone, build a native collector (Android Kotlin and iOS Swift as required). Keep the BLE packet, HTTPS API, server schema, and report UI contract. A native wrapper without a genuine native BLE/background module does not solve the collection problem.

### PWA storage and upload

Use IndexedDB for session metadata, every received sample, connection events, and upload state. Persist a notification before showing it as safely recorded. IndexedDB is designed for offline structured storage. [MDN IndexedDB](https://developer.mozilla.org/en-US/docs/Web/API/IndexedDB_API/Using_IndexedDB)

Upload queued records when the page is open, on reconnect, and when connectivity returns. Browser Background Sync may help where supported, but has limited availability, so it is an optimization rather than the only retry mechanism. Keep an “upload pending” state until the server acknowledges the samples. Test browser storage quota/eviction behavior and request persistent storage if supported; do not promise indefinite offline retention. [MDN Background Sync](https://developer.mozilla.org/en-US/docs/Web/API/Background_Synchronization_API)

Only one active collector tab should own a session. A second tab must refuse collection or explicitly take over after the first releases it. Otherwise two tabs can record and upload overlapping data with confusing connection histories. Use a local ownership/heartbeat mechanism and still rely on server sample keys for duplicate protection.

## Node or FastAPI?

Both can serve the batch API and reports. The browser needs Node **at build time** for TypeScript tooling, but that does not imply a Node server. The backend choice should follow where push-up analysis and team skills live, not the PWA's language alone.

| Choice | Best use here | Trade-off |
| --- | --- | --- |
| FastAPI/Python **recommended server** | Ingestion API, validation, PostgreSQL writes, versioned push-up analysis, report reads. Python makes sensor trace inspection and future signal-processing experiments straightforward. FastAPI provides request validation and OpenAPI. [FastAPI features](https://fastapi.tiangolo.com/features/) | Two application languages: TypeScript in PWA and Python on server. Share a versioned HTTP schema rather than code. |
| Node/TypeScript backend | Good if the team wants one language and analysis stays a small threshold/state-machine algorithm. A TypeScript API can be entirely sound with PostgreSQL transactions. | CPU-heavy analysis should move to workers or another process so it does not block request handling. A later Python analysis service would add another runtime. [Node event-loop guidance](https://nodejs.org/learn/asynchronous-work/dont-block-the-event-loop) |
| Node API plus Python analysis microservice | Useful only if a pre-existing Node API must be retained while Python analysis becomes substantial. | Two deployments, service calls, and more failure modes before this project needs them. |

**Decision for this project:** one FastAPI server and a pure Python analysis module. Node is used to build the React/TypeScript PWA; it is not a second production API service. Choose Node for the backend instead if the team is strongly TypeScript-oriented and labeled trace experiments show the push-up algorithm remains simple. Do not run both servers merely to use both languages.

## Proposed technology stack

| Area | PWA pilot selection | Why / replacement trigger |
| --- | --- | --- |
| Nano firmware | Existing Arduino C++/ArduinoBLE; versioned compact BLE samples | Hardware works as a bench prototype. Protocol must add per-ping status, raw/filtered values, sequence, uptime, and run identity. |
| Phone collection | Web Bluetooth in Android Chrome | Lowest effort for a controlled foreground pilot. Replace with native collector if background/iPhone support is required. |
| Phone UI | React + TypeScript + Vite PWA | One codebase for live view, queue state, and reports. Keep BLE logic outside components. |
| Local persistence | IndexedDB via a small typed repository (Dexie is an option) | Transactional offline sample queue. No SQLite in a pure PWA. |
| Upload | `fetch` over HTTPS; bounded batches, retry/backoff, stable sample identity | Simple, duplicate-safe transport. Background Sync optional. |
| API and analysis | FastAPI + Pydantic + pure Python push-up module | Clear validation and reproducible algorithms. |
| Database | PostgreSQL + SQLAlchemy + Alembic | Unique sample key, ownership relations, transactions, migrations. |
| Authentication | Managed sign-in such as Firebase Auth, server-verified token | Avoid custom password handling. Authorization still checks owner on each session/report. Choice can follow existing organizational identity provider. |
| Deployment | Static HTTPS PWA hosting; Dockerized API on managed container service; managed PostgreSQL for a remote pilot | Separate static UI and API. Cloud Run/Cloud SQL are the current concrete recommendation; develop locally first. |
| Monitoring | Structured API logs; client connection/queue events; session quality metrics | Distinguishes sensor, BLE, browser lifecycle, network, and server failures. |

Version-lock dependencies when implementation starts. Do not select exact package versions in a design document before creating the projects and checking current compatibility.

## Logical modules and proposed files

This is a target layout, not a request to create scaffolding immediately. Keep the existing sketches and bench scripts; move them only if a later migration has a clear benefit.

```text
A:/arduino/
  README.md
  PROJECT_PLAN.md
  SYSTEM_ARCHITECTURE.md
  interview.md
  fitness_bench/
    fitness_bench.ino           # current firmware; revise protocol after validation
    monitor.ps1                 # bench serial diagnosis
    radar.ps1                   # existing bench display
  protocol/
    ble-v1.md                   # UUIDs, packet layout, units, status, versioning
    api-v1.yaml                 # OpenAPI contract or generated API specification
    fixtures/                   # packet and API examples, including failures
  phone-pwa/
    src/
      ble/                      # scan, connect, decode, sequence tracking
      collection/               # session lifecycle and page-visibility policy
      storage/                  # IndexedDB repositories and queue state
      upload/                   # batch/retry/acknowledgment logic
      api/                      # typed HTTP client and auth
      features/live/            # current distance, stale/missing state
      features/reports/         # report and quality explanation
      app/                      # routes, composition, shared UI state
    public/                     # icons/manifest
  server/
    app/
      api/                      # sessions, batch ingestion, finalization, reports
      auth/                     # token verification and ownership policy
      db/                       # models, transactions, repository queries
      ingest/                   # validation and duplicate/conflict behavior
      analysis/pushups/         # versioned detector and quality rules
      reports/                  # report serialization and revisions
      observability/            # structured logs and metrics
    migrations/                 # Alembic
    tests/                      # ingestion and labeled-trace tests
  samples/
    labeled_pushups/            # consented, documented validation traces
  deploy/
    local/                      # local PostgreSQL/API/PWA setup
    cloud/                      # deployment configuration when needed
```

The key module boundaries are: BLE decoding knows nothing about UI; storage knows nothing about physical push-up thresholds; upload knows sample identity and acknowledgments; analysis consumes immutable samples and produces versioned derived events. The report API exposes both the count and its evidence quality.

## First API surface

| Operation | Purpose and invariant |
| --- | --- |
| `POST /v1/sessions` | Create or upsert a client-generated session ID with push-up mount metadata. Owner comes from verified auth, not request body. |
| `POST /v1/sessions/{id}/measurements:batch` | Validate and transactionally insert samples; identical retries succeed; same key with different payload fails visibly. |
| `POST /v1/sessions/{id}/events:batch` | Record connect/disconnect/page-hidden/resumed events with stable event IDs. Can be combined with sample batches if one transaction is simpler. |
| `POST /v1/sessions/{id}/finalize` | Close at a declared input cutoff and produce an algorithm-versioned report. Idempotent on retry. |
| `GET /v1/sessions/{id}/report` | Return latest report revision, status, count when supported, quality flags, and provenance. |

The API must bound batch size, validate protocol version and physical ranges, verify user/session/device ownership, and commit before acknowledging. A sequence gap is missing BLE evidence; an upload retry is a network recovery event. Never mix the two.

## Development order and acceptance gates

1. **Measurement proof:** fix mounting geometry and collect manually labeled push-up traces. Compare sensor data at the current 2 Hz with observed reps. If top/bottom transitions are not visible, revise sampling/hardware before designing a confident counter.
2. **Protocol:** specify and implement one record per ping, run ID, sequence, uptime, status, raw and filtered values. Verify phone decoding with known packet fixtures and bench traces.
3. **PWA feasibility spike on the actual phone:** connect, receive notifications for a full set, persist to IndexedDB, then test screen lock, tab switch, app switch, connection loss, and reopen. Record which cases cause gaps. This gate determines whether PWA collection meets the intended use.
4. **Collector and local queue:** implement one active session, storage transaction per sample, stale live view, connection/page events, queue and oldest-age display. Test restart and offline behavior.
5. **Backend ingestion:** create schema/migrations, auth, transactional batch API, duplicate-safe retries, mismatched-payload rejection, and report read authorization. Test lost response after commit and concurrent duplicate uploads.
6. **Analysis:** define a versioned top -> bottom -> top detector using labeled traces; indeterminate transitions when evidence is missing; validate false counts and coverage requirements. Keep unsupported rep counts null.
7. **Report and pilot:** show count with version and evidence-quality reasons, run remote pilot, inspect actual gap and invalid rates, then decide whether native collection is needed.

**Stop condition for counting:** if the sensor placement or sampling rate does not distinguish push-ups from nearby movement at an acceptable error rate, show the raw distance/coverage report but do not ship a confident rep count. A software stack cannot repair missing physical evidence.

## Must solve now, soon, later

**Must solve now in design:** target phone/browser policy; foreground-only PWA contract; mounting geometry; per-ping protocol and stable identity; local queue and retry semantics; report quality states; owner authorization.

**Should solve soon during pilot:** ground-truth count validation; real phone PWA lifecycle test; storage quota/eviction test; measured upload backlog and latency; documented session duration and retention.

**Scale concern:** device replay, native background collector, independent analysis worker, partitioned sample tables, message broker, multiple exercise types.

**Unnecessary here:** a separate Node API beside FastAPI, a microservice per layer, real-time streaming from server to user, and a time-series database at two pings per second.

## Understanding debt and decisions

**Important invariants:** missing notification is not `no_echo`; neither is zero distance. A stored sample has one stable identity across retries. Browser hidden/closed time is not claimed as observed push-up time. A report is tied to an input cutoff and algorithm version. Rep count is absent when the evidence gate fails.

**Decision pending from product behavior:** must a session keep recording with the phone locked or another app open, and must an iPhone collect BLE data? If either is required, choose a native collector instead of a pure PWA. The report web UI may remain a PWA in either case.

**Current recommendation:** PWA + FastAPI for an Android Chrome foreground pilot; native Android collector + the same FastAPI/backend contracts for a dependable background-capable product. The project should prove measurement and collection behavior before building broad account/report features.
