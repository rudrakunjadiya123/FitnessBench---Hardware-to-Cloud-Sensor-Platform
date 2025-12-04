# FitnessBench

FitnessBench records ultrasonic sensor readings from an Arduino Nano 33 BLE, saves them in a foreground Android Chrome app, uploads them to a FastAPI/PostgreSQL server, and shows a versioned evidence report. **Push-up counting is not enabled:** no labeled sensor traces have validated a detector yet.

## Project layout

| Path | Purpose |
| --- | --- |
| [`fitness_bench/`](fitness_bench/README.md) | Active Nano firmware and serial tools |
| [`android-app/`](android-app/README.md) | Native Android locked-screen collector under development |
| [`phone-pwa/`](phone-pwa/README.md) | React phone collector and report UI |
| [`server/`](server/README.md) | FastAPI service, migrations, and tests |
| [`protocol/`](protocol/ble-v1.md) | Versioned BLE packet contract |
| [`samples/labeled_pushups/`](samples/labeled_pushups/README.md) | Ground-truth capture instructions and future traces |

The [production readiness gates](PRODUCTION_READINESS.md) record the Android, Supabase, deletion, deployment, and sensor-validation work required before release. The build order is in [BUILD_PLAN.md](BUILD_PLAN.md). [ARCHITECTURE.md](ARCHITECTURE.md) records the earlier shared-device design, [PILOT.md](PILOT.md) gives the phone and Nano test procedure, and [learnings.md](learnings.md) tracks decisions and understanding debt. [SYSTEM_ARCHITECTURE.md](SYSTEM_ARCHITECTURE.md), [PROJECT_PLAN.md](PROJECT_PLAN.md), and [schema_v1.sql](schema_v1.sql) are design references; the server's Alembic migrations are the database source of truth.

## Local checks

From `phone-pwa/`, run `npm ci`, `npm test`, and `npm run build`. From `server/`, follow its README to configure an isolated PostgreSQL test database, apply migrations, and run `pytest`. The firmware build and upload commands are in [`fitness_bench/README.md`](fitness_bench/README.md). The local `tools/` binary and generated files are ignored; install tooling separately on another machine.

## Release gates

The server and PWA have automated checks, but the native Android app, live provider pilot, and sensor validation are incomplete. The PWA must stay visible while collecting; the native app is the locked-screen release path. Before displaying a rep count, fix the sensor mount, collect labeled complete and incomplete push-up sets and non-push-up movements, and validate the detector on held-out traces. The current report correctly returns `rep_count: null` when counting is unsupported.
