# Phase 14 — Notifications Progress Audit

## Scope

Android and FCM notification payload builders, fail-closed FCM/Telegram/SMS provider boundaries, user notification preferences (channel selection, spam suppression, quiet hours with urgent bypass, redaction), fan-out isolation, and bounded retry failure handling.

## Implemented and locally verified

- `src/aicaller/services/notifications.py`:
  - `build_android_notification`: urgency-aware channel routing (`aicaller_urgent` vs `aicaller_calls`), priority, deep link (`aicaller://calls/{call_id}`), and sanitized data map.
  - `build_fcm_message`: FCM HTTP v1-compatible envelope requiring non-empty `device_token`.
  - Fail-closed adapters: `FCMNotificationAdapter`, `TelegramNotificationAdapter`, and `SMSNotificationAdapter` raise `NotificationProviderNotConfigured` until provider credentials/transport are configured.
  - `NotificationPreferences`: controls enabled channels, `notify_on_spam=False` default, quiet hours (supporting midnight wrap-around) with `allow_urgent_during_quiet_hours=True`, `max_retries_per_channel`, and `redact_sensitive_content=True`.
  - `NotificationDispatcher`: applies `SensitiveDataPolicy` redaction before dispatch, suppresses spam/quiet-hour notifications per preferences, retries transient failures within budget, isolates failures across channels, and records only sanitized error class names.
- `tests/test_notifications.py`: covers Android/FCM builders, fail-closed adapters, spam/quiet-hours/urgent-bypass rules, redaction, bounded retries, channel isolation, error redaction, and validation guards.

## Local verification

- `pytest -q`: **340 passed**, 1 third-party Starlette/httpx deprecation warning (on branch `feat/phase14-notifications`, pending push/CI).
- `ruff check .`: **All checks passed!**

## Limits / remaining gates

- Live Firebase/FCM, Telegram Bot API, and SMS provider HTTP transports require real credentials and device/chat verification.
- Phase 14 completion audit remains **PENDING** until push/CI and live provider delivery tests pass.
