import type { DeviceSample, RunInfo } from './protocol';

const DATABASE_NAME = 'fitnessbench-collector';
const DATABASE_VERSION = 2;

export interface LocalSession {
  id: string;
  ownerId: string;
  startedAt: string;
  stoppedAt: string | null;
  state: 'collecting' | 'stopped' | 'interrupted';
  deviceId?: string;
  mount?: { position: string; target: string; distance_direction: 'decreases_on_descent' | 'increases_on_descent' };
  serverStarted?: boolean;
  serverStopped?: boolean;
  stopReason?: 'user_finished' | 'collector_interrupted';
}

export interface StoredSample extends DeviceSample {
  id: string;
  ownerId: string;
  sessionId: string;
  hardwareId: string;
  bootToken: string;
  firmwareVersion: string;
  filterVersion: number;
  receivedAt: string;
  connectionId?: string;
  phoneElapsedMs?: number;
  uploadState: 'pending';
}

export interface CollectorEvent {
  id: string;
  ownerId: string;
  sessionId: string;
  at: string;
  kind: 'connected' | 'disconnected' | 'hidden' | 'visible' | 'sequence_gap' | 'collection_interrupted';
  detail: string;
  connectionId?: string;
  phoneElapsedMs?: number;
  missingCount?: number;
}

function requestResult<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

function transactionDone(transaction: IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    transaction.oncomplete = () => resolve();
    transaction.onabort = () => reject(transaction.error);
    transaction.onerror = () => reject(transaction.error);
  });
}

export async function openStore(): Promise<IDBDatabase> {
  const request = indexedDB.open(DATABASE_NAME, DATABASE_VERSION);
  request.onupgradeneeded = (event) => {
    const database = request.result;
    if (event.oldVersion < 1) {
      const sessions = database.createObjectStore('sessions', { keyPath: 'id' });
      sessions.createIndex('by_owner', 'ownerId');
      const samples = database.createObjectStore('samples', { keyPath: 'id' });
      samples.createIndex('by_session', 'sessionId');
      samples.createIndex('by_owner', 'ownerId');
      const events = database.createObjectStore('events', { keyPath: 'id' });
      events.createIndex('by_session', 'sessionId');
    }
    if (event.oldVersion < 2) database.createObjectStore('batches', { keyPath: 'id' });
  };
  return requestResult(request);
}

export async function createSession(
  database: IDBDatabase, ownerId: string,
  server?: Pick<LocalSession, 'deviceId' | 'mount'>,
): Promise<LocalSession> {
  const session: LocalSession = {
    id: crypto.randomUUID(), ownerId, startedAt: new Date().toISOString(), stoppedAt: null, state: 'collecting',
    ...server,
  };
  const transaction = database.transaction('sessions', 'readwrite');
  transaction.objectStore('sessions').add(session);
  await transactionDone(transaction);
  return session;
}

export async function stopSession(database: IDBDatabase, session: LocalSession, interrupted = false): Promise<void> {
  const transaction = database.transaction('sessions', 'readwrite');
  transaction.objectStore('sessions').put({
    ...session,
    stoppedAt: new Date().toISOString(),
    state: interrupted ? 'interrupted' : 'stopped',
    stopReason: interrupted ? 'collector_interrupted' : 'user_finished',
  } satisfies LocalSession);
  await transactionDone(transaction);
}

export async function recordEvent(database: IDBDatabase, event: Omit<CollectorEvent, 'id'>): Promise<void> {
  const transaction = database.transaction('events', 'readwrite');
  transaction.objectStore('events').add({ ...event, id: crypto.randomUUID() } satisfies CollectorEvent);
  await transactionDone(transaction);
}

export async function recordSample(
  database: IDBDatabase,
  session: LocalSession,
  run: RunInfo,
  sample: DeviceSample,
  receivedAt: string,
  previousSequence: number | null,
  connectionId?: string,
  phoneElapsedMs?: number,
): Promise<boolean> {
  const id = `${run.hardwareId}:${run.bootToken}:${sample.sequence}`;
  const stored: StoredSample = {
    ...sample,
    id,
    ownerId: session.ownerId,
    sessionId: session.id,
    hardwareId: run.hardwareId,
    bootToken: run.bootToken,
    firmwareVersion: run.firmwareVersion,
    filterVersion: run.filterVersion,
    receivedAt,
    connectionId,
    phoneElapsedMs,
    uploadState: 'pending',
  };
  const transaction = database.transaction(['samples', 'events'], 'readwrite');
  const done = transactionDone(transaction);
  const samples = transaction.objectStore('samples');
  const existing = await requestResult(samples.get(id)) as StoredSample | undefined;
  if (existing) {
    if (
      existing.sessionId !== session.id ||
      existing.firmwareVersion !== stored.firmwareVersion ||
      existing.filterVersion !== stored.filterVersion ||
      JSON.stringify(sampleFields(existing)) !== JSON.stringify(sampleFields(stored))
    ) {
      transaction.abort();
      await done.catch(() => undefined);
      throw new Error(`Conflicting sample identity ${id}.`);
    }
    await done;
    return false;
  }

  samples.add(stored);
  if (previousSequence !== null && sample.sequence > previousSequence + 1) {
    transaction.objectStore('events').add({
      id: crypto.randomUUID(),
      ownerId: session.ownerId,
      sessionId: session.id,
      at: receivedAt,
      kind: 'sequence_gap',
      detail: `Missing sequences ${previousSequence + 1} through ${sample.sequence - 1} in run ${run.bootToken}.`,
      connectionId, phoneElapsedMs,
      missingCount: sample.sequence - previousSequence - 1,
    } satisfies CollectorEvent);
  }
  await done;
  return true;
}

function sampleFields(sample: StoredSample): DeviceSample {
  const { sequence, deviceUptimeMs, status, rawDistanceMm, filteredDistanceMm, filteredHeld } = sample;
  return { sequence, deviceUptimeMs, status, rawDistanceMm, filteredDistanceMm, filteredHeld };
}

export async function pendingCount(database: IDBDatabase, ownerId: string): Promise<number> {
  const transaction = database.transaction('samples', 'readonly');
  const count = await requestResult(transaction.objectStore('samples').index('by_owner').count(ownerId));
  await transactionDone(transaction);
  return count;
}

export async function queueAge(database: IDBDatabase, ownerId: string): Promise<string | null> {
  const transaction = database.transaction('samples', 'readonly');
  const samples = await requestResult(transaction.objectStore('samples').index('by_owner').getAll(ownerId)) as StoredSample[];
  await transactionDone(transaction);
  if (!samples.length) return null;
  return samples.reduce((oldest, sample) => sample.receivedAt < oldest ? sample.receivedAt : oldest, samples[0].receivedAt);
}

export async function interruptOpenSessions(database: IDBDatabase, ownerId: string): Promise<void> {
  const transaction = database.transaction('sessions', 'readwrite');
  const store = transaction.objectStore('sessions');
  const sessions = await requestResult(store.index('by_owner').getAll(ownerId)) as LocalSession[];
  for (const session of sessions) {
    if (session.state === 'collecting') {
      store.put({
        ...session, stoppedAt: new Date().toISOString(), state: 'interrupted',
        stopReason: 'collector_interrupted',
      } satisfies LocalSession);
    }
  }
  await transactionDone(transaction);
}

export interface PendingBatch {
  id: string;
  ownerId: string;
  sessionId: string;
  sampleIds: string[];
  eventIds: string[];
  body: object;
}

export async function ownerSessions(database: IDBDatabase, ownerId: string): Promise<LocalSession[]> {
  const transaction = database.transaction('sessions', 'readonly');
  const rows = await requestResult(transaction.objectStore('sessions').index('by_owner').getAll(ownerId)) as LocalSession[];
  await transactionDone(transaction);
  return rows;
}

export async function updateSession(database: IDBDatabase, session: LocalSession): Promise<void> {
  const transaction = database.transaction('sessions', 'readwrite');
  transaction.objectStore('sessions').put(session);
  await transactionDone(transaction);
}

export async function pendingForSession(database: IDBDatabase, sessionId: string): Promise<{
  samples: StoredSample[]; events: CollectorEvent[];
}> {
  const transaction = database.transaction(['samples', 'events'], 'readonly');
  const samples = await requestResult(transaction.objectStore('samples').index('by_session').getAll(sessionId)) as StoredSample[];
  const events = await requestResult(transaction.objectStore('events').index('by_session').getAll(sessionId)) as CollectorEvent[];
  await transactionDone(transaction);
  return { samples, events };
}

export async function savedBatches(database: IDBDatabase, ownerId: string): Promise<PendingBatch[]> {
  const transaction = database.transaction('batches', 'readonly');
  const rows = await requestResult(transaction.objectStore('batches').getAll()) as PendingBatch[];
  await transactionDone(transaction);
  return rows.filter((row) => row.ownerId === ownerId);
}

export async function saveBatch(database: IDBDatabase, batch: PendingBatch): Promise<void> {
  const transaction = database.transaction('batches', 'readwrite');
  transaction.objectStore('batches').add(batch);
  await transactionDone(transaction);
}

export async function acknowledgeBatch(database: IDBDatabase, batch: PendingBatch): Promise<void> {
  const transaction = database.transaction(['batches', 'samples', 'events'], 'readwrite');
  for (const id of batch.sampleIds) transaction.objectStore('samples').delete(id);
  for (const id of batch.eventIds) transaction.objectStore('events').delete(id);
  transaction.objectStore('batches').delete(batch.id);
  await transactionDone(transaction);
}

export async function exportOwner(database: IDBDatabase, ownerId: string): Promise<object> {
  const transaction = database.transaction(['sessions', 'samples', 'events', 'batches'], 'readonly');
  const [sessions, samples, events, batches] = await Promise.all([
    requestResult(transaction.objectStore('sessions').index('by_owner').getAll(ownerId)) as Promise<LocalSession[]>,
    requestResult(transaction.objectStore('samples').index('by_owner').getAll(ownerId)) as Promise<StoredSample[]>,
    requestResult(transaction.objectStore('events').getAll()) as Promise<CollectorEvent[]>,
    requestResult(transaction.objectStore('batches').getAll()) as Promise<PendingBatch[]>,
  ]);
  await transactionDone(transaction);
  return {
    format: 'fitnessbench-local-evidence-v1', exportedAt: new Date().toISOString(),
    ownerId, sessions, samples,
    events: events.filter((event) => event.ownerId === ownerId),
    batches: batches.filter((batch) => batch.ownerId === ownerId),
  };
}
