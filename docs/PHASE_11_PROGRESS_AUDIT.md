# Phase 11 — Security & Privacy Progress Audit

## Scope

Transport security guards, secret isolation/redaction, short-lived HMAC session tokens with RBAC and device revocation, fail-closed encryption-at-rest boundary, signed HTTPS audio URLs, prompt-injection defenses, sensitive-data policy (including India Aadhaar/PAN/UPI PIN), retention controls, and fail-closed dashboard auth wiring.

## Implemented and locally verified

- `src/aicaller/security/controls.py`:
  - `require_https_url` & `require_wss_url` (rejects plaintext HTTP/WS unless `allow_localhost=True`).
  - `SecretBox` (masks raw values in `repr`/`str`) and `redact_secrets` (Bearer/Basic headers, `sk-...` keys, query params, explicit extra secrets).
  - `Role` (`VIEWER`, `OPERATOR`, `ADMIN`), `has_permission`, `OperatorSession.require`, and `SessionTokenService` (compact HMAC-SHA256 bearer tokens with `sub`, `role`, `dev`, `iat`, `exp`, `jti`, constant-time signature check, TTL cap, token revocation, and device revocation).
  - `AtRestCipher` protocol and `FailClosedCipher` (refuses plaintext fallback until KMS/envelope encryption is configured).
  - `SignedAudioURLService`: short-lived HMAC-signed HTTPS URLs bound to `recording_id` and expiration.
- `src/aicaller/security/policy.py`:
  - `PromptInjectionGuard`: English/Hindi injection pattern detection and `<caller_transcript>` untrusted wrapping with control-char and delimiter neutralization.
  - `SensitiveDataPolicy`: detects/redacts card numbers, Aadhaar, PAN, OTP, CVV, and PIN disclosures, and flags disallowed credential-collection requests.
  - `RetentionPolicy`: versioned audio/transcript/metadata retention cutoffs and expiry checks.
- `src/aicaller/config.py` & `src/aicaller/api/routes/dashboard.py`: added `dashboard_auth_secret`; enforces bearer auth + RBAC on all `/api/dashboard/*` REST and WS endpoints when `dashboard_auth_secret` is set or `app_env == "production"` (fails closed with `401`/`403`/WS `1008`).
- `tests/test_security_privacy.py`: covers every security/privacy boundary above.

## Local verification

- `pytest -q`: **326 passed**, 1 third-party Starlette/httpx deprecation warning (on branch `feat/phase11-security-privacy`, pending push/CI).
- `ruff check .`: **All checks passed!**

## Limits / remaining gates

- TLS termination, KMS/envelope encryption adapter, external secret manager, and persistent revocation store (e.g., Redis) remain pending deployment infrastructure.
- Browser dashboard login UI for pasting/acquiring bearer tokens remains pending before production rollout.
- Phase 11 completion audit remains **PENDING** until push/CI, infrastructure KMS/TLS, and security penetration/deployment checks pass.
