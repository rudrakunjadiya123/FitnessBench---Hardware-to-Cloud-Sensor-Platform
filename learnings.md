# FitnessBench engineering learnings

This is the running learning log for the project. Each phase records the concrete problem, the approaches considered, the decision, and the evidence behind it. An approach listed here was considered during the project; it is not necessarily something the user personally proposed.

Update this file when a phase changes a design decision or reaches a verification gate. Keep **observed**, **inferred**, and **open** claims separate. The implementation plan is in [BUILD_PLAN.md](BUILD_PLAN.md); the exact BLE packet contract is in [protocol/ble-v1.md](protocol/ble-v1.md).

## Phase 1 — Turning a live distance into usable evidence (7 November 2026)

### Problem and naive approach

The Nano can show a distance over BLE. The tempting next step is to save each text message, such as `distance 456 mm`, and count push-ups from those saved numbers.

That text is a display value produced by a median filter. After one missed ultrasonic echo, the firmware can briefly hold the previous value. The phone could therefore save an old distance as though it were a new measurement. If the phone misses a BLE notification, adjacent received text messages do not reveal the missing ping. After a reboot, a counter that starts at zero again would also be ambiguous without a run identity. A report built from these records would have no way to explain the missing evidence or reproduce an analysis with a different filter.

### Hidden engineering problems

- **State and freshness:** A last known distance is not automatically a current distance. The measurement status and whether the filtered value was held must travel with it. Later, the phone must age the displayed value and show disconnection explicitly.
- **Network loss:** BLE notifications are not a durable queue. A gap in sequence numbers proves that at least one numbered ping outcome was not received; it does not prove whether BLE, the phone, or another step lost it. A gap at the beginning or end of a run may be invisible.
- **Identity and retries:** A sample needs an identity that survives phone upload retries. The device sequence restarts on reboot, so sequence alone is insufficient. The chosen logical key is hardware ID, boot token, and sequence. The hardware ID is an identifier, not a security credential.
- **Measurement versus presentation:** Raw distance, filtered distance, and ping status answer different questions. A `no_echo` outcome is neither a zero distance nor a missing BLE packet.
- **Time:** The device records when it started the ping. The phone and server will later record receipt and commit times; those clocks answer different questions and cannot simply be treated as one clock.
- **Analysis validity:** Two samples per second and a working range display do not yet establish that push-up position changes are observable or that a rep count is accurate.

### Approaches considered

| Approach | Benefit | Cost or failure | Decision |
| --- | --- | --- | --- |
| Save the existing text notification | Smallest change; easy to inspect | Cannot reliably identify pings, gaps, raw values, or held values | Insufficient for analysis |
| Replace the text characteristic with binary packets | One stream and less duplicate output | Breaks the existing radar and manual text display | Deferred |
| Keep text and add a fixed binary sample characteristic | Preserves the working display and gives the phone a structured record for every ping | Extra GATT characteristic and two representations to maintain | Chosen for v1 |
| Use only sequence as sample identity | Simple | Reboot restarts sequence at zero | Rejected |
| Add a random boot token to a stable hardware ID | Distinguishes successive boots with very high probability without flash writes | Small collision probability; hardware-specific RNG code | Chosen for v1 |
| Persist a boot counter in flash | Deterministic ordering across boots | Flash wear, power-loss handling, and storage logic | Unnecessary now |
| Buffer and replay every missed notification on the Nano | Could recover some BLE losses | More firmware state, memory limits, and an acknowledgment/replay protocol | Defer until observed loss justifies it |

### Invariants and decision

1. Every completed ping attempt advances the sequence and produces one binary outcome, including `no_echo` and `invalid_echo`.
2. An absent raw distance is distinct from `0 mm`. The wire format uses `0xffff` only as an absence marker.
3. A held filtered value is labeled as held and is never counted as a fresh raw measurement.
4. A sample's logical identity is `(hardware_id, boot_token, sequence)`. Reusing that identity with different content must be treated as a conflict when server ingestion exists.
5. The phone will associate samples with the authenticated person's active session. The Nano's hardware ID does not prove who collected or uploaded them.
6. Missing samples stay missing. The report must not fill a BLE gap with the previous distance.

The Nano now exposes a 20-byte run-information characteristic and a 16-byte sample characteristic alongside the existing text characteristic. The sample carries status, sequence, ping-start uptime, raw and filtered millimetres, and a held-value flag. The firmware keeps push-up analysis out of the board so future algorithms can use the saved measurements. See [protocol/ble-v1.md](protocol/ble-v1.md) for exact byte offsets and examples.

### What we verified

**Observed on the actual board:** The revised sketch compiled and uploaded. Serial output showed ordered `sample,...` records at roughly 500 ms intervals, including valid and no-echo outcomes. A first missed echo showed the old filtered value with `held=1`. The boot token changed across uploads. A short serial transcript captured sample records. Example binary packets were checked with a decoder.

**Observed later on a phone:** nRF Connect read a stable 20-byte run value and showed changing 16-byte sample notifications. One captured sample decoded to sequence 4150, raw 459 mm, filtered 460 mm, valid and not held. The hardware ID and boot token matched the serial run identity. This verifies the phone can access the binary characteristics; see [protocol/ble-v1.md](protocol/ble-v1.md#phone-observation-7-november-2026).

**Still open:** The PWA has not yet received and persisted live notifications, and the phone capture has not been compared with simultaneous serial output. We have not captured labeled slow and fast push-up sets at the intended sensor position. We therefore cannot claim a validated rep counter or a complete Part 1 gate.

### Priority of remaining concerns

- **Must solve now:** Verify the PWA's own BLE and storage path on the actual phone; collect labeled traces; decide whether the current sampling rate and mount capture both ends of a push-up.
- **Should solve soon:** Define phone display staleness and persist receive times, connection events, and the complete packet before upload; test a disconnect and a page reload.
- **Scale concern:** Add device-side replay only if measured BLE loss materially harms reports; add more storage or retention controls when offline queues show actual pressure.
- **Unnecessary here:** A message broker, a cloud stream processor, and a complex firmware filter pipeline before we have representative push-up data.

### UNDERSTANDING DEBT

- Determine a useful freshness threshold from actual ping and BLE timing rather than assuming every 500 ms packet arrives on time.
- Measure how often no-echo outcomes occur with the final mount and whether they cluster during movement.
- Establish whether the ultrasonic distance trajectory is sufficient to identify push-up top/bottom positions at different speeds and body types.
- Check the phone's foreground, background, and lock-screen BLE behavior before committing to a PWA collector.

### Interview questions this phase should prepare us to answer

1. Why does a held filtered value need a flag even when the packet has a distance?
2. What exactly does a sequence gap prove, and which missing intervals can it fail to reveal?
3. Why is a boot token needed if a hardware ID and sequence are already present?
4. Why store raw and filtered values together, and why is `no_echo` different from `0 mm`?
5. What evidence would justify a replay buffer on the Nano?
6. Why is a successful serial capture weaker evidence than an actual phone BLE capture?

## Phase 2 — Saving BLE evidence on a phone (7 November 2026)

### Problem and simple approach

The phone must receive Nano notifications and keep them until a future server can accept uploads. A simple screen could connect, display the latest number, and hold readings in React state. That loses everything on reload, cannot reveal a missed notification, and may show the last distance after BLE disconnects.

### What breaks and the relevant hidden problems

- A received notification can be followed by a page crash before storage completes. The UI should say **saved** only after IndexedDB commits it.
- Two open tabs could both collect from the same Nano, create duplicate or split sessions, and disagree about which tab owns the run. A Web Lock gives one tab the right to collect.
- A second tab must not mark the first tab's live session interrupted. Recovery of open sessions therefore also runs only while holding that lock.
- The page can be hidden or suspended. A service worker can help reload the app offline, but it cannot keep Web Bluetooth collection running in the background.
- A BLE callback can arrive while an earlier IndexedDB write is unfinished. The collector serializes writes so the stored order and gap calculation follow notification order.
- A locally generated owner ID is useful for isolating this prototype's records, but it is not authentication. Shared-phone account separation waits for server-backed sign-in.

### Options and decision

| Choice | Benefit | Trade-off | Decision |
| --- | --- | --- | --- |
| Keep samples only in component state | Minimal code | Reload or crash loses the stream | Rejected |
| Save each packet to IndexedDB before showing it as recorded | Survives reload and offline periods | Async transactions can fail; storage quota still matters | Chosen |
| Allow multiple collector tabs | No coordination code | Sessions race and split evidence | Rejected; use Web Lock |
| Make the PWA collect while locked | Better user experience if supported | Browser suspension is outside our control; cannot be promised | Test on phone, then decide |
| Build a native collector immediately | Better control over background BLE | More platform code before testing PWA feasibility | Defer until phone evidence |

The local PWA now has a strict v1 packet decoder, BLE connection adapter, IndexedDB storage, one collection controller, and a small UI. A sample's record includes its device run identity, sequence, device uptime, phone receive time, status, raw and filtered values, and filter version. Connection and visibility events are stored separately. The UI only calls a valid received reading **fresh** for 1.5 seconds while connected; that threshold is a provisional display rule, not a measured guarantee. See [phone-pwa/README.md](phone-pwa/README.md).

### Verification and priorities

**Observed:** The pinned dependencies installed; the TypeScript production build passed; packet tests decoded the documented valid, held, and absent examples and rejected contradictory packets. During review, the cross-tab recovery race was found and corrected. The phone opened the PWA through USB port forwarding and reported 153 pending samples. Because the count includes earlier locally saved samples, it does not by itself establish the current session's effective sampling rate; reload persistence remains to be checked.

**Must solve now:** Test actual phone notifications, IndexedDB survival after reload, disconnect/reconnect, and locked-screen behavior. Capture real labeled push-up data before claiming useful analytics.

**Should solve soon:** Replace the provisional freshness threshold with one informed by observed timing. Connect local records to authenticated user identity only when the server upload flow exists. Decide how storage-full errors are shown and recovered on the actual phone.

**Scale concern:** Queue limits, retention, and upload backoff matter when offline sessions and data volumes are measured. Device-side replay needs evidence that BLE loss materially harms a report.

**Unnecessary here:** A background job framework or message broker for a two-sample-per-second local prototype.

### UNDERSTANDING DEBT and interview questions

- How often does the target Android browser pause BLE notifications when hidden or locked? Build success cannot answer this.
- Does the selected sensor mount produce dense enough movement evidence for slow and fast push-ups?
- Why must a sample be persisted before the UI says it was recorded?
- How could two tabs corrupt the meaning of a session, and why must recovery hold the same lock?
- Why does a service worker help offline reload but not continuous BLE collection?
- Which phone storage or security behavior would trigger a native app decision?

### Sampling rate decision pending

The firmware currently starts a ping about every 500 ms (nominally 2 Hz). The user asked about changing that rate after seeing 153 pending samples. A higher rate could give more observations near the top and bottom of a push-up, but it also increases BLE notifications and storage writes and can expose sensor noise or echo interference. The PWA does not set the rate; the Nano firmware does. A first controlled comparison at 200 ms (nominally 5 Hz) is reasonable after saving the current 2 Hz baseline. Compare actual device uptime differences, valid/no-echo rates, sequence gaps, and labeled slow/fast push-up traces. Do not select a final rate from the pending count alone.

## Phase 3 — Reserving a shared device and keeping reports private (7 November 2026)

### Problem and simple approach

Two registered people may use the same Nano. A simple server could check whether it looks free, then insert a session, and use device membership to decide who may read reports. Both ideas break: simultaneous requests can both see "free," and membership would expose one person's workout to another member.

### Hidden problems, invariants, and architecture

- **Concurrency:** Start requests for one device must serialize. The server transaction locks the device row, checks active membership and current reservation, then inserts. PostgreSQL also has a partial unique index allowing only one `collecting` session per device. The index protects the invariant if application code races or regresses.
- **Recovery:** A phone may disappear without Stop reaching the server. The reservation has a deadline. A later Start marks an overdue session interrupted before reserving the device for someone else. Upload/report work will not keep the device busy after collection stops.
- **Privacy:** Device membership grants permission to start; only `participant_user_id` grants access to that session and its reports. The authorization query filters by participant in SQL rather than fetching a report and hoping the caller checks ownership afterward.
- **Evidence identity:** A device reboot restarts sequence. `device_runs` names the boot, and `measurements` uses `(device_run_id, sequence)` as its primary key. Composite foreign keys ensure a measurement's session and run belong to the same device.
- **Partial failure and retries:** The phone's client-generated session UUID allows an exact Start retry to return the existing session. A changed request under the same UUID is a conflict. Later batch ingestion must make per-sample retries equally safe.
- **Authentication:** A caller-supplied user UUID would let a person impersonate another participant. The foundation verifies an RS256 bearer signature and required issuer, audience, time, and subject claims, then resolves a registered user. Protected HTTP routes are not exposed yet; Part 4 must wire this verifier in and configure a real provider.
- **Provider outage:** If fetching signing keys fails, the token has not been proven invalid. The verifier returns `503` for that transient server dependency, while bad signatures or claims return `401`.

### Approaches considered

| Approach | Benefit | Failure or cost | Decision |
| --- | --- | --- | --- |
| Check device availability only in Python | Easy to write | Two requests can both read "free" before either inserts | Rejected |
| Lock the device row in a transaction | Serializes Starts for that device | Requires a real database transaction and short lock duration | Chosen |
| Add a partial unique PostgreSQL index | Enforces one collecting row even if application code fails | PostgreSQL-specific schema rule | Chosen as final guard |
| Let every device member read reports | Simple authorization query | Leaks another member's personal workout | Rejected |
| Add every table from the expanded schema draft | Fewer migrations later | Claim codes, batch receipts, and analysis tables have no current endpoint | Rejected; eight tables now |
| Store the only truth in a process variable | Easy local prototype | Restart loses reservation and multiple workers disagree | Rejected; PostgreSQL owns state |
| Use a development user header for protected routes | Fast manual testing | Easy to expose accidentally and bypass authentication | Rejected; signed tokens only |

The implementation is in [server/](server/README.md). Alembic owns the first PostgreSQL migration; SQLAlchemy models match it. `GET /v1/health` is the only HTTP route. Reservation and participant checks are callable server functions until Part 4 adds session endpoints. The expanded [schema_v1.sql](schema_v1.sql) remains a design artifact, not a migration.

### What was verified

**Observed:** The migration applied to an isolated local PostgreSQL 18 test cluster, and `alembic check` found no model drift. Integration tests showed that two users can belong to one device, only the participant can read a session/report, two concurrent Starts choose one winner, an overdue reservation is released, and PostgreSQL rejects a second collecting row, contradictory measurement status, and a cross-device measurement. Locally signed test tokens checked valid and invalid signature, issuer, audience, expiry, and registered subject. Health and OpenAPI responded through FastAPI's test client.

**Open:** No real identity provider, production database, user/device provisioner, HTTP session route, upload route, or report generator has been connected. A local JWT test proves verifier logic with a test key; it does not prove provider setup or network key refresh. Real phone-to-server synchronization is Part 4.

### Priority and UNDERSTANDING DEBT

- **Must solve next:** Configure a real identity provider, attach verified users to protected routes, provision users/devices/memberships without a public claim flow, and implement Start/Stop plus duplicate-safe batch ingestion.
- **Should solve soon:** Test authorization while a membership is revoked concurrently with Start; decide exact upload grace period and how an expired collector is told it lost the reservation.
- **Scale concern:** Watch lock wait time and reservation timeouts before changing the one-device-row-lock approach. A broker or separate reservation service has no current evidence behind it.
- **Unnecessary here:** Partitioning the measurements table or adding an event bus for a single Nano and an unmeasured number of sessions.

Interview questions: Why do we need both a row lock and a unique index? Why can a device member start a session but not read another member's report? What happens if the server dies between inserting a session and sending its response? How does an expired reservation release the device? Why is `(device_run_id, sequence)` stronger than `(session_id, sequence)`? Which token claims and signature checks prevent a caller from choosing another `participant_user_id`? Why should a signing-key outage return `503` instead of `401`?

## Phase 4 — Moving phone evidence to the server (7 November 2026)

### Problem → naive approach → what breaks

The phone can save sensor packets, but an upload may be repeated after a timeout. Simply posting arrays of readings and deleting them when the request finishes can lose data: the server may have committed while its response was lost, or the browser may crash after the HTTP response but before deleting its local queue. Reposting can insert the same ping twice or change which participant owns it. A shared Nano adds a second failure: one person's stopped session must release the device while their phone still has samples to upload.

### Hidden engineering problems and invariants

- **Identity and privacy:** The browser cannot assert a user UUID. The API verifies a signed token, maps its subject to a registered user, and scopes every session read/write to that participant. A device membership permits use, not another member's data.
- **Two layers of retries:** A stable batch UUID preserves a receipt for the exact request. A stable `(device run, sequence)` sample key and event UUID protect against a new batch ID resending the same evidence. An equal key with different content is a conflict, never a silent overwrite.
- **Atomicity:** Samples, events, a session revision, and the batch receipt commit together. The phone deletes its queued rows only after the response confirms the commit. A failed phone deletion leaves a safe retry.
- **Partial failure at Start and Stop:** The phone writes a client session UUID before POST Start. It writes a stop time and reason before POST Stop. Repeating either call uses the same request content. Stop releases the device even when upload is pending.
- **Ordering and clocks:** The Nano sequence detects missing notifications within one boot run; it does not prove when a missing ping occurred or that the sensor measured the intended body part. Device uptime, phone receive time, and phone elapsed time are kept separately. Server ingestion time remains a database field.
- **Concurrency:** Start, Stop, and ingest lock the same device row before session decisions. PostgreSQL's unique index is a final guard against two collecting sessions. The phone uses a Web Lock so two tabs cannot drain one account queue at once.
- **Account switches:** The old `local:` queue remains local. Signed-in queues are keyed by the verified server user UUID; changing accounts cannot upload the previous owner's samples.

### Options, trade-offs, and decision

| Choice | What it solves | Cost or failure | Decision |
| --- | --- | --- | --- |
| One POST per ping | Simple retry unit | Excess HTTP requests and no useful batch efficiency | Use batches of at most 100 samples and 100 events |
| Only a batch ID | Recognizes exact request retry | A rebuilt batch with a new ID can duplicate a ping | Also use stable sample/event keys |
| Only sample keys | Prevents duplicate data | Cannot return the original batch receipt after a lost response | Add `ingest_batches` in migration 0002 |
| Delete queue after sending | Easy UI state | Loses data when HTTP fails or server rejects it | Delete only after an acknowledged commit |
| Hold device until all uploads finish | Makes session state seem simple | Offline phone blocks the next participant | Stop releases collection reservation; upload has a separate grace period |
| Accept any member's session ID | Less authorization code | Exposes another person's workout | Filter by participant for every session path |
| Persist bearer token in IndexedDB | Survives reload | Shared-phone credential exposure | Token stays in tab memory until a provider SDK supplies session handling |

The current server is one FastAPI app with PostgreSQL transactions, no broker. The phone saves exact batch bodies in IndexedDB before sending. It retries 429/network/5xx errors with bounded exponential delay and leaves 4xx rejections in the queue for investigation. The initial reservation lasts 30 minutes, and stopped/interrupted sessions have 24 hours to finish uploads. These are policy starting values, not validated user requirements. A server metrics route exposes status counts, structured sequence-gap sizes, and committed/deduplicated batch counts for a participant's session. Logs mark batch commits, exact retries, and state/content rejections.

### Verification and adversarial review

**Observed:** Migration 0002 applied to an isolated PostgreSQL test database; Alembic found no model drift. The FastAPI integration test resent a committed batch, changed content under the same and a new batch ID, checked participant isolation, stopped twice, released the device for a second member, and accepted a late batch. The admin provisioner returned stable user/device/membership identities on repeated input. The phone TypeScript build and packet tests passed.

**Still unverified on the real phone:** identity-provider login, first signed-in collection, offline Stop and retry after reload, lost HTTP response at the phone boundary, BLE reconnect, and storage quota behavior. Server-side retry tests establish the database rule but do not prove browser lifecycle behavior. No report or rep count exists yet.

### Priority and UNDERSTANDING DEBT

- **Must solve now for a live account pilot:** Choose/configure an actual OIDC provider with RS256 JWKS, provision its subject and the Nano hardware ID, then run a complete phone-to-server session. The manual token field is a development bridge, not a finished login flow. Verify that the phone's measured mount and sampling rate support push-up analysis.
- **Should solve soon:** Add a phone lifecycle test for offline Stop/reload; measure actual upload retries and permanent rejections over pilot sessions; define a cleanup/export policy for old local evidence and an explicit procedure for a wrong-account upload. Confirm whether a 24-hour upload window is long enough.
- **Scale concern:** An independent upload worker, broker, table partitioning, or device-side replay should follow measured volume, lock waits, or evidence loss. Per-session metric queries are bounded by the 30-minute collection policy today.
- **Unnecessary here:** Claim-code self-service, a second Node API, live WebSocket analysis, and a general analytics pipeline before push-up traces exist.

**Interview questions:** Why does a batch ID alone not protect a sample if the phone rebuilds a batch? Why can a successful HTTP request still leave the queue item? Why must Stop be durable before network delivery? How does the device-row lock interact with the collecting-session unique index? Why is a status of `no_echo` different from a sequence gap? What can the metrics endpoint prove, and what still needs labeled exercise data? What changes if a late sample arrives after a Part 5 report? Why does a manual bearer-token field need replacement before real users share a phone?

## Phase 5 — Reports without an unsupported rep count (7 November 2026)

### Problem → naive approach → what breaks

Once samples reach PostgreSQL, a tempting next step is to count every down/up distance swing as a push-up and show a single number. The user confirmed there are no manually labeled push-up sessions yet. The ultrasonic sensor may reflect from another surface, the mount direction may differ, and 2 Hz may miss fast transitions. A plausible-looking curve cannot establish a completed repetition. Showing zero when no reliable decision is possible would be especially misleading.

### Hidden problems and invariants

- A report must name the exact input it analyzed. `sessions.data_revision` is locked during finalization, and the report stores that revision plus the algorithm version. Identical retries return the same immutable row.
- A late accepted upload can advance `data_revision` after a report. The previous report stays unchanged; the latest-report route marks it stale until the participant finalizes a new revision. The timeline can be read through the report's revision, so the chart and conclusion use the same evidence.
- Membership on a shared device does not grant another member's report or raw measurement history. Every report and measurement route checks the session participant.
- A phone's `client_queue_drained` claim cannot prove there are no missing BLE notifications or that the sensor observed the intended movement. The server checks the evidence it has and records quality reasons. The current count stays `null`.
- A failed ping (`no_echo` or `invalid_echo`) is an observed outcome. A jump in device sequence means an outcome is absent from the stored stream. The analyzer tracks them separately and breaks continuous-valid segments at both.

### Options and trade-offs

| Option | Benefit | Cost or risk | Decision |
| --- | --- | --- | --- |
| Hard-code top/bottom thresholds now | Produces a visible count quickly | No evidence the count corresponds to real reps across people or mounts | Rejected until labeled captures exist |
| Show no report until counting works | Avoids false count | Hides useful transport and measurement quality information | Rejected |
| Version an evidence-quality report with nullable count | Users can inspect what was captured; future detector has a stable input contract | The report cannot yet answer “how many push-ups?” | Chosen |
| Overwrite the prior report after late data | Simple latest-row model | Makes past results impossible to reproduce or explain | Rejected; keep immutable revisions |
| Add an analysis worker now | Keeps HTTP requests short later | Extra process and failure path for a bounded 30-minute session | Defer until measured latency requires it |

### Architecture and verification

`server/app/pushups.py` is a pure function over raw outcomes and event types. It returns valid/failed counts, continuous valid segment lengths, missing sequence sizes, raw-versus-filtered divergence, interruption reasons, `status=insufficient_data`, and `rep_count=null`. `server/app/routes/reports.py` locks the session for finalization, stores one report per revision/version, and exposes latest, history, and paged measurement reads. The phone report page shows the revision, reasons, and raw-distance timeline with breaks at failed or missing samples.

**Observed:** The isolated PostgreSQL suite passed report retry, participant privacy, late-data revision, stale-report indication, stop-before-finalize, and empty-evidence cases. Pure analysis tests showed that a movement-shaped synthetic trace still does not become a claimed count. TypeScript built successfully. No real phone report or push-up ground truth has been verified.

### Priorities and UNDERSTANDING DEBT

- **Must solve before displaying a count:** Fix a mounting protocol, capture human-observed slow/normal/fast push-ups and movements that should not count, then choose thresholds and an acceptable false-positive/false-negative policy. Test whether the nominal 2 Hz samples resolve turning points.
- **Should solve soon:** Test the report screen on the Android phone with real server authentication, offline upload recovery, and late data. Decide whether old report revisions need a visible history selector in the PWA.
- **Scale concern:** Move analysis to a durable worker only if session size or measured finalization time approaches HTTP limits. Consider aggregate tables only if paged reads and per-session calculations become slow.
- **Unnecessary here:** Form-quality scoring, velocity/acceleration claims, a composite “usability score,” or rep-candidate metrics before a validated detector exists.

**Interview questions:** Why can a fully delivered stream still be unfit for a push-up count? Why is `null` different from zero? What does locking `data_revision` prevent during finalization? Why keep old reports when late samples arrive? Why does the timeline accept `through_revision`? How can an observed failed ping and a missing sequence lead to different quality explanations? Which measured evidence would justify a background analysis worker?

## Phase 6 — Preparing the real-phone pilot (8 November 2026)

### Problem → naive approach → what breaks

The server and PWA compile, but a compiled collector is not proof that Android Chrome saves every BLE notification or keeps working after a lock screen. A test that overrides authentication also cannot prove that a real bearer token reaches the correct participant. A successful distance display cannot prove the sensor sees completed push-ups. Calling the system finished from those signals would confuse software readiness with product evidence.

### Hidden engineering problems and invariants

- **Auth wiring:** The new HTTP journey test signs an RS256 token and exercises the actual FastAPI authentication dependency, then checks device reservation, upload retry, Stop, report generation, and cross-user privacy against PostgreSQL. It still uses a local test signing key, not a configured provider.
- **Observability disagreement:** The server's first session metrics implementation relied on phone-generated gap events. The pipeline test exposed a case where stored sequence numbers proved a gap but the event was absent. Metrics now derive gaps from measurement keys, matching report analysis.
- **Recovery after upload failure:** The phone must keep unacknowledged records when the server rejects them. It now shows oldest pending age and can export the current owner's local evidence and saved batch bodies before browser storage is cleared. Export does not contain the bearer token.
- **Provenance for counting:** A labeled download joins a server measurement trace and report revision with a human-observed count, pace, and mount notes. It does not change the report or imply the server counted correctly.
- **Operational logs:** Start, Stop, batch result/retry, disconnect events, and report version/revision are logged with session/device IDs, without raw samples or bearer tokens.

### Options and trade-offs

| Option | Benefit | Cost or failure | Decision |
| --- | --- | --- | --- |
| Treat test-client overrides as an end-to-end check | Fast tests | Skips actual JWT dependency wiring | Add a signed-token HTTP journey test |
| Count gaps only from client events | Simple query | A lost or malformed event can hide a gap the server can derive | Derive from stored run/sequence keys |
| Clear rejected phone data to unblock UI | Queue looks clean | Erases recoverable evidence | Keep queue; offer an owner-scoped export |
| Ship a rep threshold without labeled data | Visible number | Unknown false counts across people/mounts | Keep count unavailable and capture labels |
| Add a broker/worker now | Potential future scale | More failure modes at the present small workload | Defer |

### Verification, priorities, and UNDERSTANDING DEBT

**Observed:** The signed-token PostgreSQL pipeline test passes. The full server suite passed 17 tests, and the phone build and three protocol tests passed after the queue-age/export changes. ADB, when run with the needed host access, listed no connected Android devices. No real provider configuration was available. The browser, BLE, internet-loss, server-restart, and two-person pilot checks in [PILOT.md](PILOT.md) therefore remain unobserved.

- **Must solve for a completed live pilot:** Connect the Android phone and Nano, configure a real issuer/audience/JWKS and provision two subjects, run the failure drills, and record pass/fail evidence. Capture labeled push-up and non-push-up sets before implementing a count.
- **Should solve soon:** Replace manual bearer-token entry with the selected provider's proper PWA login flow; determine whether the foreground-only PWA survives the actual usage pattern; confirm the 30-minute reservation and 24-hour upload policies from observed sessions.
- **Scale concern:** Long offline sessions may need retention quotas, export automation, or native background BLE. Add a worker only if measured synchronous report latency becomes a problem.
- **Unnecessary here:** A message broker, second API service, generalized exercise ontology, or invented quality score.

**Interview questions:** Why is a signed local JWT test stronger than a dependency override but weaker than a real provider pilot? How can server-derived sequence gaps disagree with phone events? What happens to evidence when a 24-hour upload window closes? Why does a labeled export include the report revision? Which observation would make a native collector necessary? Why must “software tests pass” and “rep counting is accurate” remain separate claims?

## How to maintain this log

For each later phase, add a dated section in this order: problem → tempting/simple approach → what breaks → relevant hidden problems → invariants → options and trade-offs → decision and architecture → observed verification → open work. Revisit earlier decisions when new measurements contradict them. Keep pending work visible instead of turning a design intention into a claim that the system already works.
