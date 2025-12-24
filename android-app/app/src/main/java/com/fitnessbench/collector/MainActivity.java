package com.fitnessbench.collector;

import android.app.Activity;
import android.Manifest;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

public final class MainActivity extends Activity {
    private static final int NEARBY_PERMISSION_REQUEST = 1;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private TextView status;
    private TextView count;
    private LocalStore store;
    private final Runnable refresh = new Runnable() {
        @Override public void run() {
            status.setText(getSharedPreferences("collector-state", MODE_PRIVATE).getString("message", "Ready to collect."));
            count.setText("Readings saved on this phone: " + store.countSamples());
            handler.postDelayed(this, 1000);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        store = new LocalStore(this);
        LinearLayout screen = new LinearLayout(this);
        screen.setOrientation(LinearLayout.VERTICAL);
        screen.setPadding(32, 48, 32, 32);
        TextView title = new TextView(this);
        title.setText("FitnessBench");
        title.setTextSize(26);
        screen.addView(title);
        TextView help = new TextView(this);
        help.setText("Start while this app is open. A visible collection notification keeps the BLE listener active when the screen locks. Stop when the set ends.");
        help.setPadding(0, 18, 0, 18);
        screen.addView(help);
        status = new TextView(this);
        status.setTextSize(18);
        screen.addView(status);
        count = new TextView(this);
        count.setPadding(0, 18, 0, 18);
        screen.addView(count);
        Button start = new Button(this);
        start.setText("Start collection");
        start.setOnClickListener(view -> requestNearbyThenStart());
        screen.addView(start);
        Button stop = new Button(this);
        stop.setText("Stop collection");
        stop.setOnClickListener(view -> startService(new Intent(this, CollectionService.class).setAction(CollectionService.ACTION_STOP)));
        screen.addView(stop);
        setContentView(screen);
    }

    private void requestNearbyThenStart() {
        if (checkSelfPermission(Manifest.permission.BLUETOOTH_SCAN) != PackageManager.PERMISSION_GRANTED ||
                checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT}, NEARBY_PERMISSION_REQUEST);
            return;
        }
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 2);
        }
        startForegroundService(new Intent(this, CollectionService.class).setAction(CollectionService.ACTION_START));
    }

    @Override public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(requestCode, permissions, results);
        if (requestCode == NEARBY_PERMISSION_REQUEST && results.length == 2 &&
                results[0] == PackageManager.PERMISSION_GRANTED && results[1] == PackageManager.PERMISSION_GRANTED) {
            requestNearbyThenStart();
        } else if (requestCode == NEARBY_PERMISSION_REQUEST) {
            status.setText("Nearby devices permission is required to collect readings.");
        }
    }

    @Override protected void onResume() {
        super.onResume();
        handler.post(refresh);
    }

    @Override protected void onPause() {
        handler.removeCallbacks(refresh);
        super.onPause();
    }

    @Override protected void onDestroy() {
        store.close();
        super.onDestroy();
    }
}
