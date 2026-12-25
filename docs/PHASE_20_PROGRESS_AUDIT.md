# Phase 20 — Beta / Production Progress Audit

## Scope

Deterministic beta allowlist gating (one-number / one-user beta), fail-closed production readiness evaluation, beta/production rollout runbook, and full roadmap status audit.

## Implemented and locally verified

- `src/aicaller/services/release_readiness.py`:
  - `BetaScopeConfig`: normalizes allowed phone numbers (India `+91` / E.164), tracks `is_one_number_beta` and `is_one_user_beta`, and enforces strict allowlist checks.
  - `evaluate_production_readiness()`: evaluates credentials, `dashboard_auth_secret`, `database_url`, TLS/WSS verification, Exotel bridge verification, OpenAI handshake verification, encryption-at-rest, monitoring exporter, and beta scope—strictly failing closed whenever any gate is missing.
- `tests/test_release_readiness.py`: covers one-number/one-user beta allowlist, fail-closed missing gates, beta-ready vs production-ready separation.
- `docs/BETA_PRODUCTION_RUNBOOK.md`: rollout, monitoring, rollback, and sign-off procedure.
- `docs/FULL_ROADMAP_STATUS.md`: honest Phase 0–20 summary.

## Local verification

- `pytest -q`: **361 passed**, 1 third-party Starlette/httpx deprecation warning (branch `feat/phases-18-20`, pending push/CI).
- `ruff check .`: **All checks passed!**

## Limits / remaining gates

- **One-number beta, one-user beta, real-call validation, production monitoring, and release are NOT signed off yet** — they require real Exotel/OpenAI/Firebase/S3/KMS credentials, public TLS/WSS deployment, and pushing the branch stack through GitHub Actions CI.
