# FitnessBench end-to-end pilot

Status: prepared on 8 November 2026. Automated API checks pass, but no provider account or Android device was available for a live run in this session. A push-up count remains unsupported until real labeled traces establish the detector.

## What the pilot must prove

One registered person uses the Nano, records a short push-up set on Android Chrome, survives a brief internet interruption, stops, uploads, and sees a versioned evidence report. A second member can use the Nano afterward but cannot read the first person's session or report. The report must distinguish failed pings, missing notifications, a BLE disconnect, and an unvalidated rep count.

## Prepare a local pilot

1. Use a separate PostgreSQL database for pilot data. Do not put real workouts into the isolated `fitnessbench_test` database or apply the root `schema_v1.sql` design draft. From `server/`, run `alembic upgrade head` against the pilot `DATABASE_URL`.
2. Configure an OIDC provider that issues RS256 access tokens with a stable `sub`, the expected issuer and audience, and an HTTPS JWKS endpoint. Set `AUTH_ISSUER`, `AUTH_AUDIENCE`, `AUTH_JWKS_URL`, `DATABASE_URL`, and `ALLOWED_PWA_ORIGIN`. [server/.env.example](server/.env.example) lists the required names without usable credentials. For an ADB localhost pilot, set `APP_ENV=local`; this does **not** disable token verification. Production mode requires HTTPS for the PWA origin.
3. Run `python -m app.provision user PROVIDER_SUBJECT` for each participant. Read the Nano hardware ID from run info, then run `python -m app.provision device HARDWARE_ID 'FitnessBench Nano'` and `python -m app.provision membership USER_UUID DEVICE_UUID member` for both people. Use the verified provider `sub`, not a display name or email, as the subject.
4. Start the API from `server/` with `.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000`. Verify `/v1/health` and `/docs`. In a separate terminal, start the PWA from `phone-pwa/` with `npm run dev`.
5. Connect the Android phone with USB debugging and check `adb devices`. It must say `device`, not `unauthorized`. Run `adb reverse tcp:5173 tcp:5173` and `adb reverse tcp:8000 tcp:8000`. Open `http://localhost:5173` in Android Chrome. Connect the Nano only from the PWA, not simultaneously from nRF Connect. The current PWA uses a temporary manual provider-token field; tokens remain in tab memory and must be refreshed after reload.

## Run the observed checks

| Check | Action | Pass evidence |
| --- | --- | --- |
| Sensor geometry | Fix the final mount. Move a flat target between two measured distances, then record the actual mount and target. | Raw values move in the expected direction; status and outliers are visible. This does not by itself validate push-ups. |
| First member | Sign in with a provider-issued token, connect Nano, Start, observe several pings, Stop, then generate report. | `/v1/me` matches the provisioned user, queue drains, report revision and measurement timeline appear. `rep_count` remains unavailable until validation. |
| Shared device | While first member collects, second tries Start; after Stop, second tries again. | First attempt returns `DEVICE_BUSY`; later Start succeeds. Second member receives 404 for first member's session/report. |
| Internet loss | After Start, disable the phone's internet path while leaving BLE connected; collect, Stop, restore network, tap Upload pending. | Samples and Stop intent remain local during outage; server receives one row per sample after retry. The oldest pending age grows while offline and clears after acknowledgment. |
| BLE loss | Disconnect the Nano during collection, then reconnect within the same session. | Live distance becomes stale immediately; disconnect event is stored; sequence gaps appear only if sequence numbers were missed. |
| Reload | Reload during a test collection, reconnect account, then upload. | Previous local session becomes interrupted with a durable Stop intent. No old local-owner samples move into another account. |
| Lost response | Resend a committed batch with the same body and ID, or repeat the automated pipeline test. | Original receipt returns; revision and sample count do not increase. |
| Server restart | Restart the API after it commits a batch, before retrying from the phone. | PostgreSQL receipt survives; retry still returns the original result. |

Do these checks with short sessions first. Keep the PWA visible during the set. A successful build or a nRF Connect capture is not proof that Android Chrome continues BLE notification delivery when hidden or locked. Record the actual observed behavior rather than treating the service worker as background BLE support.

## Capture the first labeled push-up dataset

Perform separate slow, normal, fast, incomplete, and non-push-up movement sets with a fixed mount. Have an observer count **completed** reps and note the sensor position, reflecting target, pace, and interruptions. After generating each report, enter the observed count and notes under **Pilot evidence capture**, then download the full labeled JSON. Save it in `samples/labeled_pushups/` with an anonymous set ID. Do not edit the original measurements. A count-only label can check total-error rates; transition-level tuning may require observer timestamps or a consented video recorded separately.

The current `pushup-evidence-v1` analysis deliberately returns `rep_count: null`. Before enabling a counter, choose an explicit mounting protocol and acceptable false-positive, false-negative, and indeterminate rates. Split captures into tuning and held-out validation sets by person or session. If 2 Hz misses top/bottom transitions, increase sampling or change sensing before adjusting software thresholds.

## Observe and recover

- API logs record session start/stop, batch commit/retry, disconnect-event count, rejected request code, and report version/revision. Use session and device IDs to connect the entries; never log bearer tokens or raw bodies.
- `GET /v1/sessions/{id}/metrics` derives status counts and sequence-gap sizes from stored measurements. The report adds valid-segment lengths, raw-versus-filtered divergence, and quality reasons. Compare these with the phone's pending count and oldest pending age.
- If an upload is rejected permanently or a 24-hour upload window closes, **Download local evidence** before clearing browser storage. The export contains the current owner's still-local sessions, samples, events, and saved batch bodies; it contains no bearer token. The app does not silently reassign that evidence to another account.
- A report whose `report_stale` flag is true predates accepted late samples. Generate a new revision after the queue drains; preserve both report rows.
- The initial 30-minute collection deadline and 24-hour upload grace are policy starting values. Review them after observing real offline periods. A separate broker, analysis worker, and database partitioning are unnecessary at the current workload.
- There is no automatic server-side deletion yet. Use test participants for this pilot, restrict database access, and decide raw-evidence/report retention and account-deletion behavior before collecting real users' long-term workout histories. Keep a database backup and restore procedure with the chosen PostgreSQL deployment.

## Completion gates

The local software path is ready for a pilot when automated tests, migration drift check, and PWA build pass. The **live pilot** is complete only when the table above has recorded pass/fail observations from the actual phone and Nano. A **rep-count feature** is complete only after labeled held-out traces support it. These are different claims.
