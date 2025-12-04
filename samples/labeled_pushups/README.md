# Labeled push-up captures

No push-up trace has been recorded or validated yet. A working distance display alone does not prove a rep counter.

The PWA report page can export a `fitnessbench-labeled-trace-v1` JSON file after you enter a manually observed count. Keep the original export unchanged. From `server/`, inspect one or more exports with:

```powershell
.\.venv\Scripts\python.exe -m app.labeled_traces A:\arduino\samples\labeled_pushups\set-001.json
```

The tool rejects duplicate sample identities, mismatched report revisions, and device time that moves backward within a run. It prints ping failures, missed notification counts, and observed sampling intervals. These checks assess the capture; they do not validate a rep count. Use separate sessions for tuning and held-out validation, and record false counts and missed counts before enabling counting in reports.

For each capture, fix the ultrasonic sensor in one measured position and keep that position unchanged during the set. Record a plain-text serial transcript and a short note with:

- Sensor position, orientation, and reflecting body part or surface.
- Person or anonymous participant label, and whether the same setup was used as earlier captures.
- Manually observed rep count, pace (slow/normal/fast), and any intentionally incomplete or non-push-up motion.
- Approximate start/end times of the set and any known Bluetooth/USB interruptions.

Name the files together, for example `set-001-serial.txt` and `set-001-notes.md`. Do not include a person's name in the filename. A trace is not a calibration result unless the target distance was measured independently.

To save a 60-second serial transcript while performing a set, use PowerShell's transcript around the existing monitor:

```powershell
Start-Transcript -Path 'A:\arduino\samples\labeled_pushups\set-001-serial.txt'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File A:\arduino\fitness_bench\monitor.ps1 -Port COM5 -DurationSeconds 60
Stop-Transcript
```

Close the radar before starting because one program owns COM5 at a time. The sketch prints `Boot token: ...` in response to `?` and CSV records in the form `sample,sequence,uptime_ms,status,raw_mm,filtered_mm,held`. Status values are defined in [the BLE protocol](../../protocol/ble-v1.md). The empty raw/filtered fields mean absent values. Do not hand-edit the raw transcript; correct any label or placement mistake in the notes file.

For analysis, the minimum useful dataset includes stationary known-distance targets, several slow and fast complete sets, and a few movements that should **not** count as push-ups. Compare the algorithm with the observed counts before showing a confident result to a user.
