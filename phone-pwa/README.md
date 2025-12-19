# Phone collector: Parts 2, 4, and 5

The collector can save Nano BLE evidence locally, upload signed-in sessions, and display server reports. It does not yet include an identity-provider login screen or a validated push-up counter. Until a provider is configured, a provider-issued bearer token can be entered for development; it stays in tab memory. The API verifies the token and returns the account UUID. Earlier local test records remain under their `local:` owner ID and are never silently attached to an account.

## Run and check locally

```powershell
cd A:\arduino\phone-pwa
npm ci
npm test
npm run build
npm run dev
```

Open the printed `localhost` URL in Chrome. Web Bluetooth requires a supported browser and a secure context. `http://localhost` is a secure context on the same machine; a phone visiting the computer's plain HTTP LAN address is not. For the actual Android phone test, serve the app over trusted HTTPS or use a phone-localhost forwarding setup. The PWA service worker is registered only in production builds. A first successful online load is needed before offline reload can work.

### Android phone over USB

With USB debugging enabled and the phone authorized for ADB, keep the Vite server running on the computer and run this in another PowerShell window:

```powershell
adb devices
adb reverse tcp:5173 tcp:5173
adb reverse tcp:8000 tcp:8000
```

Open `http://localhost:5173` in **Chrome on the phone**. The reverse mapping sends the phone's localhost traffic to Vite on the computer, which gives Web Bluetooth a trusted localhost origin. Disconnect FitnessBench in nRF Connect first so the PWA can connect. If USB/ADB is unavailable, use a trusted HTTPS deployment for the phone test instead; the computer's plain `http://<LAN IP>:5173` address will not enable Web Bluetooth.

To test server upload, run FastAPI on port 8000, configure its identity provider, provision the provider subject and the Nano's hardware ID, then enter the provider-issued token in **Server account**. Check the sensor position, measured target, and distance direction before Start. Stop writes a local stop intent and tries to upload; **Upload pending** retries after a network interruption or reload. Keep the page open during collection. A phone test is still needed to verify this path on the target Android browser.

## What is implemented

- `protocol.ts` decodes strict v1 run/sample packets and rejects unknown status, flags, lengths, and contradictory values.
- `ble.ts` requests the advertised service after a Connect tap, reads the run identity, then subscribes to samples. It reports disconnection and decoding errors.
- `localStore.ts` stores sessions, each received sample, and collector events in IndexedDB. The sample key is hardware ID + boot token + sequence; a conflicting reuse fails. The transaction commits before the UI says a sample is saved.
- `collection.ts` serializes writes, detects internal sequence gaps, tracks sample freshness, records visibility and connection events, and holds a Web Lock while collecting. A second tab cannot start collection. On startup or Start, the lock owner marks sessions left open by a crashed tab as interrupted.
- `App.tsx` shows current fresh distance, raw reading, collection controls, pending local samples, and known missing sequence numbers.
- `api.ts` calls the authenticated server routes. `sync.ts` persists each exact batch body before sending, resends saved bodies after a lost response, applies bounded backoff to transient failures, and removes queue rows only after acknowledgment. New account sessions persist a client-generated session ID before Start and a stop reason before Stop. A Web Lock prevents two tabs from draining the same account queue at once.
- `ReportPage.tsx` loads the user's sessions, uploads queued evidence before requesting finalization, shows quality reasons and input revision, and draws raw distance without connecting across missing sequences or failed pings. It warns when late evidence makes the displayed report stale. The rep count remains unavailable until sensor traces are labeled and validated.
- The phone shows the age of its oldest pending sample. **Download local evidence** saves a backup of the current owner's unacknowledged sessions, samples, events, and batch bodies without a token. The report page can download a full server trace with a manually observed count and mount notes for validation. See [PILOT.md](../PILOT.md).
- When an account is connected, the foreground page retries pending sync immediately and after the browser reports that connectivity has returned. Stop also attempts a sync. A permanent rejection leaves evidence in IndexedDB and shows an error; a service worker does not continue BLE collection or guarantee background upload.
- A small manifest and service worker cache the app shell and loaded static assets for offline reload after a successful online load.

The pending count means **saved locally and not uploaded** for the selected owner. It is not a server acknowledgment. The gap count is a live in-memory count for this collection; detailed gap events are persisted. A session after a page reload starts a new local session rather than silently resuming an interrupted one. An account session left open by a crashed tab is marked interrupted when that account reconnects; its pending Stop is then sent during sync.

## Phone verification gate

1. On a supported Android Chrome phone, connect to **FitnessBench** and compare the shown hardware ID, boot token, sequence, raw distance, and status with simultaneous serial output.
2. Collect a short set, stop, reload, and check that the pending count survives. The old collection should be marked interrupted if the page was reloaded before Stop.
3. Disconnect and reconnect during one collection. Confirm the display becomes stale immediately, a disconnect event is saved, and the next sequence gap is recorded when the same run resumes.
4. Hide the page and lock the phone for a measured interval. Record whether notifications continue or pause. If foreground-only collection is not acceptable, move collection to a native app before building upload/reporting around this PWA.
5. After a successful production load, disconnect the internet and reload. Check that the shell opens and saved records remain accessible.

Do not infer BLE reliability or background behavior from a desktop build. The exact wire contract is in [../protocol/ble-v1.md](../protocol/ble-v1.md).
