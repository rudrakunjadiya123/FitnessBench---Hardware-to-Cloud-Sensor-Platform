import { connectToBench } from './ble';
import type { BleConnection } from './ble';
import { createSession, exportOwner, interruptOpenSessions, openStore, pendingCount, queueAge, recordEvent, recordSample, stopSession } from './localStore';
import type { LocalSession } from './localStore';
import type { DeviceSample, RunInfo } from './protocol';
import { FitnessBenchApi } from './api';
import { retrySync } from './sync';

const STALE_AFTER_MS = 1500;
const OWNER_KEY = 'fitnessbench-local-owner';

export interface CollectorSnapshot {
  connected: boolean;
  collecting: boolean;
  run: RunInfo | null;
  latest: DeviceSample | null;
  latestReceivedAt: string | null;
  pending: number;
  oldestPendingAt: string | null;
  gapCount: number;
  message: string;
}

export class Collector {
  private database: IDBDatabase | null = null;
  private connection: BleConnection | null = null;
  private session: LocalSession | null = null;
  private ownerId = '';
  private api: FitnessBenchApi | null = null;
  private devices: Array<{ id: string; hardware_id: string; display_name: string; available: boolean }> = [];
  private connectionId: string | null = null;
  private sessionStartedMs = 0;
  private releaseLock: (() => void) | null = null;
  private writes: Promise<void> = Promise.resolve();
  private writeFailed = false;
  private lastSequenceByRun = new Map<string, number>();
  private snapshot: CollectorSnapshot = {
    connected: false, collecting: false, run: null, latest: null,
    latestReceivedAt: null, pending: 0, oldestPendingAt: null, gapCount: 0, message: 'Ready to connect.',
  };

  constructor(private readonly onChange: (snapshot: CollectorSnapshot) => void) {}

  async initialize(): Promise<void> {
    this.ownerId = localStorage.getItem(OWNER_KEY) ?? `local:${crypto.randomUUID()}`;
    localStorage.setItem(OWNER_KEY, this.ownerId);
    this.database = await openStore();
    // Only the tab that owns the collection lock may close sessions left open by a crashed tab.
    if (navigator.locks) {
      await navigator.locks.request('fitnessbench-collector', { ifAvailable: true }, async (lock) => {
        if (lock && this.database) await interruptOpenSessions(this.database, this.ownerId);
      });
    }
    this.update({
      pending: await pendingCount(this.database, this.ownerId),
      oldestPendingAt: await queueAge(this.database, this.ownerId),
    });
    document.addEventListener('visibilitychange', this.onVisibilityChange);
    window.addEventListener('online', this.onOnline);
  }

  get state(): CollectorSnapshot { return this.snapshot; }
  get serverApi(): FitnessBenchApi | null { return this.api; }

  async useAccount(baseUrl: string, token: string): Promise<string> {
    if (this.session) throw new Error('Stop collection before changing accounts.');
    const api = new FitnessBenchApi(baseUrl.replace(/\/$/, ''), token);
    const user = await api.me();
    const devices = await api.devices();
    if (this.database && navigator.locks) {
      await navigator.locks.request('fitnessbench-collector', { ifAvailable: true }, async (lock) => {
        if (lock && this.database) await interruptOpenSessions(this.database, user.id);
      });
    }
    this.api = api;
    this.ownerId = user.id;
    this.devices = devices;
    if (this.database) this.update({
      pending: await pendingCount(this.database, this.ownerId),
      oldestPendingAt: await queueAge(this.database, this.ownerId),
      latest: null, latestReceivedAt: null, gapCount: 0,
    });
    if (navigator.onLine) this.onOnline();
    return `${user.id} · ${devices.length} accessible device(s)`;
  }

  async sync(): Promise<void> {
    if (!this.database || !this.api) throw new Error('Connect a verified account first.');
    await this.writes;
    if (!navigator.locks) throw new Error('This browser cannot safely lock the upload queue.');
    const database = this.database;
    const api = this.api;
    const completed = await navigator.locks.request(`fitnessbench-sync:${this.ownerId}`, { ifAvailable: true }, async (lock) => {
      if (!lock) return false;
      await retrySync(database, this.ownerId, api, (message) => this.update({ message }));
      return true;
    });
    if (!completed) throw new Error('Another tab is uploading this account queue.');
    this.update({
      pending: await pendingCount(this.database, this.ownerId),
      oldestPendingAt: await queueAge(this.database, this.ownerId),
      message: 'All pending account samples acknowledged.',
    });
  }

  async localEvidence(): Promise<object> {
    if (!this.database) throw new Error('Local storage is unavailable.');
    await this.writes;
    return exportOwner(this.database, this.ownerId);
  }

  isFresh(now = Date.now()): boolean {
    return this.snapshot.connected && this.snapshot.latest?.status === 'valid' &&
      this.snapshot.latestReceivedAt !== null &&
      now - Date.parse(this.snapshot.latestReceivedAt) <= STALE_AFTER_MS;
  }

  async connect(): Promise<void> {
    if (this.connection) return;
    const connection = await connectToBench(
      (sample, receivedAt, run) => this.onSample(sample, receivedAt, run),
      () => this.onDisconnect(),
      (error) => this.fail(error),
    );
    this.connection = connection;
    this.connectionId = crypto.randomUUID();
    this.update({ connected: true, run: connection.run, latest: null, latestReceivedAt: null, message: 'Connected.' });
    if (this.session) this.enqueueEvent('connected', `Run ${connection.run.bootToken}`);
  }

  async start(mount: NonNullable<LocalSession['mount']>): Promise<void> {
    if (!this.database || !this.connection || this.session) {
      throw new Error('Connect to the Nano before starting a new session.');
    }
    if (!navigator.locks) {
      throw new Error('This browser does not support the tab lock required for safe collection.');
    }
    await this.acquireLock();
    try {
      await interruptOpenSessions(this.database, this.ownerId);
      if (this.api) {
        const device = this.devices.find((item) => item.hardware_id === this.connection?.run.hardwareId);
        if (!device) throw new Error('This Nano is not assigned to the signed-in account.');
        this.session = await createSession(this.database, this.ownerId, {
          deviceId: device.id,
          mount,
        });
        await this.api.start(this.session);
        this.session.serverStarted = true;
        const transaction = this.database.transaction('sessions', 'readwrite');
        transaction.objectStore('sessions').put(this.session);
        await new Promise<void>((resolve, reject) => {
          transaction.oncomplete = () => resolve();
          transaction.onerror = () => reject(transaction.error);
        });
      } else {
        this.session = await createSession(this.database, this.ownerId);
      }
      this.sessionStartedMs = performance.now();
      this.writeFailed = false;
      this.lastSequenceByRun.clear();
      this.update({ collecting: true, gapCount: 0, message: 'Collecting to this phone.' });
      this.enqueueEvent('connected', `Run ${this.connection.run.bootToken}`);
    } catch (error) {
      if (this.session && this.database) await stopSession(this.database, this.session, true);
      this.session = null;
      this.releaseLock?.();
      this.releaseLock = null;
      throw error;
    }
  }

  async stop(): Promise<void> {
    const session = this.session;
    if (!session || !this.database) return;
    this.session = null;
    this.update({ collecting: false, message: 'Collection stopped. Samples remain on this phone.' });
    try {
      await this.writes;
      await stopSession(this.database, session, this.writeFailed);
      if (this.api) await this.sync();
    } finally {
      this.releaseLock?.();
      this.releaseLock = null;
    }
  }

  disconnect(): void {
    if (this.session) this.enqueueEvent('disconnected', 'Disconnected by collector.');
    this.connection?.disconnect();
    this.connection = null;
    this.connectionId = null;
    this.update({ connected: false, run: null, latest: null, latestReceivedAt: null, message: 'Disconnected.' });
  }

  private onSample(sample: DeviceSample, receivedAt: string, run: RunInfo): void {
    const session = this.session;
    const database = this.database;
    const connectionId = this.connectionId;
    const phoneElapsedMs = Math.max(0, Math.round(performance.now() - this.sessionStartedMs));
    if (!session || !database) return;

    // Serializing writes preserves notification order and makes a storage failure visible.
    this.writes = this.writes.then(async () => {
      const runKey = `${run.hardwareId}:${run.bootToken}`;
      const previous = this.lastSequenceByRun.get(runKey) ?? null;
      const added = await recordSample(
        database, session, run, sample, receivedAt, previous,
        connectionId ?? undefined, phoneElapsedMs,
      );
      if (!added) return;
      if (previous !== null && sample.sequence > previous + 1) {
        this.update({ gapCount: this.snapshot.gapCount + sample.sequence - previous - 1 });
      }
      if (previous === null || sample.sequence > previous) {
        this.lastSequenceByRun.set(runKey, sample.sequence);
      }
      this.update({
        latest: sample, latestReceivedAt: receivedAt, pending: this.snapshot.pending + 1,
        oldestPendingAt: this.snapshot.oldestPendingAt ?? receivedAt,
      });
    }).catch((error) => this.fail(error instanceof Error ? error : new Error(String(error))));
  }

  private enqueueEvent(kind: 'connected' | 'disconnected' | 'hidden' | 'visible', detail: string): void {
    const session = this.session;
    const database = this.database;
    if (!session || !database) return;
    this.writes = this.writes.then(() => recordEvent(database, {
      ownerId: session.ownerId, sessionId: session.id, at: new Date().toISOString(), kind, detail,
      connectionId: this.connectionId ?? undefined,
      phoneElapsedMs: Math.max(0, Math.round(performance.now() - this.sessionStartedMs)),
    })).catch((error) => this.fail(error instanceof Error ? error : new Error(String(error))));
  }

  private onDisconnect = (): void => {
    this.connection = null;
    this.connectionId = null;
    this.update({ connected: false, run: null, latest: null, latestReceivedAt: null, message: 'BLE disconnected. Reconnect to continue.' });
    this.enqueueEvent('disconnected', 'BLE link lost.');
  };

  private onVisibilityChange = (): void => {
    if (!this.session) return;
    this.enqueueEvent(document.hidden ? 'hidden' : 'visible', document.hidden ? 'Page hidden.' : 'Page visible.');
    if (document.hidden) this.update({ message: 'Page hidden; collection may pause.' });
  };

  private onOnline = (): void => {
    if (!this.api || this.session) return;
    void this.sync().catch((error) => {
      this.update({ message: `Upload pending: ${error instanceof Error ? error.message : String(error)}` });
    });
  };

  private fail(error: Error): void {
    this.writeFailed = true;
    this.update({ message: `Collection error: ${error.message}` });
    if (this.session) {
      const session = this.session;
      this.session = null;
      this.update({ collecting: false });
      if (this.database) void stopSession(this.database, session, true).catch(() => undefined);
      this.releaseLock?.();
      this.releaseLock = null;
    }
  }

  private update(change: Partial<CollectorSnapshot>): void {
    this.snapshot = { ...this.snapshot, ...change };
    this.onChange(this.snapshot);
  }

  private acquireLock(): Promise<void> {
    return new Promise((resolve, reject) => {
      void navigator.locks.request('fitnessbench-collector', { ifAvailable: true }, async (lock) => {
        if (!lock) {
          reject(new Error('Another tab is already collecting.'));
          return;
        }
        await new Promise<void>((release) => { this.releaseLock = release; resolve(); });
      }).catch(reject);
    });
  }
}
