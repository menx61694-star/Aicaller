# Phase 7 — Whisper / Coach Progress Audit

## Scope

Deterministic, provider-neutral Whisper/Coach controller with strict human-only private channel isolation, listen-only monitoring, human-to-caller mute gating, caller-to-human audio forwarding, validated/redacted AI coaching suggestions, and privacy cleanup.

## Implemented and locally verified

- `src/aicaller/services/whisper_coach.py`:
  - `CoachMode` (`OFF`, `LISTEN_ONLY`, `WHISPER`).
  - `CoachPrivacyPolicy`: enforces `allow_coach_audio_to_caller=False`, bounded suggestion history (`max_suggestions`), length limits (`max_suggestion_chars`), opt-in retention (`allow_suggestion_retention=False`), and numeric redaction (`redact_sensitive_digits=True`).
  - `CallerAudioRouting`: guarantees `coach_to_caller_enabled` can never be `True`.
  - `CoachChannelMessage`: enforces `audience == "human_only"`.
  - `WhisperCoachSession`:
    - `enter_listen_only()`: forwards caller audio to the human, forces `human_to_caller_muted=True`, blocks unmuting and coach suggestions.
    - `enter_whisper()`: activates private human-only coaching channel while keeping human mic muted by default; unmuting requires `WHISPER` mode and `HUMAN_CALL` state.
    - `route_caller_audio(frame)`: validates `stream_sid` match and forwards only when enabled.
    - `push_suggestion(text)`: validates with `ResponseValidator`, redacts sensitive digit runs (OTPs, phone/card/account numbers), bounds stored history, and emits sanitized events without raw suggestion text.
    - `route_coach_to_caller(message)`: always raises `WhisperCoachPrivacyError`.
    - `stop()`: disables forwarding, re-mutes human mic, and clears suggestions unless retention is explicitly opted in.
- `tests/test_whisper_coach.py`: covers listen-only mode, private coach channel isolation, redaction, unmute gating, cross-stream rejection, invalid policy rejection, validation/bounds, retention opt-in/default clear, and inactive call states.

## Local verification

- `pytest -q`: **291 passed**, 1 third-party Starlette/httpx deprecation warning (on branch `feat/phase7-whisper-coach`, pending push/CI).
- `ruff check .`: **All checks passed!**

## Limits / remaining gates

- Live two-way telephony media mixing/isolation for listen-only and private whisper audio remains unverified without a deployed provider bridge.
- AI suggestion generation is not yet wired to a live LLM coaching prompt stream.
- Phase 7 completion audit remains **PENDING** until push/CI and live telephony isolation verification pass.
