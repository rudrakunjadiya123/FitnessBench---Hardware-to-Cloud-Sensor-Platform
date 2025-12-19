import { useEffect, useState } from 'react';
import { Collector } from './collection';
import type { CollectorSnapshot } from './collection';
import ReportPage from './ReportPage';
import './style.css';

export default function App() {
  const [snapshot, setSnapshot] = useState<CollectorSnapshot>({
    connected: false, collecting: false, run: null, latest: null,
    latestReceivedAt: null, pending: 0, oldestPendingAt: null, gapCount: 0, message: 'Opening local storage.',
  });
  const [collector] = useState(() => new Collector(setSnapshot));
  const [ready, setReady] = useState(false);
  const [error, setError] = useState('');
  const [, setClock] = useState(0);
  const [serverUrl, setServerUrl] = useState('http://localhost:8000');
  const [token, setToken] = useState('');
  const [account, setAccount] = useState('');
  const [mountPosition, setMountPosition] = useState('floor');
  const [mountTarget, setMountTarget] = useState('chest');
  const [distanceDirection, setDistanceDirection] = useState<'decreases_on_descent' | 'increases_on_descent'>('decreases_on_descent');

  useEffect(() => {
    void collector.initialize().then(() => setReady(true)).catch((cause) => setError(String(cause)));
    const timer = window.setInterval(() => setClock(Date.now()), 250);
    return () => window.clearInterval(timer);
  }, [collector]);

  async function action(task: () => Promise<void>): Promise<void> {
    setError('');
    try { await task(); } catch (cause) { setError(cause instanceof Error ? cause.message : String(cause)); }
  }

  async function downloadEvidence(): Promise<void> {
    const data = await collector.localEvidence();
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `fitnessbench-evidence-${new Date().toISOString().slice(0, 10)}.json`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  const sample = snapshot.latest;
  const fresh = collector.isFresh();
  const distance = sample?.filteredDistanceMm;
  const display = fresh && distance !== null && distance !== undefined
    ? `${distance} mm`
    : '—';
  const status = !snapshot.connected ? 'Disconnected'
    : !sample ? 'Waiting for a sample'
    : !fresh ? sample.status === 'valid' ? 'Stale reading' : sample.status.replace('_', ' ')
    : 'Fresh reading';

  return (
    <main>
      <header>
        <p className="eyebrow">FitnessBench · local collector</p>
        <h1>Push-up sensor</h1>
        <p>Keep this page open while collecting. The phone test will establish what happens when the screen locks.</p>
      </header>

      <section className="reading" aria-live="polite">
        <span className="status">{status}</span>
        <strong>{display}</strong>
        {sample?.filteredHeld && <p>Last filtered value held after a failed ping; no fresh distance.</p>}
        {sample?.status === 'valid' && <p>Raw: {sample.rawDistanceMm} mm · sequence: {sample.sequence}</p>}
      </section>

      <section className="controls">
        <h2>Collection</h2>
        <p>Record how the sensor is mounted for this push-up session.</p>
        <label>Sensor position <input maxLength={100} value={mountPosition} onChange={(event) => setMountPosition(event.target.value)} /></label>
        <label>Measured target <input maxLength={100} value={mountTarget} onChange={(event) => setMountTarget(event.target.value)} /></label>
        <label>Distance on descent <select value={distanceDirection} onChange={(event) => setDistanceDirection(event.target.value as typeof distanceDirection)}>
          <option value="decreases_on_descent">Decreases</option>
          <option value="increases_on_descent">Increases</option>
        </select></label>
        <div className="buttons">
          <button disabled={!ready || snapshot.connected} onClick={() => void action(() => collector.connect())}>Connect Nano</button>
          <button disabled={!ready || !snapshot.connected || snapshot.collecting || !mountPosition.trim() || !mountTarget.trim()} onClick={() => void action(() => collector.start({ position: mountPosition.trim(), target: mountTarget.trim(), distance_direction: distanceDirection }))}>Start</button>
          <button disabled={!snapshot.collecting} onClick={() => void action(() => collector.stop())}>Stop</button>
          <button className="quiet" disabled={!snapshot.connected} onClick={() => collector.disconnect()}>Disconnect</button>
        </div>
        <p role="status">{snapshot.message}</p>
        {error && <p className="error" role="alert">{error}</p>}
      </section>

      <section>
        <h2>Server account</h2>
        <p>Use an access token from the configured identity provider. The token stays in this tab's memory.</p>
        <label>API URL <input value={serverUrl} onChange={(event) => setServerUrl(event.target.value)} /></label>
        <label>Bearer token <input type="password" value={token} onChange={(event) => setToken(event.target.value)} /></label>
        <div className="buttons">
          <button disabled={!ready || !token || snapshot.collecting} onClick={() => void action(async () => {
            setAccount(await collector.useAccount(serverUrl, token));
            setToken('');
          })}>Use account</button>
          <button disabled={!account || snapshot.collecting} onClick={() => void action(() => collector.sync())}>Upload pending</button>
        </div>
        <p>{account || 'No server account connected. New sessions stay local.'}</p>
      </section>

      <section className="facts">
        <h2>Saved on this phone</h2>
        <dl>
          <div><dt>Pending upload</dt><dd>{snapshot.pending}</dd></div>
          <div><dt>Oldest pending</dt><dd>{snapshot.oldestPendingAt ? `${Math.max(0, Math.round((Date.now() - Date.parse(snapshot.oldestPendingAt)) / 60000))} min ago` : '—'}</dd></div>
          <div><dt>Missing sequence numbers</dt><dd>{snapshot.gapCount}</dd></div>
          <div><dt>Device</dt><dd>{snapshot.run?.hardwareId ?? '—'}</dd></div>
          <div><dt>Boot run</dt><dd>{snapshot.run?.bootToken ?? '—'}</dd></div>
        </dl>
        <button className="quiet" disabled={!ready} onClick={() => void action(downloadEvidence)}>Download local evidence</button>
        <p>Older local test records remain under their original local owner and are never uploaded to a signed-in account.</p>
      </section>
      {account && collector.serverApi && <ReportPage key={account} api={collector.serverApi} collector={collector} />}
    </main>
  );
}
