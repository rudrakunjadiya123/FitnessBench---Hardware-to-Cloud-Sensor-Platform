package com.fitnessbench.collector;

import java.util.HexFormat;

public final class BleProtocolTest {
    private static byte[] hex(String value) { return HexFormat.of().parseHex(value.replace(" ", "")); }
    private static void check(boolean condition) { if (!condition) throw new AssertionError(); }

    public static void main(String[] args) {
        BleProtocol.RunInfo run = BleProtocol.runInfo(hex("01 01 01 01 88 77 66 55 44 33 22 11 ef cd ab 89 67 45 23 01"));
        check(run.firmwareVersion().equals("1.1"));
        check(run.hardwareId().equals("1122334455667788"));
        check(run.bootToken().equals("0123456789abcdef"));

        BleProtocol.Sample valid = BleProtocol.sample(hex("01 00 2a 00 00 00 dc 05 00 00 c8 01 c6 01 00 00"));
        check(valid.sequence() == 42 && valid.uptimeMs() == 1500);
        check(valid.rawMm() == 456 && valid.filteredMm() == 454 && !valid.held());

        BleProtocol.Sample missed = BleProtocol.sample(hex("01 01 2b 00 00 00 d0 07 00 00 ff ff c6 01 01 00"));
        check(missed.sequence() == 43 && missed.rawMm() == null && missed.filteredMm() == 454 && missed.held());
        byte[] corrupt = hex("01 00 2a 00 00 00 dc 05 00 00 c8 01 c6 01 00 01");
        try { BleProtocol.sample(corrupt); throw new AssertionError("Reserved byte accepted"); }
        catch (IllegalArgumentException expected) { /* rejected */ }
        System.out.println("BLE protocol examples passed");
    }
}
