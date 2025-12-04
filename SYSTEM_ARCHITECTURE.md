# FitnessBench data architecture and schema

**Shared-device update:** [ARCHITECTURE.md](ARCHITECTURE.md) and [schema_v1.sql](schema_v1.sql) are the current design for multiple people using one device. The single-owner schema section below is retained as design history.

Status: design history with firmware, local phone collector, and FastAPI/PostgreSQL foundation implemented, 7 November 2026. The product scope is now a push-up session: sensor -> Nano BLE -> phone over Bluetooth -> server over the internet -> user-visible report and analytics. Session/upload/report routes remain unimplemented; use [BUILD_PLAN.md](BUILD_PLAN.md) for current progress.

## What was previously decided

The board currently measures ultrasonic distance about twice per second and sends both human-readable BLE notifications and versioned binary samples. The firmware also prints raw outcomes over USB serial. nRF Connect verified the binary characteristics, and a local PWA collector prototype reported saved samples on a phone; reload and background behavior still need verification. The repository now contains the first backend migration and health route, but no protected session or upload API yet.

Our previous architecture discussion established the *shape* of the system: a phone collects BLE readings, stores them durably, uploads batches to a server, and the server analyzes sessions and generates reports. We discussed a relational server database and a local phone database, but **did not previously select a database product or approve a final schema**. This document recommends SQLite on the phone and PostgreSQL on the server. These are proposals, not descriptions of deployed components.

The first report is for **push-ups only**. It may show a distance timeline, observed push-up candidates, a rep count when data quality supports it, and explicit evidence-quality information. Mounting geometry and a validated counting rule are still open. Distance alone does not establish exercise form, depth standards, or health conclusions.

## Problem, naive approach, and what breaks

The immediate goal is to move push-up sensor readings from the Nano through a phone to a server for analysis and a user-visible report. The sensor must be fixed in a known position relative to the moving body part; otherwise the same distance change may mean different motions.

The naive approach is to forward each BLE string to an API and insert `(timestamp, distance)` into one table. This fails in ordinary operation:

1. A BLE connection drops after a 211 mm reading. The database still shows 211 mm, although the current distance is unknown.
2. The phone receives samples 41 and 44. Without sequence numbers, the server cannot tell that two attempts are missing.
3. The phone uploads a batch, the server commits it, and the HTTP response is lost. A retry inserts the same readings twice unless the API and database recognize them.
4. The phone is offline or the app closes after receiving BLE data. Readings disappear unless they were written locally before upload.
5. A firmware median filter reports 211 mm even though the latest pulse failed or was an outlier. Storing only the displayed value makes later analysis and filter corrections impossible.
6. A phone clock changes. Ordering samples by phone wall-clock timestamps alone can reverse their apparent order.
7. A report treats missing data as no movement and makes a confident but unsupported claim.

These lead to the design requirements below: explicit outcome per measurement attempt, ordered identity, durable delivery, duplicate-safe ingestion, provenance, and report completeness.

## Recommended system boundary

```mermaid
flowchart LR
    S[Ultrasonic sensor] --> N[Nano: measure each ping]
    N -->|BLE samples and run metadata| P[Phone collector]
    P -->|local transaction| Q[(SQLite upload queue)]
    Q -->|HTTPS batches and retries| A[Ingestion API]
    A -->|database transaction| D[(PostgreSQL)]
    D --> W[Versioned push-up analysis]
    W --> R[Versioned report]
    D --> L[Live and historical queries]
```

The user views the report through a phone or web client authenticated to the server. Uploading and report generation are separate steps: a pending upload must not be represented as a completed report.

**Nano:** Produce an outcome for every scheduled ping. Include raw measurement, filtered display value, status, sequence, and device uptime. Keep sensing and BLE responsive. Do not ask this small device to decide what constitutes an exercise rep.

**Phone:** Own the BLE connection, record connection events, attach its receive time, validate and save samples locally, and retry uploads. The phone is a transport and local display. It may show preliminary feedback, but server reports should have explicit algorithm versions.

**Server:** Authenticate the upload, reject malformed or unauthorized data, insert each sample once, retain input history, calculate derived results, and expose report completeness. The server should not infer that a missing sample means zero distance or no movement.

The recommended first stack and its alternatives are explained in [interview.md](interview.md). The first implementation can run bounded analysis on session finalization in the API process; move it to a durable job worker when measured latency or load requires that separation.

### Why a phone queue is required

The phone can receive a notification while the network is unavailable. A direct BLE-to-HTTP bridge would discard it. Write the sample to SQLite first, then upload. Mark records acknowledged only after the server confirms a committed batch. If the response is lost, retry the same records; the server's uniqueness rule makes this safe. This provides *at-least-once delivery from the phone to the server with effectively one stored row per sample*. It cannot recover a BLE notification the phone never received.

## Measurement contract before database tables

The current BLE characteristic contains a text string with only the filtered/display result. It does not carry all fields needed below. A protocol revision is required before a backend can make strong completeness or provenance claims.

Proposed logical sample (field names, not a final wire encoding):

```json
{
  "protocol_version": 1,
  "device_run_id": "boot-or-run-token",
  "sequence": 1042,
  "device_uptime_ms": 521000,
  "status": "valid",
  "raw_distance_mm": 211,
  "filtered_distance_mm": 211
}
```

`status` is one of `valid`, `no_echo`, or `invalid_echo`. Distances are `null` when no trustworthy distance exists. The raw value reflects the measurement attempt; the filtered value is for display and is identified by `firmware_version` and `filter_version` in run metadata. If a failed ping retains an earlier display value, the sample still says `no_echo` and the retained display value is either omitted or explicitly marked as held. The server must never mistake it for a new valid distance.

Increase `sequence` **for every ping attempt**, including failures. A sequence gap then means the collector did not receive one or more outcomes. It does not by itself reveal whether the loss occurred in the device, BLE link, or phone process. Record a new `device_run_id` on reboot so sequence zero after reboot is not mistaken for an old sample. Exact run-token generation needs a firmware decision: a random boot token avoids flash writes but needs verified entropy; a persistent boot counter is deterministic but writes flash on each boot. The phone should also record its own connection ID and connect/disconnect times.

Use compact binary BLE samples with a documented version and endianness once the fields are fixed. A short text format remains useful for bench debugging, but is costly to parse and may outgrow a small BLE notification payload. Run metadata can be read once on connection, allowing each sample packet to stay small. The precise encoding must be tested against the negotiated BLE payload size and the phone implementation.

## Time and freshness

These are three different times:

- `device_uptime_ms`: when the board took the measurement, relative to its boot; useful for spacing and ordering within a run.
- `received_at_utc`: when the phone received it; useful for relating data to a session, but the phone clock can change.
- `ingested_at_utc`: when the server committed it; useful for operational audit, not as measurement time.

The phone should also save a monotonic receive offset within its own collection run. It can pair phone UTC and monotonic time at the start of a connection to estimate an event's UTC time. Preserve original fields so a later clock correction is possible. Do not promise subsecond agreement between board and server without measuring clock offset and drift.

**Current value is a query, not a permanently stored truth.** For a live display, return the latest valid sample only when the collector says the device is connected and the sample age is below a configured limit. With a nominal 500 ms ping interval, a 1.5–2 second limit is a starting hypothesis to test, not a universal constant. On disconnect or expiry, show `unknown/stale`. Historical reports should display the missing interval, not carry the last value forward as observed data.

## Proposed server schema

This is a logical PostgreSQL model. Exact SQL types and migrations should be finalized with the phone/API implementation. `owner_user_id` assumes authenticated user-owned sessions; replace that relationship if the product is anonymous or organization-owned.

| Table | Essential columns | Why it exists |
| --- | --- | --- |
| `devices` | `id`, `owner_user_id`, `registered_at`, `model` | Stable server identity and authorization. A BLE address alone is not an ownership proof. |
| `sessions` | `id`, `owner_user_id`, `device_id`, `exercise_type = 'push_up'`, `mount_config_id`, `started_at`, `ended_at`, `state`, `created_at` | Groups a collection period and provides a report boundary. Phone can generate a UUID offline. |
| `mount_configs` | `id`, `device_id`, `sensor_position`, `target_surface`, `distance_direction`, `calibration_version`, `created_at` | Records how distance relates to a push-up. Do not compare rep traces from different geometry without this context. Initial fields may be simple user-entered labels until calibration is validated. |
| `device_runs` | `id`, `device_id`, `run_token`, `firmware_version`, `filter_version`, `protocol_version`, `first_seen_at` | Separates sequence spaces across board restarts and records provenance. |
| `collector_connections` | `id`, `session_id`, `device_run_id`, `connected_at`, `disconnected_at`, `disconnect_reason` | Distinguishes connection loss from an echo failure. Close an unclosed interval as `unknown` after collector recovery. |
| `measurements` | `session_id`, `device_run_id`, `sequence`, `device_uptime_ms`, `phone_received_at`, `phone_monotonic_ms`, `ingested_at`, `status`, `raw_distance_mm`, `filtered_distance_mm`, `connection_id` | Immutable facts received by the phone. Unique `(device_run_id, sequence)` within the device identity; enforce session/device ownership. |
| `analysis_runs` | `id`, `session_id`, `algorithm_name`, `algorithm_version`, `parameters`, `input_cutoff`, `status`, `started_at`, `completed_at` | Lets a push-up report be reproduced and recalculated after an algorithm change. |
| `rep_candidates` | `id`, `analysis_run_id`, `start_uptime_ms`, `end_uptime_ms`, `decision`, `reason_flags`, `evidence_json` | Derived movement cycles. Distinguishes accepted, rejected, and indeterminate candidates without changing raw samples. |
| `reports` | `id`, `analysis_run_id`, `rep_count`, `report_status`, `quality_metrics_json`, `result_json`, `generated_at` | Stores the conclusion and its evidence quality. `report_status` can be `usable`, `limited`, or `insufficient_data`; `rep_count` is null when unsupported. |

Recommended constraints and indexes:

- `measurements`: unique `(device_run_id, sequence)`; index `(session_id, device_uptime_ms)` or `(session_id, phone_received_at)` for timeline queries. If a run token is only unique per device, use `(device_id, run_token, sequence)` in the underlying uniqueness path.
- `status = 'valid'` requires a non-null, physically plausible raw distance; failure statuses require `raw_distance_mm IS NULL`. A filtered value on failure must have an explicit `held` marker if retained.
- `sequence >= 0`, `device_uptime_ms >= 0`, and `ended_at >= started_at` when the session has ended.
- A session's device and owner must match the uploaded run and authenticated principal. Validate this in the API and database transaction; do not trust client-supplied ownership fields.
- Preserve raw samples on correction. Create a new `analysis_run` and report instead of overwriting the old conclusion.

Do not force raw measurement records into `rep_candidates`. A rep is an interpretation of multiple readings and has an algorithm version and confidence/completeness requirement. Workout plans, exercise catalogs, sets, and other exercises are outside the first scope.

### Phone-side schema

SQLite needs fewer tables than the server:

| Table | Contents |
| --- | --- |
| `local_sessions` | Client UUID, start/end state, device ID, server acknowledgment state |
| `local_measurements` | Complete received sample, local receive times, connection ID, upload state |
| `local_connection_events` | Connect, disconnect, restart, collection paused/resumed, upload state |
| `upload_batches` (optional) | Batch ID and attempts for debugging; individual row acknowledgment is still required |

The phone should commit a received sample before presenting it as safely recorded. Limit queue size according to an explicit retention policy, surface storage-full errors, and avoid silently deleting unacknowledged samples. A long offline session at two samples per second is small enough for ordinary local storage, but retention should still be bounded and measured.

## API and partial-failure behavior

Proposed upload: `POST /sessions/{session_id}/measurements:batch` with authenticated HTTPS, a client batch ID, protocol version, and ordered samples. The server validates the whole request, starts a database transaction, inserts new rows with the unique sample key, records any connection events, commits, then acknowledges accepted and previously accepted IDs. A malformed or unauthorized batch should fail with a clear error; the phone should not retry permanently invalid data forever. A transient server/network error leaves records queued for retry with backoff.

The batch ID helps trace retries, but sample identity is the core deduplication key. A single batch can contain some already inserted samples after a crash or partial earlier workflow. Either insert the entire batch atomically or return precise per-item results; atomic batches are simpler here. The HTTP response is not evidence of commit until the server has actually committed.

If an incoming sample key already exists, verify that its stored payload and session match the retry. A conflicting payload under the same identity is a protocol/data-integrity error, not a successful duplicate. Concurrent finalization and late upload must use a transaction or session-level lock so a report's input cutoff identifies exactly which committed samples it used.

Session close is another partial-failure case. The phone may go offline before sending `ended_at`. The server should support a session state such as `open`, `closed`, and `abandoned/unknown_end`, with a timeout policy. Analysis should record its `input_cutoff` so late uploads can trigger a new report rather than quietly changing the meaning of an existing one.

## Approaches and trade-offs

### Database choice

| Approach | Benefits | Costs / when to choose |
| --- | --- | --- |
| SQLite on phone + PostgreSQL on server **(recommended)** | Durable offline queue, relational constraints, simple queries, transactions, familiar operations | Two schemas and sync logic. Appropriate for phone collection and server reports. |
| Phone-only SQLite with file export | Fastest prototype, no backend operations | No central analysis, multi-device access, or server-generated reports. Use only if server delivery is deferred. |
| Server document database | Flexible event documents | Relationships, uniqueness, report queries, and transactional ownership checks still need design. Choose if the broader platform already operates one well. |
| Managed time-series store | Efficient large telemetry retention and aggregation | More infrastructure and often weaker fit for sessions, users, ownership, and reports. Reconsider only when measured volume/query load warrants it. |
| Message broker before database | Can decouple very high ingestion and many consumers | Adds ordering, replay, and operational work. Unnecessary at the current two-sample-per-second scale. |

PostgreSQL is recommended because the core entities are relational and the required unique key, foreign keys, and transactions are straightforward. This recommendation changes if an existing platform already has a well-operated database and switching would cost more than it saves. SQLite is recommended on the phone because local transactions and offline persistence are needed; the mobile platform's standard durable database wrapper can provide it.

### Handling missing BLE data

| Approach | What it solves | Trade-off |
| --- | --- | --- |
| Sequence numbers and explicit gaps **(now)** | Detects omissions and makes report confidence honest | Cannot reconstruct missing values. |
| Device ring buffer and replay | Recovers short disconnects | Requires device memory, replay protocol, overrun rules, and careful ordering. |
| Persistent device logging | Survives power loss | Adds storage hardware/flash wear and recovery complexity. |

Start with detected gaps. Add replay only if the report's promised accuracy requires continuity and field measurements show gaps matter.

### Where to filter and analyze

| Approach | Benefits | Costs |
| --- | --- | --- |
| Filter only on Nano | Smooth live display; low phone work | Raw evidence lost unless also transmitted; updating logic requires firmware rollout. |
| Send raw outcome and filtered display **(recommended now)** | Good UX and reproducible server analysis | Slightly larger protocol and storage. |
| Raw only, filter on phone/server | One canonical input; flexible algorithms | Live display needs local processing; more work across clients. |

The Nano can retain its small median filter for the radar while also sending each raw outcome and filter metadata. Server analysis should run from the least processed trustworthy input available.

### Report timing

| Approach | Benefits | Costs |
| --- | --- | --- |
| Analyze on every upload | Near-live reports | Repeated work and more provisional states. |
| Analyze after session close **(recommended initially)** | Simple, reproducible input boundary | Report waits until close and upload completion. |
| Scheduled or queue-driven analysis | Handles many sessions and retries | Additional worker/queue lifecycle. Add when synchronous post-close work becomes slow. |

## Security and trust boundaries

BLE proximity or a reported BLE address does not authorize a server upload. The phone API must use authenticated user/session credentials over HTTPS. The server checks device ownership, session ownership, payload bounds, rate limits, and size limits. Treat all client values as untrusted, including timestamps, sequence, and distances. A registered device identity helps association but does not by itself prove the physical sensor generated the data. If the reports later support consequential claims, consider signed device data or an attestation scheme; that is unnecessary for a bench prototype.

Store only data the product needs. Decide whether session metadata identifies a person before choosing retention periods and access controls. Report access must be scoped to the session owner (or a defined organization role). Do not put user identifiers in BLE advertisements.

## Push-up analysis and report contract

**Physical prerequisite:** document where the ultrasonic sensor points, which body part or surface reflects the pulse, the direction of distance change during a descent, and the expected working range. Test multiple complete push-ups and non-push-up motions with a human-observed ground-truth count. At the current nominal 2 Hz, a quick push-up may have very few samples per phase. We must measure whether this rate resolves the top and bottom positions before promising a reliable count. A faster sampling rate is an option only after testing ADC/BLE timing and echo behavior; collecting more noisy values alone does not create better evidence.

**Candidate algorithm, pending validation:** use raw valid distance, a documented smoothing rule, two position bands (top and bottom), hysteresis to avoid threshold chatter, a minimum/maximum plausible cycle duration, and a state machine requiring a complete top -> bottom -> top transition. Mark a candidate `indeterminate` if a gap or invalid segment crosses a critical transition. Require a known starting position or wait until one is observed. Parameter values come from recorded push-up traces, not guesses in this document. Store algorithm version and parameters in `analysis_runs`. The report shows accepted reps and the number of indeterminate candidates; it does not silently count an incomplete cycle.

**Report v1:** session time, accepted rep count *if supported*, distance trace with missing periods visible, valid/no-echo/invalid counts, BLE disconnection and sequence gaps, and a plain quality label (`usable`, `limited`, `insufficient_data`) with reason flags. If the sensor placement, calibration, or sampling density is unvalidated, show distance and data-quality analytics but keep rep count explicitly experimental or unavailable. Do not claim form correctness or exercise quality from one distance axis.

The user-visible quality label is separate from operational health. A successfully uploaded session can still be unusable for counting; an offline session can still contain valid measurements awaiting upload. A report is final only for a declared input cutoff and algorithm version. Late uploads produce a new report revision.

## Metrics to include in the first release

Metrics must have a defined owner, denominator, and action. The server calculates historical session/evidence metrics from immutable samples; the phone calculates live connection, queue, and upload metrics and uploads those events. Use device uptime and sequence for order within a run. Do not calculate sample timing from server arrival time.

| Metric | Definition and owner | Why it matters / action |
| --- | --- | --- |
| Sequence gap rate and size distribution | Server: missing sequence numbers between observed samples in the same device run, divided by expected numbers between first and last observed sequence; also count gaps by length (1, 2-3, 4+). Break down by session and BLE connection. A gap at the beginning/end with no bounding sample has unknown size. | Reveals lost outcomes. A large gap during a possible rep makes its count indeterminate. Investigate BLE collection if gaps cluster by connection. |
| Outcome rates and runs | Server: valid, `no_echo`, and `invalid_echo` attempts divided by *received* attempts. Also longest consecutive failure run and number of failure bursts. Report sequence gaps separately; never put missing packets in the sensor-failure denominator. | Random misses and sustained failure suggest different sensor or positioning problems. Long runs reduce count confidence. |
| Disconnected duration and connection length | Phone records intervals; server sums known disconnected time within session and shows distribution/median of connected interval lengths. Mark unclosed intervals as unknown rather than inventing an end. | Explains lost coverage and whether the app/device connection is stable. |
| Sample age / staleness | Phone: display time minus phone receive time; live view becomes stale after a tested threshold. Server: latest sample age at analysis is diagnostic only, not a historical exercise quality measure. | Prevents an old distance from appearing live. Alert or display `unknown` after expiry. |
| Queue depth and oldest unacknowledged age | Phone: number of persisted but unacknowledged samples and elapsed time since oldest receipt. Track maximum during a session, plus current value. | Shows network/backlog problems before local storage is exhausted. The UI can show `upload pending`. |
| Upload outcomes | Phone/server: committed batches, safe duplicate retries, transient failures, permanent validation/authorization rejections, and time until acknowledgment. Count permanent rejections per sample as well as batch. | A retry is normal; repeated permanent rejection means a protocol or account problem and must be surfaced, not retried forever. |
| Raw versus filtered divergence | Server: distribution of `abs(raw_distance_mm - filtered_distance_mm)` for valid samples, plus sustained divergence windows. Record filter version. Exclude held values on failed attempts. | Finds filters that lag real motion or hide outliers. Review alongside the raw trace before tuning. |
| Physical plausibility flags | Server: out-of-range distance, abrupt jumps exceeding calibrated plausible movement, and sustained flatline while valid. Thresholds depend on mount geometry and observed push-up traces. Flags are evidence annotations, not automatic deletion. | Identifies likely reflection/wiring issues and explains why a rep was rejected. |
| Continuous usable segments and time to first valid | Server: time from session start to first valid sample; distribution and longest duration of uninterrupted valid samples with no sequence gap, connection break, or excessive time separation. | A high overall valid percentage can still hide gaps at every top/bottom transition. Long continuous segments support candidate detection. |
| Movement-window sample density | Server analysis: valid samples per second and largest gap inside each *candidate* push-up window, compared with session baseline. Only compute after the candidate algorithm and mounting are validated. | Shows whether the 2 Hz stream resolves each rep. Candidate windows near missing data are marked indeterminate. |
| Report completeness and usability | Server: show valid fraction of expected in-session attempts **plus** missing sequence count, disconnected/unknown duration, failure bursts, continuous-segment lengths, and indeterminate candidate count. An algorithm-versioned rule assigns `usable`, `limited`, or `insufficient_data`; thresholds require ground-truth validation. | Gives the user an honest answer about whether the rep count is supported. Do not collapse these into an unexplained numeric score. |

Definitions must handle a reboot and a disconnected tail: sequence gaps are calculated only inside a known run and between observed endpoints; disconnected time is a separate coverage measure. A nominal `session_duration / 500 ms` denominator may estimate expected attempts, but device scheduling jitter, reboot, and missing end events make it an estimate. Preserve both counts and rates, and show `unknown` where bounds are unavailable. For metrics based on movement windows, avoid declaring a window healthy merely because a gap hid a movement.

### Metrics deliberately deferred

| Metric | Why defer / condition for adding |
| --- | --- |
| Gap impact score weighted by movement versus rest | Movement during missing data is unknowable. Start with gaps overlapping observed candidate windows and explicit indeterminate candidates. Add a weighted score only after validating the movement detector and its uncertainty handling. |
| Phone-device clock offset drift and ordering reversal fraction | The Nano currently sends no synchronization exchange. Uptime plus phone receive time supports order and coarse consistency, but one-way BLE delay confounds precise offset. Add a ping/response clock protocol only if cross-device alignment or tight live latency requires it. |
| Velocity and acceleration noise floor | At 2 Hz, numerical derivatives amplify ultrasonic noise and may miss short phases. First validate distance traces and counting. Add derivative-based features only if measured signal quality and sampling rate justify them. |
| Full measurement-to-server latency distribution | Phone persistence-to-server-commit is measurable now once apps exist. True device-measurement-to-phone latency needs synchronized clocks or an explicit bounded estimate. Record stage timestamps, but do not label their difference as exact end-to-end latency. |
| Long-term retention/storage pressure dashboards | Start with local queue depth, oldest age, database size, and explicit retention policy. Build capacity dashboards when real offline duration and session volume are known. |

## Observability and recovery

Instrument the first-release metrics above. Keep an operational view for the engineer (sensor outcomes, BLE gaps, queue and API failures) and an evidence view for the user/report (coverage, invalid periods, candidate support). The diagnostic question is: *where did data stop, and did that gap affect a claimed push-up rep?* This separates sensor failure, radio loss, phone storage/network issues, server failure, and insufficient motion evidence.

Recovery rules:

1. Phone restart: reopen SQLite, resume unfinished session if appropriate, retry queued records.
2. Server restart: committed rows survive; uncommitted batch retries safely.
3. BLE reconnect: create a connection interval, read run metadata, continue sequence tracking or mark a reboot.
4. Late upload after report: keep old report immutable; generate a new analysis run/report revision with the added input.
5. Device reset: new run identifier and sequence space; do not stitch sequence numbers across reboot without evidence.

## Priority and important invariants

**Must solve now for credible push-up reports:** define one outcome per ping, detect gaps, distinguish stale from current values, durably queue phone data, deduplicate uploads, keep raw versus filtered provenance, validate authorization, record sensor placement, and represent incomplete sessions. Validate whether 2 Hz distance traces resolve complete push-up cycles before treating a rep count as reliable.

**Should solve soon:** verify known-distance accuracy and repeatability, settle the sensor power arrangement, collect labeled push-up and non-push-up traces, define count and quality thresholds against those traces, establish retention limits, and test phone restart/network loss/reconnect.

**Scale concerns:** table partitioning, asynchronous workers, broker-based fanout, device replay, and high-volume aggregate storage. Introduce these when actual rate or latency demands them.

**Unnecessary here:** microservices, distributed stream processing, a time-series database, and exactly-once transport claims. Database uniqueness plus retry is sufficient for duplicate-safe storage.

Important invariants:

- `no_echo`, `invalid_echo`, and missing notification are three different conditions.
- No echo or missing data is never represented as `0 mm` or “no movement.”
- A sample's identity remains stable across phone upload retries.
- A valid historical measurement is immutable; analysis and reports are versioned derivatives.
- A report states the amount of valid, invalid, missing, and disconnected data supporting it.
- A live distance becomes stale after a defined age or disconnect.
- The sensor's 5 V ECHO must reach Nano A6 only through the verified voltage divider; the data architecture does not make unsafe hardware readings trustworthy.

## Major architectural decisions and understanding debt

| Decision | Current recommendation | When to revisit |
| --- | --- | --- |
| Phone persistence | SQLite queue before upload | If the phone is no longer the collector |
| Server database | PostgreSQL | If the surrounding product has an established managed database or measured telemetry scale changes the economics |
| Ingestion | HTTPS batches, retry, unique sample key | If latency or throughput requirements justify streaming |
| Analysis boundary | After session close, versioned | If live coaching becomes a product requirement |
| Missing BLE data | Detect and report gaps | If evidence shows replay is necessary for report validity |
| Raw data | Preserve per-ping outcome | If privacy/retention requirements require shorter raw-data lifetime |

**Understanding debt:** Exactly where is the sensor mounted for push-ups, and what reflects the pulse? Is 2 Hz enough to observe top and bottom positions across slow and fast reps? What are acceptable missing-data and distance-error rates for a rep count? How is a user/device enrolled? Must data survive a phone being away from the board? Are sessions usable offline and for how long? What retention and deletion rules apply? What is the final measured sensor power configuration? These answers can change the counting rule and completeness policy.

## Engineering interview questions

Worked answers and stack trade-offs are in [interview.md](interview.md#ten-interview-questions-with-answers).

1. Why does an HTTP retry require a stable per-sample key even when every request has a batch ID?
2. What does a sequence gap prove, and what can it not prove?
3. Why are device time, phone receive time, and server ingestion time all retained?
4. How can the server avoid showing a stale distance as a current one?
5. Why should `no_echo` be stored differently from a missing notification and from `0 mm`?
6. What happens if the server commits a batch but its acknowledgment never reaches the phone?
7. How would a report change if late samples arrive after it was generated?
8. Why is the filtered value insufficient for rerunning an improved analysis algorithm?
9. Which evidence would justify adding device-side replay or a message broker?
10. What would make a rep count or exercise-quality claim unsupported even if the distance stream is complete?
