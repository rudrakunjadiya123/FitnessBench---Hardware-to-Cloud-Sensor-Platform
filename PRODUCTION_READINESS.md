# FitnessBench production readiness

Status: **not ready to release** (16 November 2026). This page distinguishes implemented software from checks requiring a phone, Nano, Supabase project, and real push-up recordings. Do not show a rep count or describe the app as production ready until the gates below pass.

## Problem → simple approach → what breaks

A browser page can receive Nano BLE readings while visible. A simple release would deploy the PWA and API, pick a distance threshold, and call the number a push-up count. When the phone locks, Android may suspend the page and lose BLE notifications. The Nano has no replay buffer, so the missed movement cannot be recovered by upload retries. Even a complete stream may reflect the floor or a partial movement, and no labeled recordings establish a valid count. The server also needs real sign-in, data deletion, backup/restore, and a tested deployment.

## Important invariants

1. A completed rep is counted only from validated sensor evidence; missing or ambiguous movement yields an indeterminate result, never a fabricated zero or count.
2. A received BLE packet is committed locally before the UI or uploader calls it saved. The device run and sequence preserve its identity across reconnects and retries.
3. One person owns a session and report. Sharing a Nano grants use, not access to another person's history.
4. A phone lock must not silently turn a collecting session into an apparently complete set. The collector records connection and interruption evidence.
5. Deleting a workout removes its raw measurements and reports, and a delayed upload cannot recreate it. Backup retention is stated to the user.
6. Production tokens are verified against the configured issuer, audience, signing algorithm, and JWKS. No service-role key or database password goes into a phone app.

## Decisions and trade-offs

| Decision | Options and consequence | Recommendation | Revisit when |
| --- | --- | --- | --- |
| Locked-phone collection | PWA is smallest but may stop on lock; native Android can run a user-started BLE foreground service with a visible notification | Native Android for v1; keep PWA as a diagnostic tool | iPhone becomes required, or phone tests prove a different model reliable |
| Phone data | Memory loses readings on process death; local SQLite survives process and network loss | Persist every packet and pending upload in account-scoped SQLite before acknowledgment | Data volume shows SQLite is inadequate |
| Upload | Keep the BLE service alive for network requests, or send durable batches separately | BLE service writes locally; a bounded uploader retries without deleting data before server acknowledgment | Measured traffic requires a more complex queue |
| Identity and database | Separate providers add setup; Supabase offers Auth and PostgreSQL together | Supabase Auth with asymmetric JWT signing plus managed PostgreSQL; retain FastAPI authorization checks | Another provider or database host is required |
| API deployment | Run on a laptop or a managed long-running host | Managed HTTPS container for FastAPI; run migrations as a separate deployment step | Hosting and budget requirements select a specific platform |
| Count algorithm | Ship guessed top/bottom thresholds or wait for ground truth | Keep `rep_count: null` until fixed-mount, labeled held-out traces meet agreed error limits | Sensor geometry or sampling changes |

Android's [BLE background guidance](https://developer.android.com/develop/connectivity/bluetooth/ble/background) describes a `connectedDevice` foreground service for ongoing notifications. Supabase's [JWT guide](https://supabase.com/docs/guides/auth/jwts) documents project JWKS; use an asymmetric signing key. Supabase recommends a [direct or session-mode database connection](https://supabase.com/docs/guides/database/connecting-to-postgres) for a persistent backend, and a direct connection for migrations.

## Release gates

### Must solve now

- Build and test the native Android collector with BLE reconnect, a `connectedDevice` foreground service, account-scoped local storage, durable Stop, and bounded upload retries. Lock the screen during a real session and compare received sequence numbers with serial output.
- Configure a Supabase project and sign-in flow. Verify real access tokens through the API, provision members, and confirm one member cannot read another's report. The API now supports a configured `ES256` or `RS256` verifier; a project and live-token test are still absent.
- Capture labeled slow, normal, fast, incomplete, and non-push-up sets at a fixed mount. Split tuning and held-out validation by session or person. Define acceptable false counts, missed counts, and indeterminate results before enabling a detector.
- Add a deletion control in the native Android app and test it with the user's local queue. The API now removes raw evidence and reports and retains minimal retry tombstones; backup recovery behavior remains unverified.
- Choose and configure HTTPS API hosting and managed PostgreSQL. Apply Alembic migrations separately, test a backup restore, and run the full PostgreSQL integration suite against an isolated `_test` database.
- Run the Android/Nano/API pilot in [PILOT.md](PILOT.md), adapted for the native collector. Record observed results for phone lock, BLE loss, network loss, app process death, server restart, shared-device use, and recovery.

### Should solve soon

- Decide how users request account deletion and how long deleted records remain in database backups. "Keep until I delete" applies to active rows; Supabase backup retention depends on the selected plan and recovery option.
- Add release checks and deployment automation only when a hosting and source-control service is chosen. The unused GitHub workflow was removed at the user's request.
- Set operational limits from measured sessions: collection deadline, upload grace, queue size, storage pressure, alerts, and support recovery steps.

### Scale concerns

Device-side BLE replay, independent analysis workers, multi-region deployment, and database partitioning need measured demand or failure evidence. They are not launch prerequisites for one Nano at two pings per second.

### Unnecessary here

A second API service, broker, microservices, and an iPhone collector are outside Android v1. iPhone background BLE is a separate implementation and validation project.

## Current verification

- Phone PWA: production build and four unit tests pass. The service worker now caches only static app resources, not same-origin API responses.
- Native Android: Java sources compile against Android SDK 36; the protocol decoder passes documented run/sample packets. The `connectedDevice` service and local SQLite write path are implemented but have not been packaged by Gradle or exercised on a phone. Account-scoped storage, sign-in, upload, report, and deletion UI remain open.
- Server: 25 tests pass against a fresh isolated PostgreSQL 18 database; Alembic migration drift, Ruff lint, and format checks pass. The temporary test cluster was stopped and removed. The API container has not been built locally because Docker is unavailable.
- The current server report intentionally returns `rep_count: null`. No labeled push-up trace exists in `samples/labeled_pushups/`.

## UNDERSTANDING DEBT and interview review

- Which physical surface does the sensor measure during a full rep, and can 2 Hz observations distinguish a fast rep from a partial movement?
- What exactly survives an Android process kill: the last committed packet, the active session, the BLE connection, and the Stop intent?
- Why does a foreground service improve locked-screen collection but still need reconnect and gap detection?
- How do a lost HTTP acknowledgment and an account change affect the local upload queue?
- Why can a deleted workout reappear if a saved phone batch or Start retry is allowed after deletion?
- How will a restored database backup preserve deletion requests made after that backup?
