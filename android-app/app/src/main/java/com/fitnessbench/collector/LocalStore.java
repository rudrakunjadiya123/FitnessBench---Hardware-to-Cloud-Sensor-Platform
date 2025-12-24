package com.fitnessbench.collector;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteConstraintException;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;

import java.time.Instant;
import java.util.UUID;

/** Local evidence is committed before the service reports a saved reading. */
public final class LocalStore extends SQLiteOpenHelper {
    private static final String NAME = "fitnessbench.db";

    public LocalStore(Context context) { super(context, NAME, null, 1); }

    @Override public void onConfigure(SQLiteDatabase db) {
        db.setForeignKeyConstraintsEnabled(true);
    }

    @Override public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE sessions (id TEXT PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT, state TEXT NOT NULL)");
        db.execSQL("CREATE TABLE samples (hardware_id TEXT NOT NULL, boot_token TEXT NOT NULL, sequence INTEGER NOT NULL, session_id TEXT NOT NULL REFERENCES sessions(id), uptime_ms INTEGER NOT NULL, status TEXT NOT NULL, raw_mm INTEGER, filtered_mm INTEGER, held INTEGER NOT NULL, received_at TEXT NOT NULL, PRIMARY KEY(hardware_id, boot_token, sequence))");
        db.execSQL("CREATE INDEX samples_for_session ON samples(session_id, received_at)");
    }

    @Override public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {
        throw new IllegalStateException("A database migration is required before upgrading local evidence");
    }

    public synchronized String startSession() {
        String id = UUID.randomUUID().toString();
        ContentValues row = new ContentValues();
        row.put("id", id);
        row.put("started_at", Instant.now().toString());
        row.put("state", "collecting");
        getWritableDatabase().insertOrThrow("sessions", null, row);
        return id;
    }

    public synchronized void stopSession(String id, boolean interrupted) {
        ContentValues row = new ContentValues();
        row.put("ended_at", Instant.now().toString());
        row.put("state", interrupted ? "interrupted" : "stopped");
        getWritableDatabase().update("sessions", row, "id=? AND state='collecting'", new String[]{id});
    }

    public synchronized void interruptOpenSessions() {
        ContentValues row = new ContentValues();
        row.put("ended_at", Instant.now().toString());
        row.put("state", "interrupted");
        getWritableDatabase().update("sessions", row, "state='collecting'", null);
    }

    public synchronized boolean save(String sessionId, BleProtocol.RunInfo run, BleProtocol.Sample sample) {
        ContentValues row = new ContentValues();
        row.put("hardware_id", run.hardwareId());
        row.put("boot_token", run.bootToken());
        row.put("sequence", sample.sequence());
        row.put("session_id", sessionId);
        row.put("uptime_ms", sample.uptimeMs());
        row.put("status", sample.status());
        if (sample.rawMm() != null) row.put("raw_mm", sample.rawMm());
        if (sample.filteredMm() != null) row.put("filtered_mm", sample.filteredMm());
        row.put("held", sample.held() ? 1 : 0);
        row.put("received_at", Instant.now().toString());
        SQLiteDatabase db = getWritableDatabase();
        try {
            db.insertOrThrow("samples", null, row);
            return true;
        } catch (SQLiteConstraintException duplicate) {
            try (Cursor cursor = db.query("samples", new String[]{"session_id", "uptime_ms", "status", "raw_mm", "filtered_mm", "held"},
                    "hardware_id=? AND boot_token=? AND sequence=?",
                    new String[]{run.hardwareId(), run.bootToken(), Long.toString(sample.sequence())}, null, null, null)) {
                if (!cursor.moveToFirst()) throw duplicate;
                boolean same = cursor.getString(0).equals(sessionId) && cursor.getLong(1) == sample.uptimeMs()
                        && cursor.getString(2).equals(sample.status())
                        && nullableIntEquals(cursor, 3, sample.rawMm())
                        && nullableIntEquals(cursor, 4, sample.filteredMm())
                        && cursor.getInt(5) == (sample.held() ? 1 : 0);
                if (!same) throw new IllegalStateException("BLE sample identity has conflicting content", duplicate);
                return false;
            }
        }
    }

    private static boolean nullableIntEquals(Cursor cursor, int index, Integer expected) {
        return cursor.isNull(index) ? expected == null : expected != null && cursor.getInt(index) == expected;
    }

    public synchronized long countSamples() {
        try (Cursor cursor = getReadableDatabase().rawQuery("SELECT count(*) FROM samples", null)) {
            cursor.moveToFirst();
            return cursor.getLong(0);
        }
    }

    @Override public synchronized void close() {
        super.close();
    }
}
