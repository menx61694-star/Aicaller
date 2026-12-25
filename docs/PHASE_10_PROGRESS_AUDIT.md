# Phase 10 — IVR / Spam / Voicemail Progress Audit

## Scope

Deterministic Hindi/English detection for human, IVR, voicemail, and spam callers, validated DTMF tracking wired into AgentStream, and configurable per-kind handling actions.

## Implemented and locally verified

- `src/aicaller/ai/automated_caller.py`:
  - `CallerKind` (`HUMAN`, `IVR`, `VOICEMAIL`, `SPAM`, `UNKNOWN`) and `AutomatedCallerAction` (`CONTINUE_AI`, `LEAVE_MESSAGE`, `HANG_UP`, `SEND_DTMF`, `ESCALATE_HUMAN`, `SCREEN_SILENTLY`).
  - `AutomatedCallerPolicy`: configurable thresholds and actions per caller kind; defaults spam to `SCREEN_SILENTLY` (safe non-destructive default) and voicemail to `LEAVE_MESSAGE`.
  - `DTMFTracker`: validates digits against `0-9`, `*`, `#`, `A-D` and maintains a bounded sequence buffer per call stream.
  - `AutomatedCallerDetector`: detects voicemail and IVR prompts (English, Hindi transliteration, Devanagari) using ASCII word boundaries, incorporates DTMF signals, reuses `CallerClassifier` for spam detection while preserving urgency/human-request precedence, and sets `requires_confirmation=True` on spam `HANG_UP` below `0.95`.
- `src/aicaller/api/routes/exotel_stream.py`: initializes a per-call `DTMFTracker`, records validated DTMF digits, and rejects invalid DTMF digits with WebSocket close code `1003`.
- `tests/test_automated_caller.py`: tests voicemail, IVR, DTMF validation/tracking, spam vs urgency precedence, human/unknown classification, policy validation, and AgentStream invalid DTMF rejection.

## Local verification

- `pytest -q`: **317 passed**, 1 third-party Starlette/httpx deprecation warning (on branch `feat/phase10-ivr-spam-voicemail`, pending push/CI).
- `ruff check .`: **All checks passed!**

## Limits / remaining gates

- Live acoustic voicemail-beep/IVR audio detection and outbound provider DTMF sending remain unverified without a live telephony provider flow.
- Phrase-based detection is deterministic baseline logic, not a trained ML classifier.
- Phase 10 completion audit remains **PENDING** until push/CI and live-call verification pass.
