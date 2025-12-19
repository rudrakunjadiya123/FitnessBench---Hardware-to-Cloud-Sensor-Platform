import { useState } from 'react';
import type { FitnessBenchApi, Measurement, Report, ServerSession } from './api';
import type { Collector } from './collection';

const reasonText: Record<string, string> = {
  rep_detector_not_validated: 'Push-up counting has not been validated against labeled sensor sessions.',
  no_samples: 'No measurements reached the server.',
  no_valid_distance: 'No ping produced a valid distance.',
  missing_notifications: 'The device sequence shows missing notifications.',
  failed_pings: 'Some pings returned no or invalid echo.',
  multiple_device_runs: 'The Nano restarted during this session.',
  collection_interrupted: 'The phone or Bluetooth collection was interrupted.',
};

function EvidenceTimeline({ samples }: { samples: Measurement[] }) {
  if (!samples.length) return <p>No measurement timeline is available.</p>;
  const valid = samples.filter((sample) => sample.status === 'valid' && sample.raw_distance_mm !== null);
  if (!valid.length) return <p>All loaded measurements lack a valid distance.</p>;
  const times = samples.map((sample) => Date.parse(sample.phone_received_at));
  const firstTime = Math.min(...times);
  const timeSpan = Math.max(1, Math.max(...times) - firstTime);
  const distances = valid.map((sample) => sample.raw_distance_mm as number);
  const minimum = Math.min(...distances);
  const distanceSpan = Math.max(1, Math.max(...distances) - minimum);
  const x = (sample: Measurement) => 20 + (Date.parse(sample.phone_received_at) - firstTime) / timeSpan * 600;
  const y = (sample: Measurement) => 160 - ((sample.raw_distance_mm as number) - minimum) / distanceSpan * 140;
  const lines: Array<[Measurement, Measurement]> = [];
  for (let index = 1; index < samples.length; index++) {
    const previous = samples[index - 1];
    const current = samples[index];
    if (previous.status === 'valid' && current.status === 'valid' &&
        previous.device_run_id === current.device_run_id && current.sequence === previous.sequence + 1) {
      lines.push([previous, current]);
    }
  }
  return (
    <div className="timeline">
      <svg viewBox="0 0 640 180" role="img" aria-label="Raw distance over phone receive time. Lines break at missing or invalid samples.">
        {lines.map(([a, b]) => <line key={`${a.device_run_id}:${a.sequence}`} x1={x(a)} y1={y(a)} x2={x(b)} y2={y(b)} stroke="#17634d" strokeWidth="2" />)}
        {valid.map((sample) => <circle key={`${sample.device_run_id}:${sample.sequence}`} cx={x(sample)} cy={y(sample)} r="3" fill="#17634d" />)}
        {samples.filter((sample) => sample.status !== 'valid').map((sample) => <circle key={`${sample.device_run_id}:${sample.sequence}`} cx={x(sample)} cy="170" r="4" fill="#a32626" />)}
      </svg>
      <p>Raw distance: {minimum}–{Math.max(...distances)} mm · Lines break at missing sequences and failed pings. Red dots mark failed pings.</p>
    </div>
  );
}

export default function ReportPage({ api, collector }: { api: FitnessBenchApi; collector: Collector }) {
  const [sessions, setSessions] = useState<ServerSession[]>([]);
  const [sessionId, setSessionId] = useState('');
  const [report, setReport] = useState<Report | null>(null);
  const [reportStale, setReportStale] = useState(false);
  const [samples, setSamples] = useState<Measurement[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [observedCount, setObservedCount] = useState('');
  const [pace, setPace] = useState('normal');
  const [captureNotes, setCaptureNotes] = useState('');

  async function run(task: () => Promise<void>): Promise<void> {
    setBusy(true);
    setMessage('');
    try { await task(); } catch (error) { setMessage(error instanceof Error ? error.message : String(error)); }
    finally { setBusy(false); }
  }

  async function loadReport(id: string): Promise<void> {
    const result = await api.report(id);
    setReport(result.report);
    setReportStale(result.report_stale);
    setObservedCount('');
    setPace('normal');
    setCaptureNotes('');
    setSamples([]);
    setNextCursor(null);
    if (result.report) {
      const page = await api.measurements(id, result.report.input_revision);
      setSamples(page.items);
      setNextCursor(page.next_cursor);
    }
  }

  async function downloadLabeledEvidence(): Promise<void> {
    const session = sessions.find((item) => item.id === sessionId);
    if (!session || !report) throw new Error('Load a report before exporting evidence.');
    if (reportStale) throw new Error('Generate a report for the latest evidence before labeling it.');
    if (!/^\d+$/.test(observedCount) || Number(observedCount) > 1000) {
      throw new Error('Enter a manually observed whole-number rep count from 0 to 1000.');
    }
    const measurements: Measurement[] = [];
    let cursor: string | null = null;
    for (let pageNumber = 0; pageNumber < 100; pageNumber++) {
      const page = await api.measurements(sessionId, report.input_revision, cursor);
      measurements.push(...page.items);
      cursor = page.next_cursor;
      if (!cursor) break;
    }
    if (cursor) throw new Error('Evidence export exceeded 100 pages; no partial file was saved.');
    const payload = {
      format: 'fitnessbench-labeled-trace-v1', exported_at: new Date().toISOString(),
      observed_rep_count: Number(observedCount), pace, notes: captureNotes,
      session, report, measurements,
    };
    const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `fitnessbench-labeled-${sessionId}.json`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return (
    <section>
      <h2>Push-up report</h2>
      <button disabled={busy} onClick={() => void run(async () => {
        const page = await api.sessions();
        setSessions(page.items);
        if (page.items.length && !sessionId) {
          setSessionId(page.items[0].id);
          await loadReport(page.items[0].id);
        }
      })}>Load my sessions</button>
      {sessions.length > 0 && <>
        <label>Session <select value={sessionId} onChange={(event) => void run(async () => {
          setSessionId(event.target.value);
          await loadReport(event.target.value);
        })}>
          {sessions.map((session) => <option key={session.id} value={session.id}>{new Date(session.started_at).toLocaleString()} · {session.state} · revision {session.data_revision}</option>)}
        </select></label>
        <button disabled={busy || !sessionId} onClick={() => void run(async () => {
          await collector.sync();
          await api.finalize(sessionId);
          await loadReport(sessionId);
        })}>Upload and generate report</button>
      </>}
      {message && <p className="error" role="alert">{message}</p>}
      {sessionId && !report && <p>Report pending. Stop collection and upload the queue before generating it.</p>}
      {report && <>
        {reportStale && <p className="error">New measurements arrived after this report. Upload remaining evidence and generate a new revision.</p>}
        <p><strong>{report.rep_count === null ? 'Rep count unavailable' : `${report.rep_count} push-ups`}</strong></p>
        <p>Status: {report.status} · input revision {report.input_revision} · algorithm {report.algorithm_version}</p>
        <p>{report.quality_metrics.sample_count} samples · {report.quality_metrics.valid_fraction === null ? 'no valid percentage' : `${Math.round(report.quality_metrics.valid_fraction * 100)}% valid`}</p>
        <ul>{report.quality_metrics.reasons.map((reason) => <li key={reason}>{reasonText[reason] ?? reason}</li>)}</ul>
        <EvidenceTimeline samples={samples} />
        {nextCursor && <button disabled={busy} onClick={() => void run(async () => {
          const page = await api.measurements(sessionId, report.input_revision, nextCursor);
          setSamples([...samples, ...page.items]);
          setNextCursor(page.next_cursor);
        })}>Load more evidence</button>}
        {nextCursor && <p>Showing {samples.length} measurements so far; more evidence is available.</p>}
        <h3>Pilot evidence capture</h3>
        <p>Record the count you observed yourself. This label is saved only in the downloaded file and does not change the report.</p>
        <label>Observed complete push-ups <input type="number" min="0" max="1000" step="1" value={observedCount} onChange={(event) => setObservedCount(event.target.value)} /></label>
        <label>Pace <select value={pace} onChange={(event) => setPace(event.target.value)}>
          <option value="slow">Slow</option><option value="normal">Normal</option><option value="fast">Fast</option><option value="mixed">Mixed</option><option value="non_push_up">Non-push-up movement</option>
        </select></label>
        <label>Mount and interruption notes <input value={captureNotes} onChange={(event) => setCaptureNotes(event.target.value)} /></label>
        <button disabled={busy || !observedCount || reportStale} onClick={() => void run(downloadLabeledEvidence)}>Download full labeled evidence</button>
      </>}
    </section>
  );
}
