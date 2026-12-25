# Aicaller Test App (Android)

Native Kotlin/Android companion testing app (`com.aicaller.testapp`) built and published as an installable debug APK artifact by GitHub Actions (`.github/workflows/android-apk.yml`).

## What's included

- **Backend Connection Checks:** tests `GET /api/health`, `GET /api/ready`, and `GET /api/dashboard/calls` (with optional in-memory Bearer token). Debug builds allow `http://10.0.2.2:8000` for Android Emulator testing; release builds enforce HTTPS-only (`usesCleartextTraffic="false"`).
- **Offline Call Simulator (`AicallerTestEngine.kt`):** mirrors deterministic `+91`/E.164 normalization, English/Hindi/Devanagari word-boundary intent classification, IVR/DTMF/voicemail detection, prompt-injection detection, and sensitive-data redaction (OTP/CVV/PIN/Aadhaar/PAN/card).
- **Phase 6 Takeover Simulator:** steps through `AI_CALL -> TAKEOVER_REQUESTED -> Human Leg Active -> Confirm Bridge -> HUMAN_CALL`, plus timeout rollback/failure and reset.

## Download the APK Artifact

1. Open the **Actions** tab → **Build Android Test App APK** workflow on GitHub.
2. Select a passing run and download **`aicaller-test-app-debug`** under **Artifacts**.
3. Unzip and install `app-debug.apk` on an Android 8.0+ (API 26+) device or emulator.
