# FitnessBench BLE protocol v1

Status: implemented in `fitness_bench/fitness_bench.ino` on 7 November 2026. The binary characteristics are new; the previous text characteristic remains for the existing radar and nRF Connect display. Firmware compilation and a phone read/notification check in nRF Connect have been verified. The PWA's own BLE and IndexedDB path still needs a phone test.

## Why the text reading is insufficient

The existing message `distance 456 mm` is a filtered display value. It does not identify the ping, show whether an earlier ping was missed, or distinguish a fresh reading from the value retained after one failed ping. The v1 sample characteristic emits one fixed-length record for **every completed ping attempt**. The phone stores that record before interpreting movement.

## Service and characteristics

| Purpose | UUID | Properties | Format |
| --- | --- | --- | --- |
| FitnessBench service | `fe630001-e986-4236-90dd-c1bc6a87c810` | — | Existing service |
| Legacy display | `fe630002-e986-4236-90dd-c1bc6a87c810` | Read, notify | Existing UTF-8 text, e.g. `distance 456 mm` or `no echo` |
| Samples | `fe630004-e986-4236-90dd-c1bc6a87c810` | Read, notify | 16-byte binary record below |
| Run information | `fe630005-e986-4236-90dd-c1bc6a87c810` | Read | 20-byte binary record below |

The phone first connects, reads run information, then subscribes to samples. It should reject unknown protocol versions and unexpected lengths. The sample characteristic's Read value is only the latest record; notifications are the stream. BLE notifications are not a durable queue. A sequence gap shows that at least one outcome was not received.

All multibyte integers are **unsigned little-endian**. Distances are integer millimetres. `0xffff` means a distance is absent; it must never be displayed or stored as a physical distance.

## Run information: 20 bytes

| Offset | Size | Field | Meaning |
| --- | ---: | --- | --- |
| 0 | 1 | `protocol_version` | `1` |
| 1 | 1 | `firmware_major` | `1` |
| 2 | 1 | `firmware_minor` | `1` |
| 3 | 1 | `filter_version` | `1`: median of the most recent three valid distances, with current hold/reset behavior |
| 4 | 8 | `hardware_id` | nRF52840 factory device ID; stable across reboot, useful for registration, **not** an authentication secret |
| 12 | 8 | `boot_token` | 64 random bits generated from the board's hardware RNG before BLE starts; changes with high probability on reboot |

Example for hardware ID `0x1122334455667788` and boot token `0x0123456789abcdef`:

```text
01 01 01 01 88 77 66 55 44 33 22 11 ef cd ab 89 67 45 23 01
```

The server's device-run key is `(hardware_id, boot_token)`. A random token is not a mathematical uniqueness guarantee; a repeated token or conflicting sample identity is a data-integrity error to investigate. Run information does not identify the person using the device. The phone associates received samples with its authenticated session.

## Sample: 16 bytes

| Offset | Size | Field | Meaning |
| --- | ---: | --- | --- |
| 0 | 1 | `protocol_version` | `1` |
| 1 | 1 | `status` | `0` valid, `1` no complete echo pulse within the 12 ms timeout, `2` invalid short echo |
| 2 | 4 | `sequence` | Starts at 0 after boot; increments once for every ping outcome, including failures |
| 6 | 4 | `device_uptime_ms` | `millis()` when this ping started, relative to board boot |
| 10 | 2 | `raw_distance_mm` | Unfiltered distance for status 0; otherwise `0xffff` |
| 12 | 2 | `filtered_distance_mm` | Display value when available; otherwise `0xffff` |
| 14 | 1 | `flags` | Bit 0 = 1 when filtered value is held from an earlier valid ping; other bits must be 0 in v1 |
| 15 | 1 | `reserved` | 0 in v1; reject a nonzero value until its meaning is defined |

Valid example: sequence 42, ping start 1500 ms, raw 456 mm, filtered 454 mm:

```text
01 00 2a 00 00 00 dc 05 00 00 c8 01 c6 01 00 00
```

First missed ping after valid history: sequence 43, ping start 2000 ms, no raw distance, prior 454 mm display value held:

```text
01 01 2b 00 00 00 d0 07 00 00 ff ff c6 01 01 00
```

Second consecutive missed ping: sequence 44, ping start 2500 ms, history cleared and no display value:

```text
01 01 2c 00 00 00 c4 09 00 00 ff ff ff ff 00 00
```

For `status = 0`, the raw distance must be present and the held flag must be clear. For `status = 1` or `2`, the raw distance must be absent. A held filtered value is a UI convenience, not evidence of a new measurement. A phone app should display missing/invalid status even if it chooses to show the last distance faintly.

## Sequence, timing, and failure behavior

- The firmware schedules one ping about every 500 ms. The exact interval can vary because sensing and BLE are cooperative; use the packet's time field rather than assuming exactly 2 Hz.
- `sequence` and `device_uptime_ms` are 32-bit and eventually wrap. The first release limits sessions to much less than one uptime wrap; a future long-running collector must compare them modulo 2^32 within one boot.
- The phone uses `(hardware_id, boot_token, sequence)` as the logical identity of a sample. It can detect missing sequence numbers between two received samples from the same boot. It cannot know the size of a gap before the first or after the last received sample.
- The firmware does not buffer missed BLE notifications. Reconnection does not replay them. Mark those intervals missing rather than filling them with the last distance.
- The phone adds its receive timestamp and connection ID. The server adds ingestion time. None of those timestamps is a substitute for the device's ping time.
- BLE connection or a readable hardware ID is not proof of device authenticity. Treat client-submitted measurements as untrusted data at the API boundary.

## Serial diagnosis

The sketch retains the original `raw distance ...`, `distance ...`, `raw no echo`, and ADC diagnostic lines. It also prints one CSV line for every ping:

```text
sample,sequence,uptime_ms,status,raw_mm,filtered_mm,held
sample,42,1500,0,456,454,0
sample,43,2000,1,,454,1
sample,44,2500,1,,,0
```

The `?` serial command prints the BLE address, connection counters, factory hardware ID, current boot token, and CSV header. Empty CSV distance fields mean absent values. The serial format is for bench capture; the binary BLE format is the phone contract. The legacy radar ignores `sample,...` lines and keeps using the existing text messages.

## Phone observation (7 November 2026)

In nRF Connect, the user read run information and enabled sample notifications. The screenshot shows the 20-byte run value below, a 16-byte sample value, and “Notifications enabled” for the sample characteristic. The user observed the run value staying the same while sample values changed. That is expected within one boot: run identity is stable and each ping publishes a new sample.

```text
Run:    01 01 01 01 2c 25 5a e0 4b 1d 83 58 ff 71 d0 c6 90 7e 28 2e
Sample: 01 00 36 10 00 00 67 b3 1f 00 cb 01 cc 01 00 00
```

The run decodes to protocol 1, firmware 1.1, filter 1, hardware ID `58831d4be05a252c`, and boot token `2e287e90c6d071ff`. The shown sample is valid, sequence 4150, ping-start uptime 2,077,543 ms, raw 459 mm, filtered 460 mm, and not held. One screenshot plus the report of changing values confirms the characteristic is usable from that phone; it does not measure notification loss or verify PWA storage.

## Verification still required

1. Run the PWA on the phone and confirm it decodes and persists notifications; compare sequence, status, and distance against simultaneous serial output.
2. Reboot the Nano and confirm a different boot token with sequence restarting at 0 in a phone capture.
3. Capture known fixed distances and labeled push-up sets at the intended mount. A working distance display does not prove a reliable rep count.

## Adversarial review and interview prompts

The new packet does not make BLE reliable delivery. A phone can miss notifications while the Nano continues incrementing sequence, so the backend must mark the gap rather than invent values. A 64-bit random boot token has a very low but nonzero collision risk; a repeated `(hardware_id, boot_token, sequence)` with different content must fail as an identity conflict. The legacy text value can remain stale for one failed ping, while the binary status exposes that failure and marks the filtered value held. The hardware ID identifies a board but does not prove that an API upload came from it.

Be able to explain why the sequence advances on failed pings, why a boot token is needed when the sequence restarts, why `0xffff` is a missing-value marker rather than zero millimetres, why the raw and filtered values travel together, and what evidence would prove that the binary notification actually reaches the phone. Also explain why complete transport data alone cannot prove a push-up count without validating sensor placement and sampling rate.
