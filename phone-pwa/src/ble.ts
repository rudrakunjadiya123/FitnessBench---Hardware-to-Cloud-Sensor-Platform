import { decodeRunInfo, decodeSample, RUN_INFO_UUID, SAMPLE_UUID, SERVICE_UUID } from './protocol';
import type { DeviceSample, RunInfo } from './protocol';

export interface BleConnection {
  run: RunInfo;
  disconnect(): void;
}

export async function connectToBench(
  onSample: (sample: DeviceSample, receivedAt: string, run: RunInfo) => void,
  onDisconnect: () => void,
  onError: (error: Error) => void,
): Promise<BleConnection> {
  if (!navigator.bluetooth || !window.isSecureContext) {
    throw new Error('Web Bluetooth requires a supported browser and a secure HTTPS page.');
  }

  const device = await navigator.bluetooth.requestDevice({
    filters: [{ services: [SERVICE_UUID] }],
  });
  const server = await device.gatt?.connect();
  if (!server) {
    throw new Error('Could not connect to the Nano.');
  }

  try {
    const service = await server.getPrimaryService(SERVICE_UUID);
    const runCharacteristic = await service.getCharacteristic(RUN_INFO_UUID);
    const run = decodeRunInfo(await runCharacteristic.readValue());
    const sampleCharacteristic = await service.getCharacteristic(SAMPLE_UUID);

    const handleValue = (event: Event) => {
      const value = (event.target as BluetoothRemoteGATTCharacteristic).value;
      if (!value) return;
      // Copy the bytes now: the browser may reuse its DataView after this callback.
      try {
        const bytes = new Uint8Array(value.byteLength);
        bytes.set(new Uint8Array(value.buffer, value.byteOffset, value.byteLength));
        onSample(decodeSample(new DataView(bytes.buffer)), new Date().toISOString(), run);
      } catch (error) {
        onError(error instanceof Error ? error : new Error(String(error)));
      }
    };
    const handleDisconnect = () => {
      sampleCharacteristic.removeEventListener('characteristicvaluechanged', handleValue);
      device.removeEventListener('gattserverdisconnected', handleDisconnect);
      onDisconnect();
    };

    sampleCharacteristic.addEventListener('characteristicvaluechanged', handleValue);
    device.addEventListener('gattserverdisconnected', handleDisconnect);
    await sampleCharacteristic.startNotifications();

    return {
      run,
      disconnect() {
        sampleCharacteristic.removeEventListener('characteristicvaluechanged', handleValue);
        device.removeEventListener('gattserverdisconnected', handleDisconnect);
        server.disconnect();
      },
    };
  } catch (error) {
    server.disconnect();
    throw error;
  }
}
