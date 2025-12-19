export const SERVICE_UUID = 'fe630001-e986-4236-90dd-c1bc6a87c810';
export const SAMPLE_UUID = 'fe630004-e986-4236-90dd-c1bc6a87c810';
export const RUN_INFO_UUID = 'fe630005-e986-4236-90dd-c1bc6a87c810';

export type SampleStatus = 'valid' | 'no_echo' | 'invalid_echo';

export interface RunInfo {
  protocolVersion: 1;
  firmwareVersion: string;
  filterVersion: number;
  hardwareId: string;
  bootToken: string;
}

export interface DeviceSample {
  sequence: number;
  deviceUptimeMs: number;
  status: SampleStatus;
  rawDistanceMm: number | null;
  filteredDistanceMm: number | null;
  filteredHeld: boolean;
}

function hex64(view: DataView, offset: number): string {
  const low = view.getUint32(offset, true);
  const high = view.getUint32(offset + 4, true);
  return high.toString(16).padStart(8, '0') + low.toString(16).padStart(8, '0');
}

function distance(view: DataView, offset: number): number | null {
  const value = view.getUint16(offset, true);
  return value === 0xffff ? null : value;
}

export function decodeRunInfo(view: DataView): RunInfo {
  if (view.byteLength !== 20 || view.getUint8(0) !== 1) {
    throw new Error('Unsupported run information format.');
  }

  return {
    protocolVersion: 1,
    firmwareVersion: `${view.getUint8(1)}.${view.getUint8(2)}`,
    filterVersion: view.getUint8(3),
    hardwareId: hex64(view, 4),
    bootToken: hex64(view, 12),
  };
}

export function decodeSample(view: DataView): DeviceSample {
  if (view.byteLength !== 16 || view.getUint8(0) !== 1) {
    throw new Error('Unsupported sample format.');
  }

  const code = view.getUint8(1);
  const status: SampleStatus[] = ['valid', 'no_echo', 'invalid_echo'];
  const flags = view.getUint8(14);
  if (code > 2 || flags > 1 || view.getUint8(15) !== 0) {
    throw new Error('Unknown sample status or flags.');
  }

  const rawDistanceMm = distance(view, 10);
  const filteredDistanceMm = distance(view, 12);
  const filteredHeld = flags === 1;
  if (
    (code === 0 && (rawDistanceMm === null || filteredDistanceMm === null || filteredHeld)) ||
    (code !== 0 && rawDistanceMm !== null) ||
    (filteredHeld && filteredDistanceMm === null) ||
    (!filteredHeld && code !== 0 && filteredDistanceMm !== null)
  ) {
    throw new Error('Sample fields contradict its status.');
  }

  return {
    sequence: view.getUint32(2, true),
    deviceUptimeMs: view.getUint32(6, true),
    status: status[code],
    rawDistanceMm,
    filteredDistanceMm,
    filteredHeld,
  };
}
