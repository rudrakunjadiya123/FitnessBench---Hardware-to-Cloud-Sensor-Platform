import assert from 'node:assert/strict';
import test from 'node:test';
import { decodeRunInfo, decodeSample } from './protocol.ts';

function packet(hex) {
  const bytes = Uint8Array.from(hex.replaceAll(' ', '').match(/../g).map((part) => parseInt(part, 16)));
  return new DataView(bytes.buffer);
}

test('decodes the documented run identity', () => {
  assert.deepEqual(decodeRunInfo(packet('01 01 01 01 88 77 66 55 44 33 22 11 ef cd ab 89 67 45 23 01')), {
    protocolVersion: 1,
    firmwareVersion: '1.1',
    filterVersion: 1,
    hardwareId: '1122334455667788',
    bootToken: '0123456789abcdef',
  });
});

test('keeps valid, held, and absent distances distinct', () => {
  const valid = decodeSample(packet('01 00 2a 00 00 00 dc 05 00 00 c8 01 c6 01 00 00'));
  const held = decodeSample(packet('01 01 2b 00 00 00 d0 07 00 00 ff ff c6 01 01 00'));
  const absent = decodeSample(packet('01 01 2c 00 00 00 c4 09 00 00 ff ff ff ff 00 00'));
  assert.equal(valid.rawDistanceMm, 456);
  assert.equal(valid.filteredDistanceMm, 454);
  assert.equal(held.status, 'no_echo');
  assert.equal(held.rawDistanceMm, null);
  assert.equal(held.filteredHeld, true);
  assert.equal(absent.filteredDistanceMm, null);
});

test('rejects unknown and contradictory packets', () => {
  assert.throws(() => decodeSample(packet('02 00 2a 00 00 00 dc 05 00 00 c8 01 c6 01 00 00')));
  assert.throws(() => decodeSample(packet('01 01 2b 00 00 00 d0 07 00 00 00 00 c6 01 01 00')));
  assert.throws(() => decodeSample(packet('01 00 2a 00 00 00 dc 05 00 00 c8 01 c6 01 01 00')));
});
