import { ApiFailure, FitnessBenchApi } from './api';
import { acknowledgeBatch, ownerSessions, pendingForSession, saveBatch, savedBatches, updateSession } from './localStore';
import type { CollectorEvent, LocalSession, PendingBatch, StoredSample } from './localStore';

const BATCH_SIZE = 100;

function sampleBody(sample: StoredSample): object {
  return {
    sequence: sample.sequence,
    device_uptime_ms: sample.deviceUptimeMs,
    status: sample.status,
    raw_distance_mm: sample.rawDistanceMm,
    filtered_distance_mm: sample.filteredDistanceMm,
    filtered_held: sample.filteredHeld,
    connection_id: sample.connectionId,
    phone_received_at: sample.receivedAt,
    phone_elapsed_ms: sample.phoneElapsedMs,
  };
}

function eventBody(event: CollectorEvent): object {
  const eventTypes = {
    connected: 'ble_connected', disconnected: 'ble_disconnected',
    hidden: 'page_hidden', visible: 'page_resumed',
    sequence_gap: 'sequence_gap', collection_interrupted: 'collector_interrupted',
  } as const;
  return {
    event_id: event.id, connection_id: event.connectionId ?? null,
    event_type: eventTypes[event.kind], phone_occurred_at: event.at,
    phone_elapsed_ms: event.phoneElapsedMs,
    details: { message: event.detail, ...(event.missingCount ? { missing_count: event.missingCount } : {}) },
  };
}

function nextBatch(session: LocalSession, samples: StoredSample[], events: CollectorEvent[]): PendingBatch {
  const first = samples[0];
  const sameRun = first ? samples.filter((sample) => sample.hardwareId === first.hardwareId && sample.bootToken === first.bootToken) : [];
  const selectedSamples = sameRun.slice(0, BATCH_SIZE);
  const selectedEvents = events.slice(0, BATCH_SIZE);
  return {
    id: crypto.randomUUID(), ownerId: session.ownerId, sessionId: session.id,
    sampleIds: selectedSamples.map((sample) => sample.id),
    eventIds: selectedEvents.map((event) => event.id),
    body: {
      batch_id: crypto.randomUUID(),
      device_run: first ? {
        hardware_id: first.hardwareId, boot_token: first.bootToken,
        firmware_version: first.firmwareVersion, filter_version: first.filterVersion,
        protocol_version: 1,
      } : null,
      samples: selectedSamples.map(sampleBody), events: selectedEvents.map(eventBody),
    },
  };
}

async function sendBatch(database: IDBDatabase, api: FitnessBenchApi, batch: PendingBatch): Promise<void> {
  await api.batch(batch.sessionId, batch.body);
  await acknowledgeBatch(database, batch);
}

export async function syncOwner(
  database: IDBDatabase, ownerId: string, api: FitnessBenchApi,
  onProgress: (message: string) => void,
): Promise<void> {
  const sessions = (await ownerSessions(database, ownerId)).filter((session) => session.deviceId);
  for (const session of sessions) {
    if (!session.serverStarted) {
      await api.start(session);
      session.serverStarted = true;
      await updateSession(database, session);
    }
    if (session.stoppedAt && !session.serverStopped) {
      await api.stop(session);
      session.serverStopped = true;
      await updateSession(database, session);
    }

    // A saved body is sent unchanged after a lost response or browser restart.
    for (const batch of (await savedBatches(database, ownerId)).filter((item) => item.sessionId === session.id)) {
      await sendBatch(database, api, batch);
      onProgress(`Acknowledged batch ${batch.id}.`);
    }
    while (true) {
      const { samples, events } = await pendingForSession(database, session.id);
      if (!samples.length && !events.length) break;
      const batch = nextBatch(session, samples, events);
      await saveBatch(database, batch);
      await sendBatch(database, api, batch);
      onProgress(`Uploaded ${batch.sampleIds.length} samples and ${batch.eventIds.length} events.`);
    }
  }
}

export async function retrySync(
  database: IDBDatabase, ownerId: string, api: FitnessBenchApi,
  onProgress: (message: string) => void,
): Promise<void> {
  for (let attempt = 0; attempt < 4; attempt++) {
    try {
      await syncOwner(database, ownerId, api, onProgress);
      return;
    } catch (error) {
      if (!(error instanceof ApiFailure) || !error.retryable || attempt === 3) throw error;
      const delay = Math.min(8000, 500 * 2 ** attempt) + Math.random() * 250;
      onProgress(`Upload retry ${attempt + 1} in ${Math.ceil(delay / 1000)} seconds.`);
      await new Promise((resolve) => setTimeout(resolve, delay));
    }
  }
}
