package com.fitnessbench.collector;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCallback;
import android.bluetooth.BluetoothGattCharacteristic;
import android.bluetooth.BluetoothGattDescriptor;
import android.bluetooth.BluetoothGattService;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanFilter;
import android.bluetooth.le.ScanResult;
import android.bluetooth.le.ScanSettings;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.ParcelUuid;

import java.util.List;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicLong;

/** User-started foreground BLE collector. Every accepted notification reaches SQLite first. */
public final class CollectionService extends Service {
    public static final String ACTION_START = "com.fitnessbench.collector.START";
    public static final String ACTION_STOP = "com.fitnessbench.collector.STOP";
    private static final String CHANNEL = "fitnessbench-collection";
    private static final UUID SERVICE = UUID.fromString("fe630001-e986-4236-90dd-c1bc6a87c810");
    private static final UUID SAMPLE = UUID.fromString("fe630004-e986-4236-90dd-c1bc6a87c810");
    private static final UUID RUN = UUID.fromString("fe630005-e986-4236-90dd-c1bc6a87c810");
    private static final UUID CCCD = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb");

    private final Handler handler = new Handler(Looper.getMainLooper());
    private LocalStore store;
    private BluetoothLeScanner scanner;
    private BluetoothGatt gatt;
    private volatile BleProtocol.RunInfo runInfo;
    private volatile String sessionId;
    private volatile boolean active;
    private volatile boolean scanning;
    private final AtomicLong savedCount = new AtomicLong();

    @Override public void onCreate() {
        super.onCreate();
        store = new LocalStore(this);
        store.interruptOpenSessions();
        NotificationManager notifications = getSystemService(NotificationManager.class);
        notifications.createNotificationChannel(new NotificationChannel(CHANNEL, "FitnessBench collection", NotificationManager.IMPORTANCE_LOW));
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_STOP.equals(intent.getAction())) {
            if (active) end(false);
            else stopSelf();
            return START_NOT_STICKY;
        }
        if (intent == null || !ACTION_START.equals(intent.getAction())) return START_NOT_STICKY;
        if (active) return START_NOT_STICKY;
        startForeground(1, notification());
        if (checkSelfPermission(Manifest.permission.BLUETOOTH_SCAN) != PackageManager.PERMISSION_GRANTED ||
                checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
            state("Nearby devices permission is required.");
            stopSelf();
            return START_NOT_STICKY;
        }
        BluetoothAdapter adapter = getSystemService(BluetoothManager.class).getAdapter();
        if (adapter == null || !adapter.isEnabled()) {
            state("Turn on Bluetooth before starting.");
            stopSelf();
            return START_NOT_STICKY;
        }
        sessionId = store.startSession();
        active = true;
        savedCount.set(0);
        scan();
        return START_NOT_STICKY;
    }

    private Notification notification() {
        PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this, CHANNEL)
                .setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
                .setContentTitle("FitnessBench is collecting")
                .setContentText("Keep Bluetooth on. Tap to view the session.")
                .setOngoing(true)
                .setContentIntent(open)
                .build();
    }

    private void scan() {
        if (!active || scanning) return;
        if (checkSelfPermission(Manifest.permission.BLUETOOTH_SCAN) != PackageManager.PERMISSION_GRANTED) {
            state("Bluetooth scan permission was removed.");
            end(true);
            return;
        }
        BluetoothAdapter adapter = getSystemService(BluetoothManager.class).getAdapter();
        if (adapter == null || !adapter.isEnabled()) {
            state("Bluetooth is off; collection interrupted.");
            end(true);
            return;
        }
        scanner = adapter.getBluetoothLeScanner();
        if (scanner == null) {
            state("Bluetooth scanner unavailable.");
            end(true);
            return;
        }
        scanning = true;
        state("Looking for FitnessBench…");
        try {
            scanner.startScan(List.of(new ScanFilter.Builder().setServiceUuid(new ParcelUuid(SERVICE)).build()),
                    new ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build(), scanCallback);
        } catch (RuntimeException error) {
            scanning = false;
            state("BLE scan could not start: " + error.getMessage());
            end(true);
            return;
        }
        handler.postDelayed(() -> {
            if (active && scanning) {
                stopScan();
                state("Nano not found; retrying.");
                handler.postDelayed(this::scan, 3000);
            }
        }, 15000);
    }

    private final ScanCallback scanCallback = new ScanCallback() {
        @Override public void onScanResult(int callbackType, ScanResult result) {
            if (!active || !scanning) return;
            stopScan();
            connect(result.getDevice());
        }
        @Override public void onScanFailed(int errorCode) {
            scanning = false;
            state("BLE scan failed: " + errorCode);
            if (active) handler.postDelayed(CollectionService.this::scan, 3000);
        }
    };

    private void stopScan() {
        if (!scanning) return;
        scanning = false;
        if (scanner != null && checkSelfPermission(Manifest.permission.BLUETOOTH_SCAN) == PackageManager.PERMISSION_GRANTED) {
            scanner.stopScan(scanCallback);
        }
    }

    private void connect(BluetoothDevice device) {
        if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
            end(true);
            return;
        }
        state("Connecting to Nano…");
        gatt = device.connectGatt(this, false, gattCallback, BluetoothDevice.TRANSPORT_LE);
    }

    @SuppressWarnings("deprecation")
    private final BluetoothGattCallback gattCallback = new BluetoothGattCallback() {
        @Override public void onConnectionStateChange(BluetoothGatt connection, int status, int newState) {
            if (!active) return;
            if (newState == BluetoothProfile.STATE_CONNECTED && status == BluetoothGatt.GATT_SUCCESS) {
                state("Connected; reading device identity…");
                if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED) connection.discoverServices();
            } else {
                state("BLE disconnected; reconnecting.");
                runInfo = null;
                connection.close();
                if (gatt == connection) gatt = null;
                handler.postDelayed(CollectionService.this::scan, 1500);
            }
        }

        @Override public void onServicesDiscovered(BluetoothGatt connection, int status) {
            if (!active) return;
            BluetoothGattService service = connection.getService(SERVICE);
            BluetoothGattCharacteristic run = service == null ? null : service.getCharacteristic(RUN);
            if (status != BluetoothGatt.GATT_SUCCESS || run == null) {
                state("Nano BLE protocol unavailable.");
                end(true);
                return;
            }
            if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED ||
                    !connection.readCharacteristic(run)) {
                state("Could not read Nano identity.");
                end(true);
            }
        }

        @Override public void onCharacteristicRead(BluetoothGatt connection, BluetoothGattCharacteristic characteristic, int status) {
            if (!active || !RUN.equals(characteristic.getUuid())) return;
            try {
                if (status != BluetoothGatt.GATT_SUCCESS) throw new IllegalArgumentException("Run read failed");
                runInfo = BleProtocol.runInfo(characteristic.getValue());
                BluetoothGattCharacteristic sample = connection.getService(SERVICE).getCharacteristic(SAMPLE);
                BluetoothGattDescriptor descriptor = sample == null ? null : sample.getDescriptor(CCCD);
                if (descriptor == null) throw new IllegalArgumentException("Sample notification unavailable");
                if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) throw new SecurityException("Bluetooth permission removed");
                if (!connection.setCharacteristicNotification(sample, true)) throw new IllegalStateException("Cannot enable notifications");
                descriptor.setValue(BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE);
                if (!connection.writeDescriptor(descriptor)) throw new IllegalStateException("Cannot subscribe to samples");
            } catch (RuntimeException error) {
                state("BLE setup failed: " + error.getMessage());
                end(true);
            }
        }

        @Override public void onDescriptorWrite(BluetoothGatt connection, BluetoothGattDescriptor descriptor, int status) {
            if (active && CCCD.equals(descriptor.getUuid())) {
                if (status == BluetoothGatt.GATT_SUCCESS) state("Collecting from Nano; screen may lock.");
                else { state("BLE notifications unavailable."); end(true); }
            }
        }

        @Override public void onCharacteristicChanged(BluetoothGatt connection, BluetoothGattCharacteristic characteristic) {
            String currentSession = sessionId;
            BleProtocol.RunInfo currentRun = runInfo;
            if (!active || !SAMPLE.equals(characteristic.getUuid()) || currentRun == null || currentSession == null) return;
            try {
                BleProtocol.Sample sample = BleProtocol.sample(characteristic.getValue());
                if (store.save(currentSession, currentRun, sample)) {
                    state("Saved " + savedCount.incrementAndGet() + " readings; latest " + sample.status() + " #" + sample.sequence());
                }
            } catch (RuntimeException error) {
                state("Reading rejected: " + error.getMessage());
                end(true);
            }
        }
    };

    private void state(String message) {
        getSharedPreferences("collector-state", MODE_PRIVATE).edit().putString("message", message).apply();
    }

    private void end(boolean interrupted) {
        active = false;
        stopScan();
        if (gatt != null) {
            if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED) gatt.disconnect();
            gatt.close();
            gatt = null;
        }
        if (sessionId != null) {
            store.stopSession(sessionId, interrupted);
            sessionId = null;
        }
        state(interrupted ? "Collection interrupted; saved readings remain on this phone." : "Collection stopped; saved readings remain on this phone.");
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    @Override public void onDestroy() {
        if (active) end(true);
        store.close();
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }
}
