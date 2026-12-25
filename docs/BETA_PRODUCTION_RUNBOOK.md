# Beta & Production Rollout Runbook

This runbook governs the Phase 20 transition from locally verified deterministic code to a live one-number beta, one-user beta, and eventual production release.

## Pre-flight gate

Run `evaluate_production_readiness(settings, beta_scope=..., ...)` and confirm zero blockers for the target stage:

- **One-number / one-user beta requires:**
  - `EXOTEL_API_KEY`, `EXOTEL_API_TOKEN`, `OPENAI_API_KEY`, `DASHBOARD_AUTH_SECRET` configured in a secret manager.
  - Public HTTPS/WSS endpoint with valid TLS certificate and Exotel IP/auth allowlisting.
  - `scripts/openai_realtime_smoke.py` passing against a real key (via `.github/workflows/phase5-provider-smoke.yml`).
  - `BetaScopeConfig(allowed_numbers={test_number}, allowed_operators={owner_id})` enabled.
  - `APP_ENV=production` so dashboard authentication fails closed.
- **Production additionally requires:**
  - PostgreSQL (`DATABASE_URL`) with Alembic migrations applied (`alembic upgrade head`).
  - Verified account-specific Exotel human ring/bridge/transfer flow.
  - KMS/envelope encryption adapter replacing `FailClosedCipher` for S3-compatible storage.
  - Live metrics/error/latency exporter and alert routing configured.

## Real-call validation checklist

1. Routine call: AI answers within `ai_answer_timeout_seconds`, classifies `ROUTINE`, no human escalation.
2. Urgent/human-request call: final transcript triggers escalation; domain state advances only after provider acceptance.
3. Barge-in & repeated interruptions: TTS stops, outbound queue flushes, generation cap holds cleanly.
4. Whisper/Coach isolation: private suggestions never reach the caller leg; mic stays muted in `LISTEN_ONLY` and during `AI_CALL`.
5. Disconnect/hangup during ringing, `AI_CALL`, `TAKEOVER_REQUESTED`, and `HUMAN_CALL`: call terminates cleanly to `CALL_ENDED` and OpenAI WebSocket closes.
6. Latency & cost check: evaluate observed metrics via `evaluate_latency_budgets()` and `BudgetGuard`.

## Rollback

1. Disable new call routing or fall back to direct human forwarding in Exotel.
2. Revoke compromised operator devices/tokens via `SessionTokenService.revoke_device()` / `revoke_token()`.
3. Keep `ExotelAdapter` and `FailClosedCipher` fail-closed until root cause is resolved and regression tests pass.

## Sign-off record

- Push branch stack & green GitHub Actions CI: **PENDING**
- One-number beta: **PENDING**
- One-user beta: **PENDING**
- Real-call validation: **PENDING**
- Production monitoring: **PENDING**
- Release: **PENDING**
