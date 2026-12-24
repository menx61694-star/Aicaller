# Phase 8 — Live Dashboard Progress Audit

## Scope

Operator live call console UI, REST/WebSocket backend, live state registry, and fail-closed call control integration with Phase 6/7 boundaries.

## Implemented and locally verified

- `src/aicaller/services/live_dashboard.py`: added `LiveCallRegistry` storing bounded `ActiveCallView` snapshots (caller identity, call state, connection status, live partial/final transcript history, intent/urgency/spam/human-request scores, coach mode/mute/suggestions, last error) with async WebSocket subscriber fan-out.
- `src/aicaller/api/routes/dashboard.py`:
  - `GET /dashboard` — serves the operator console HTML UI.
  - `GET /api/dashboard/calls` & `GET /api/dashboard/calls/{call_id}` — returns sanitized call snapshots (`404` when absent).
  - `POST /api/dashboard/calls/{call_id}/takeover` — deliberately fails closed (`503` when live Exotel bridge is not configured, `409` in invalid states) and records the error on the call view.
  - `POST /api/dashboard/calls/{call_id}/whisper` — enforces Phase 7 `WhisperCoachSession` mode and mic-mute invariants (`409` on disallowed unmute).
  - `POST /api/dashboard/calls/{call_id}/end` — transitions active calls to `CALL_ENDED`, stops coaching, disconnects status, and clears errors.
  - `WS /api/dashboard/ws` — pushes initial and live snapshots with clean task cancellation on disconnect.
- `src/aicaller/api/routes/exotel_stream.py`: publishes `START`, `AI_CALL`, routing evaluation signals, worker errors, and `CALL_ENDED`/disconnect updates to `live_dashboard_registry`.
- `src/aicaller/api/static/dashboard.html`: responsive light-mode operator console with active call queue, caller identity, live transcript stream, intent/urgency/spam/human-request meters, Takeover / Whisper (Off/Listen/Whisper + mic mute) / End Call controls, WS connection status indicator, dismissible error banner, private human-only coach panel, and safe DOM rendering (`createElement`/`textContent`, zero `innerHTML`).
- `tests/test_live_dashboard.py`: verifies HTML rendering, absence of `innerHTML`, bounded transcript/partial replacement, REST endpoints, fail-closed takeover (`503`/`409`/`404`), Whisper mute gating, end-call teardown, and WebSocket push updates.

## Local verification

- `pytest -q`: **298 passed**, 1 third-party Starlette/httpx deprecation warning (on branch `feat/phase8-live-dashboard`, pending push/CI).
- `ruff check .`: **All checks passed!**

## Limits / remaining gates

- Dashboard authentication/authorization (Phase 11) must be wired before exposing `/dashboard` or `/api/dashboard/*` publicly.
- Visual/interactive browser verification against a live AgentStream call remains pending.
- Live transcript emission from `consume_realtime_events` currently updates intent/urgency/spam signals and call state; forwarding raw final transcript strings to `live_dashboard_registry.record_transcript` awaits policy/retention alignment (Phase 11/12).
- Phase 8 completion audit remains **PENDING** until push/CI, auth, and live-call verification pass.
