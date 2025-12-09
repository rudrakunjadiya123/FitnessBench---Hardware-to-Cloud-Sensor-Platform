#include <ArduinoBLE.h>
#include <nrf.h>

const int triggerPin = 11, echoPin = A6;
// A 10 kΩ / 10 kΩ divider makes the 5 V ECHO pulse about 2.5 V.
// A6 samples that pulse below the uncertain digital HIGH threshold at D12.
const int echoAdcThreshold = 512;  // approximately 1.65 V at 3.3 V reference
unsigned long echoAdcSamples = 0;
unsigned long echoAdcHighSamples = 0;
int echoAdcPeak = 0;
BLEService bench("fe630001-e986-4236-90dd-c1bc6a87c810");
BLEStringCharacteristic readings("fe630002-e986-4236-90dd-c1bc6a87c810", BLERead | BLENotify, 64);
BLECharacteristic samples("fe630004-e986-4236-90dd-c1bc6a87c810", BLERead | BLENotify, 16, true);
BLECharacteristic runInfo("fe630005-e986-4236-90dd-c1bc6a87c810", BLERead, 20, true);

const uint8_t protocolVersion = 1;
const uint8_t firmwareMajor = 1;
const uint8_t firmwareMinor = 1;
const uint8_t filterVersion = 1;
const uint16_t missingDistanceMm = 0xffff;

enum SampleStatus : uint8_t { SampleValid = 0, SampleNoEcho = 1, SampleInvalidEcho = 2 };
uint64_t bootToken = 0;
uint32_t nextSampleSequence = 0;
uint32_t pingStartedMs = 0;

enum SonarState { SonarIdle, SonarWaitRise, SonarWaitFall };
SonarState sonarState = SonarIdle;
unsigned long lastPingMs = 0;
unsigned long pingStartedUs = 0;
unsigned long echoStartedUs = 0;
unsigned long connectCount = 0;
unsigned long disconnectCount = 0;
unsigned long recentDistanceMm[3] = {0, 0, 0};
byte nextDistanceSlot = 0;
byte consecutiveMisses = 0;
bool haveDistanceHistory = false;

void onConnect(BLEDevice central) {
  connectCount++;
  if (Serial) {
    Serial.print("BLE connected: ");
    Serial.println(central.address());
  }
}

void onDisconnect(BLEDevice central) {
  disconnectCount++;
  if (Serial) {
    Serial.print("BLE disconnected: ");
    Serial.println(central.address());
  }
}

void report(const char* value) {
  if (Serial) Serial.println(value);
  readings.writeValue(value);
}

void writeU16(uint8_t* bytes, uint8_t offset, uint16_t value) {
  bytes[offset] = value & 0xff;
  bytes[offset + 1] = (value >> 8) & 0xff;
}

void writeU32(uint8_t* bytes, uint8_t offset, uint32_t value) {
  for (uint8_t i = 0; i < 4; i++) {
    bytes[offset + i] = (value >> (8 * i)) & 0xff;
  }
}

void writeU64(uint8_t* bytes, uint8_t offset, uint64_t value) {
  for (uint8_t i = 0; i < 8; i++) {
    bytes[offset + i] = (value >> (8 * i)) & 0xff;
  }
}

uint64_t readHardwareId() {
  return (static_cast<uint64_t>(NRF_FICR->DEVICEID[1]) << 32) |
         NRF_FICR->DEVICEID[0];
}

bool makeBootToken() {
  NRF_RNG->EVENTS_VALRDY = 0;
  NRF_RNG->CONFIG = 1;  // Enable the peripheral's bias correction.
  NRF_RNG->TASKS_START = 1;

  uint32_t startedMs = millis();
  for (uint8_t i = 0; i < 8; i++) {
    while (NRF_RNG->EVENTS_VALRDY == 0) {
      if (millis() - startedMs >= 1000) {
        NRF_RNG->TASKS_STOP = 1;
        return false;
      }
    }
    bootToken |= static_cast<uint64_t>(NRF_RNG->VALUE) << (8 * i);
    NRF_RNG->EVENTS_VALRDY = 0;
  }

  NRF_RNG->TASKS_STOP = 1;
  return true;
}

void publishRunInfo() {
  uint8_t packet[20] = {protocolVersion, firmwareMajor, firmwareMinor, filterVersion};
  writeU64(packet, 4, readHardwareId());
  writeU64(packet, 12, bootToken);
  runInfo.writeValue(packet, sizeof(packet));
}

void printId(const char* label, uint64_t value) {
  char hex[17];
  snprintf(hex, sizeof(hex), "%08lx%08lx",
           static_cast<unsigned long>(value >> 32),
           static_cast<unsigned long>(value & 0xffffffff));
  Serial.print(label);
  Serial.println(hex);
}

void publishSample(SampleStatus status, uint16_t rawMm, uint16_t filteredMm, bool held) {
  uint8_t packet[16] = {protocolVersion, static_cast<uint8_t>(status)};
  writeU32(packet, 2, nextSampleSequence);
  writeU32(packet, 6, pingStartedMs);
  writeU16(packet, 10, rawMm);
  writeU16(packet, 12, filteredMm);
  packet[14] = held ? 1 : 0;
  samples.writeValue(packet, sizeof(packet));

  if (Serial) {
    Serial.print("sample,");
    Serial.print(nextSampleSequence);
    Serial.print(',');
    Serial.print(pingStartedMs);
    Serial.print(',');
    Serial.print(static_cast<unsigned int>(status));
    Serial.print(',');
    if (rawMm != missingDistanceMm) Serial.print(rawMm);
    Serial.print(',');
    if (filteredMm != missingDistanceMm) Serial.print(filteredMm);
    Serial.print(',');
    Serial.println(held ? 1 : 0);
  }
  nextSampleSequence++;
}

unsigned long medianOfThree(unsigned long a, unsigned long b, unsigned long c) {
  if (a > b) { unsigned long tmp = a; a = b; b = tmp; }
  if (b > c) { unsigned long tmp = b; b = c; c = tmp; }
  if (a > b) b = a;
  return b;
}

void reportDistance(unsigned long rawMm) {
  if (Serial) {
    Serial.print("raw distance ");
    Serial.print(rawMm);
    Serial.println(" mm");
  }
  if (!haveDistanceHistory) {
    for (byte i = 0; i < 3; i++) recentDistanceMm[i] = rawMm;
    haveDistanceHistory = true;
    nextDistanceSlot = 0;
  } else {
    recentDistanceMm[nextDistanceSlot] = rawMm;
    nextDistanceSlot = (nextDistanceSlot + 1) % 3;
  }
  consecutiveMisses = 0;
  unsigned long stableMm = medianOfThree(recentDistanceMm[0], recentDistanceMm[1], recentDistanceMm[2]);
  char message[32];
  snprintf(message, sizeof(message), "distance %lu mm", stableMm);
  report(message);
  publishSample(SampleValid, static_cast<uint16_t>(rawMm),
                static_cast<uint16_t>(stableMm), false);
}

void reportMiss(const char* reason, SampleStatus status) {
  if (Serial) {
    Serial.print("raw ");
    Serial.println(reason);
  }
  if (consecutiveMisses < 2) consecutiveMisses++;
  uint16_t filteredMm = missingDistanceMm;
  bool held = false;
  if (consecutiveMisses == 1 && haveDistanceHistory) {
    filteredMm = static_cast<uint16_t>(
        medianOfThree(recentDistanceMm[0], recentDistanceMm[1], recentDistanceMm[2]));
    held = true;
  }
  if (consecutiveMisses >= 2) {
    haveDistanceHistory = false;
    report(reason);
  }
  publishSample(status, missingDistanceMm, filteredMm, held);
}

void pollSonar() {
  unsigned long nowUs = micros();
  if (sonarState == SonarIdle) {
    unsigned long nowMs = millis();
    if (nowMs - lastPingMs < 500) return;
    lastPingMs = nowMs;
    pingStartedMs = nowMs;
    digitalWrite(LED_BUILTIN, !digitalRead(LED_BUILTIN));
    digitalWrite(triggerPin, LOW); delayMicroseconds(2);
    digitalWrite(triggerPin, HIGH); delayMicroseconds(10);
    digitalWrite(triggerPin, LOW);
    pingStartedUs = micros();
    sonarState = SonarWaitRise;
    return;
  }

  if (nowUs - pingStartedUs >= 12000) {
    sonarState = SonarIdle;
    reportMiss("no echo", SampleNoEcho);
    return;
  }

  int echoAdc = analogRead(echoPin);
  echoAdcSamples++;
  if (echoAdc > echoAdcPeak) echoAdcPeak = echoAdc;
  bool echoHigh = echoAdc > echoAdcThreshold;
  if (echoHigh) echoAdcHighSamples++;
  if (sonarState == SonarWaitRise && echoHigh) {
    echoStartedUs = nowUs;
    sonarState = SonarWaitFall;
  } else if (sonarState == SonarWaitFall && !echoHigh) {
    // Use the same timestamp used for the timeout check. A radio interrupt
    // between checking the pin and another micros() call could otherwise
    // make a stale/late edge look like an out-of-range distance.
    unsigned long echoUs = nowUs - echoStartedUs;
    sonarState = SonarIdle;
    // 20 mm is below the specified minimum of common HC-SR04 variants.
    // A shorter pulse is usually a wiring edge or electrical noise.
    if (echoUs < 116) {
      reportMiss("invalid echo", SampleInvalidEcho);
      return;
    }
    reportDistance(echoUs * 10 / 58);
  }
}

void setup() {
  Serial.begin(115200);
  if (!makeBootToken()) {
    while (true) { Serial.println("Boot RNG failed"); delay(1000); }
  }
  analogReadResolution(10);
  pinMode(triggerPin, OUTPUT);
  // Keep the ADC input high impedance; the external divider sets its voltage.
  pinMode(echoPin, INPUT);
  pinMode(LED_BUILTIN, OUTPUT);
  if (!BLE.begin()) {
    while (true) { Serial.println("BLE init failed"); delay(1000); }
  }
  // Put the name in the primary packet so scanners can show it even if they
  // miss the separate scan response. A 128-bit UUID will not fit beside it.
  BLEAdvertisingData advertisingData;
  BLEAdvertisingData scanResponseData;
  if (!advertisingData.setLocalName("FitnessBench") ||
      !scanResponseData.setAdvertisedService(bench)) {
    while (true) { Serial.println("BLE advertising data failed"); delay(1000); }
  }
  BLE.setAdvertisingData(advertisingData);
  BLE.setScanResponseData(scanResponseData);
  BLE.setDeviceName("FitnessBench");
  bench.addCharacteristic(readings);
  bench.addCharacteristic(samples);
  bench.addCharacteristic(runInfo);
  BLE.addService(bench);
  publishRunInfo();
  BLE.setEventHandler(BLEConnected, onConnect);
  BLE.setEventHandler(BLEDisconnected, onDisconnect);
  if (!BLE.advertise()) {
    while (true) { Serial.println("BLE advertise failed"); delay(1000); }
  }
  Serial.print("BLE address: ");
  Serial.println(BLE.address());
  printId("Hardware ID: ", readHardwareId());
  printId("Boot token: ", bootToken);
  Serial.println("sample,sequence,uptime_ms,status,raw_mm,filtered_mm,held");
  Serial.println("ECHO input: A6 analog, threshold 512/1023");
  report("BLE ready");
}

void loop() {
  BLE.poll();
  int command = Serial.read();
  if (command == '?') {
    Serial.print("BLE address: ");
    Serial.println(BLE.address());
    Serial.print("BLE connected now: ");
    Serial.println(BLE.connected() ? "yes" : "no");
    Serial.print("Connection events: ");
    Serial.println(connectCount);
    Serial.print("Disconnection events: ");
    Serial.println(disconnectCount);
    printId("Hardware ID: ", readHardwareId());
    printId("Boot token: ", bootToken);
    Serial.println("sample,sequence,uptime_ms,status,raw_mm,filtered_mm,held");
  }
  pollSonar();
  static unsigned long lastAdcReportMs = 0;
  if (millis() - lastAdcReportMs >= 2000) {
    lastAdcReportMs = millis();
    if (Serial) {
      Serial.print("A6 peak=");
      Serial.print(echoAdcPeak);
      Serial.print(" high samples=");
      Serial.print(echoAdcHighSamples);
      Serial.print(" total samples=");
      Serial.println(echoAdcSamples);
    }
    echoAdcPeak = 0;
    echoAdcHighSamples = 0;
    echoAdcSamples = 0;
  }
}
