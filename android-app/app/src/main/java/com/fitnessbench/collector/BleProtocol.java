package com.fitnessbench.collector;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;

/** Strict decoder for protocol/ble-v1.md. No Android dependencies. */
public final class BleProtocol {
    private BleProtocol() {}

    public record RunInfo(String firmwareVersion, int filterVersion, String hardwareId, String bootToken) {}
    public record Sample(long sequence, long uptimeMs, String status, Integer rawMm, Integer filteredMm, boolean held) {}

    private static String hex64(ByteBuffer packet) {
        long low = Integer.toUnsignedLong(packet.getInt());
        long high = Integer.toUnsignedLong(packet.getInt());
        return String.format("%08x%08x", high, low);
    }

    private static Integer distance(ByteBuffer packet) {
        int value = Short.toUnsignedInt(packet.getShort());
        return value == 0xffff ? null : value;
    }

    public static RunInfo runInfo(byte[] bytes) {
        if (bytes == null || bytes.length != 20) throw new IllegalArgumentException("Run packet length");
        ByteBuffer packet = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN);
        if (Byte.toUnsignedInt(packet.get()) != 1) throw new IllegalArgumentException("Run packet version");
        int major = Byte.toUnsignedInt(packet.get());
        int minor = Byte.toUnsignedInt(packet.get());
        int filter = Byte.toUnsignedInt(packet.get());
        return new RunInfo(major + "." + minor, filter, hex64(packet), hex64(packet));
    }

    public static Sample sample(byte[] bytes) {
        if (bytes == null || bytes.length != 16) throw new IllegalArgumentException("Sample packet length");
        ByteBuffer packet = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN);
        if (Byte.toUnsignedInt(packet.get()) != 1) throw new IllegalArgumentException("Sample packet version");
        int statusCode = Byte.toUnsignedInt(packet.get());
        long sequence = Integer.toUnsignedLong(packet.getInt());
        long uptime = Integer.toUnsignedLong(packet.getInt());
        Integer raw = distance(packet);
        Integer filtered = distance(packet);
        int flags = Byte.toUnsignedInt(packet.get());
        int reserved = Byte.toUnsignedInt(packet.get());
        if (statusCode > 2 || flags > 1 || reserved != 0) throw new IllegalArgumentException("Unknown status or flags");
        boolean held = flags == 1;
        if (statusCode == 0 ? raw == null || filtered == null || held : raw != null || (held ? filtered == null : filtered != null)) {
            throw new IllegalArgumentException("Contradictory sample fields");
        }
        String status = switch (statusCode) {
            case 0 -> "valid";
            case 1 -> "no_echo";
            default -> "invalid_echo";
        };
        return new Sample(sequence, uptime, status, raw, filtered, held);
    }
}
