# FitnessBench server — Parts 3–5

For the Android production plan and remaining release gates, see [PRODUCTION_READINESS.md](../PRODUCTION_READINESS.md). This server has a container definition but has not been deployed or tested against a real Supabase project.

## Production configuration for Android and Supabase

Build the API image from this directory with `docker build -t fitnessbench-api .`. Run it on an HTTPS managed container host with `APP_ENV=production`, `DATABASE_URL`, `AUTH_ISSUER`, `AUTH_AUDIENCE`, `AUTH_JWKS_URL`, and `AUTH_JWT_ALGORITHM` supplied as host secrets or environment settings. Do not put a database password, Supabase secret key, or service-role key in the Android app or repository. `ALLOWED_PWA_ORIGIN` is optional for a native-only release; set it to one HTTPS origin only if retaining the browser PWA.

For a Supabase project using asymmetric ES256 signing, copy the issuer and JWKS URL from the project's Auth configuration, set `AUTH_JWT_ALGORITHM=ES256`, and use the token's intended audience (typically `authenticated`). Confirm those values against a real issued access token before release. The verifier pins the configured algorithm rather than trusting the token header. Use the [Supabase JWT documentation](https://supabase.com/docs/guides/auth/jwts) and [signing-key setup](https://supabase.com/docs/guides/auth/signing-keys) for current project settings.

Use a direct PostgreSQL connection for Alembic migrations. For a long-running API container, use a direct connection when the host supports the project's IP version, or Supabase's session-mode pooler otherwise; avoid transaction-mode pooling until the application's session behavior is tested for it. Run `alembic upgrade head` as a separate release step before starting the new API image. The image has not been built locally because Docker is unavailable in this workspace. See [Supabase's connection guide](https://supabase.com/docs/guides/database/connecting-to-postgres).

The FastAPI app exposes authenticated device, session, stop, batch-upload, report, and workout-deletion routes. Four Alembic migrations create the PostgreSQL schema, durable batch receipts, and deletion tombstones. The pure push-up evidence analyzer reports coverage and quality reasons. Rep counting remains unavailable until manually labeled sensor traces justify thresholds. The root [schema_v1.sql](../schema_v1.sql) is an expanded design draft; apply the Alembic migrations here instead.

## Why the database rules matter

Several members may use one Nano, but only one session can collect from it at a time. The API will lock the device row before starting a session, and PostgreSQL's partial unique index is the final guard if two requests race or application code changes. A membership permits a new session; a report belongs only to its session participant. A measurement is uniquely identified by device run and sequence, even if two phones attempt to upload it under different sessions.

The first migration has eight tables. Part 4 adds `ingest_batches` in a second migration because the upload endpoint needs a durable answer to an identical retry after a lost HTTP response. The third migration adds a deleted state to sessions; the fourth adds `deleted_measurement_keys` to reject replay of a removed reading. Claim codes, invites, and separate analysis-run tables remain outside this version.

## Install and run

Use Python 3.12 or newer and PostgreSQL. A project-local Python 3.14 is installed at `A:\arduino\.python\python.exe` in this workspace. From `A:\arduino\server` in PowerShell:

```powershell
& 'A:\arduino\.python\python.exe' -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[test]'
$env:DATABASE_URL = 'postgresql+psycopg://USER:PASSWORD@127.0.0.1:5432/fitnessbench'
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\uvicorn.exe app.main:app --reload
```

Open `http://127.0.0.1:8000/v1/health` or `/docs`. The database URL must use `postgresql+psycopg://`. If a password contains reserved URL characters, encode them in the URL. `ALLOWED_PWA_ORIGIN` defaults to `http://localhost:5173` for local development; set it to the deployed HTTPS origin only when serving the browser PWA. CORS is only a browser access rule, not authentication.

For a production environment, set `APP_ENV=production`, `AUTH_ISSUER`, `AUTH_AUDIENCE`, and an HTTPS `AUTH_JWKS_URL`. The verifier accepts only the configured `RS256` or `ES256` algorithm with a valid signature, issuer, audience, issue time, expiry, and subject. The subject must match a registered `users.auth_subject`; an unknown subject is denied. A key-endpoint outage returns `503`, while an invalid token returns `401`. A provider has not been configured in this workspace, so authenticated live requests cannot yet complete. The test suite overrides the user dependency only inside tests.

## Provision registered identities and devices

Run these commands on an administrator machine with `DATABASE_URL` set. The provider's verified token `sub` is the `auth_subject`. The hardware ID comes from the Nano run-info characteristic. Repeating an identical command returns the same identity; conflicting device name or membership role is rejected.

```powershell
.\.venv\Scripts\python.exe -m app.provision user 'provider-subject'
.\.venv\Scripts\python.exe -m app.provision device '0011223344556677' 'FitnessBench Nano'
.\.venv\Scripts\python.exe -m app.provision membership USER_UUID DEVICE_UUID member
```

There is no public provisioning or claim-code route.

## Part 4 endpoints

All routes except health require a verified bearer token. `/v1/me` returns the server user UUID used to scope a phone queue. `GET /v1/devices` lists active memberships and advisory availability. `POST /v1/sessions` reserves a device with a client UUID and mount snapshot. `GET /v1/sessions` and `GET /v1/sessions/{id}` are participant-only. `GET /v1/sessions/{id}/metrics` gives status counts, sequence-gap sizes, and batch/deduplication counts. `POST /v1/sessions/{id}/stop` records a durable stop and releases the reservation. `POST /v1/sessions/{id}/batches` accepts up to 100 samples and 100 events in one atomic commit. OpenAPI at `/docs` has the exact request shapes.

One batch contains one device run's samples; event-only batches are allowed. Every batch ID has a saved body hash and commit receipt. An identical resend returns its original receipt, even if the upload window has since closed. A changed body under the same batch ID returns `409`. A different batch ID can resend the same samples or events; identical keys count as already present and leave `data_revision` unchanged. A key with different content, another session, or another registered device returns `409`. New evidence advances `data_revision` once per batch. The phone should delete queued records only after an acknowledged response.

The initial collection deadline is 30 minutes. An on-time Stop gives 24 hours to upload; an overdue session's upload window closes 24 hours after its original collection deadline, even if no request noticed the expiry until later. Start and upload use the device row lock to serialize decisions for one Nano; PostgreSQL also enforces the collecting-session unique index and measurement primary key. The device list is a snapshot, so Start still decides availability.

## Part 5 reports

`DELETE /v1/sessions/{id}` lets the participant remove a workout. It deletes that session's measurements, collector events, upload receipts, and reports in one transaction, hides the session from normal reads, and retains a minimal deleted-session row plus device-run/sequence keys. Those tombstones prevent a phone's delayed Start or batch retry from recreating deleted evidence. The Android production client still needs a deletion control and must clear or quarantine its matching local queue after server acknowledgment. Database backups may retain earlier copies until their configured retention expires.

After Stop and queue drain, `POST /v1/sessions/{id}/finalize` with `{"client_queue_drained":true}` locks the session's current `data_revision` and stores one immutable report for that input revision and `pushup-evidence-v1`. An identical retry returns the same report. Late accepted samples advance the input revision; a later Finalize creates a new report without altering the earlier one. `GET /v1/sessions/{id}/report` returns the newest report plus `report_stale` if newer evidence exists. `GET /v1/sessions/{id}/reports` gives paged history, and `GET /v1/sessions/{id}/measurements` gives a paged timeline, optionally limited with `through_revision` to match a report's evidence. All are participant-only.

Current reports show valid/failed ping counts, valid segment lengths, missing sequence sizes, raw-versus-filtered divergence, interruptions, mount metadata, and explicit reasons. They always return `status=insufficient_data` and `rep_count=null` because no labeled push-up trace has established a reliable top/bottom threshold. A complete upload is not evidence that an ultrasonic distance pattern represents completed push-ups. The next step is the capture procedure in [samples/labeled_pushups/README.md](../samples/labeled_pushups/README.md), followed by algorithm validation against observed reps and confounding motions.

## Test against an isolated database

Create an empty PostgreSQL database whose name ends in `_test`, then set `TEST_DATABASE_URL` to it. Apply the migration before testing:

```powershell
$env:DATABASE_URL = 'postgresql+psycopg://USER:PASSWORD@127.0.0.1:5432/fitnessbench_test'
$env:TEST_DATABASE_URL = $env:DATABASE_URL
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\alembic.exe check
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe format --check app migrations tests
.\.venv\Scripts\ruff.exe check app migrations tests
```

Integration tests refuse a database name without the `_test` suffix. They insert their own randomly identified rows and require a migrated database. A missing `TEST_DATABASE_URL` skips database integration tests, so inspect the pytest summary rather than treating a skipped run as a passed database check.

## Boundaries and next work

- `app/reservations.py` supplies the Start transaction, including overdue reservation recovery and exact client-ID retries.
- `app/auth.py` verifies the bearer token and participant ownership. The routes use it for protected requests; only the administrator CLI can provision identities.
- `app/database.py` creates a session factory; each request will get its own short-lived SQLAlchemy Session. No request should share one Session with another request.
- `app/models.py` and both migration files match according to `alembic check`. Future schema changes need a new migration.
- A real identity provider, phone-to-server run, and labeled push-up evidence remain unverified. Part 6 covers the end-to-end pilot and operations. The rep detector is gated on labeled data and is not silently treated as complete.
- [PILOT.md](../PILOT.md) gives the Part 6 runbook. The signed-token pipeline test exercises the full HTTP path with test signing keys and PostgreSQL, but it does not substitute for a real provider or Android BLE run. API logs include session/device IDs, batch outcomes, connection-loss event counts, and report algorithm/revision; they omit bearer tokens and raw request bodies.

The local verification used a separate PostgreSQL 18 cluster bound to `127.0.0.1:55432` under `A:\arduino\.pgtest`. It was not the machine's existing port-5432 database. That isolated cluster uses local test-only trust authentication; never expose it to a network.
