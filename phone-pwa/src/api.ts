import type { LocalSession } from './localStore';

export interface ServerSession {
  id: string;
  state: string;
  data_revision: number;
  started_at: string;
  mount: { position: string; target: string; distance_direction: string };
}

export interface Report {
  report_id: string;
  input_revision: number;
  algorithm_version: string;
  status: string;
  rep_count: number | null;
  quality_metrics: {
    reasons: string[];
    sample_count: number;
    valid_fraction: number | null;
    status_counts: Record<string, number>;
    sequence_gap_sizes: number[];
    valid_segment_lengths: number[];
  };
}

export interface Measurement {
  device_run_id: string;
  sequence: number;
  status: string;
  raw_distance_mm: number | null;
  filtered_distance_mm: number | null;
  phone_received_at: string;
}

export class ApiFailure extends Error {
  constructor(public readonly status: number, message: string) { super(message); }
  get retryable(): boolean { return this.status === 429 || this.status >= 500 || this.status === 0; }
}

export class FitnessBenchApi {
  constructor(private readonly baseUrl: string, private readonly token: string) {}

  private async request(path: string, method = 'GET', body?: object): Promise<unknown> {
    let response: Response;
    try {
      response = await fetch(`${this.baseUrl}${path}`, {
        method,
        headers: { Authorization: `Bearer ${this.token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
        body: body ? JSON.stringify(body) : undefined,
      });
    } catch (error) {
      throw new ApiFailure(0, error instanceof Error ? error.message : 'Network unavailable.');
    }
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      throw new ApiFailure(response.status, data?.error?.message ?? data?.detail ?? `HTTP ${response.status}`);
    }
    return data;
  }

  me(): Promise<{ id: string }> { return this.request('/v1/me') as Promise<{ id: string }>; }
  devices(): Promise<Array<{ id: string; hardware_id: string; display_name: string; available: boolean }>> {
    return this.request('/v1/devices') as Promise<Array<{ id: string; hardware_id: string; display_name: string; available: boolean }>>;
  }
  start(session: LocalSession): Promise<unknown> {
    return this.request('/v1/sessions', 'POST', {
      id: session.id, device_id: session.deviceId, mount: session.mount, exercise_type: 'push_up',
    });
  }
  stop(session: LocalSession): Promise<unknown> {
    return this.request(`/v1/sessions/${session.id}/stop`, 'POST', {
      client_collection_ended_at: session.stoppedAt,
      reason: session.stopReason,
    });
  }
  batch(sessionId: string, body: object): Promise<unknown> {
    return this.request(`/v1/sessions/${sessionId}/batches`, 'POST', body);
  }

  sessions(): Promise<{ items: ServerSession[]; next_cursor: string | null }> {
    return this.request('/v1/sessions?limit=100') as Promise<{ items: ServerSession[]; next_cursor: string | null }>;
  }
  finalize(sessionId: string): Promise<Report> {
    return this.request(`/v1/sessions/${sessionId}/finalize`, 'POST', { client_queue_drained: true }) as Promise<Report>;
  }
  report(sessionId: string): Promise<{
    status: string; report: Report | null; report_stale: boolean; current_input_revision: number;
  }> {
    return this.request(`/v1/sessions/${sessionId}/report`) as Promise<{
      status: string; report: Report | null; report_stale: boolean; current_input_revision: number;
    }>;
  }
  measurements(sessionId: string, revision: number, cursor: string | null = null): Promise<{
    items: Measurement[]; next_cursor: string | null;
  }> {
    const params = new URLSearchParams({ through_revision: String(revision), limit: '200' });
    if (cursor) params.set('cursor', cursor);
    return this.request(`/v1/sessions/${sessionId}/measurements?${params}`) as Promise<{
      items: Measurement[]; next_cursor: string | null;
    }>;
  }
}
