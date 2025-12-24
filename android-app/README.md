# Native Android collector

This is the Android-first replacement for foreground PWA collection. It targets Android 12 and newer. A user-started `connectedDevice` foreground service scans for the Nano, reads its run identity, subscribes to BLE samples, and writes each accepted packet to local SQLite before the app reports it saved. A process restart marks any open local session interrupted. The screen shows saved-record count and service status.

This is an **unverified capture milestone, not a production app**. It has no account-scoped queue, Supabase sign-in, server upload, report screen, or deletion control. No phone/Nano lock-screen test has run. Do not distribute it until the gates in [PRODUCTION_READINESS.md](../PRODUCTION_READINESS.md) pass.

Build with Gradle 9.3.1 and Android Gradle plugin 9.1.1 against Android SDK 36. Configure `ANDROID_HOME` or `local.properties` locally; never commit local SDK paths or signing credentials. The Gradle APK build has not completed here because the plugin dependencies are not cached and the online fetch stalled. All Java sources compile directly against the installed Android 36 SDK. The standalone `tests/BleProtocolTest.java` passes against the documented packet examples.
