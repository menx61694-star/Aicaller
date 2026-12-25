# Phase 15 — Calendar / CRM Progress Audit

## Scope

Strict structured schemas, explicit user confirmation gating, RBAC permission boundaries, idempotency, target allowlists, and fail-closed Calendar/CRM provider adapters.

## Implemented and locally verified

- `src/aicaller/services/integrations.py`:
  - `CalendarEventAction`, `CRMNoteAction`, `ActionConfirmation`, `ExternalActionResult` (frozen Pydantic models, `extra="forbid"`, `requires_confirmation=True` by default, `ends_at > starts_at` guard).
  - `CalendarAdapter` & `CRMAdapter` protocols plus `FailClosedCalendarAdapter` and `FailClosedCRMAdapter` raising `ExternalProviderNotConfigured`.
  - `ExternalActionExecutor`: requires `calls:control`, enforces `allowed_targets`, requires matching approved confirmation, deduplicates repeated `action_id`s, and returns sanitized error class names on adapter failures.
- `tests/test_integrations.py`: verifies schema validation, RBAC denial, confirmation gating/mismatch, duplicate suppression, fail-closed adapters, and target allowlist enforcement.

## Local verification

- `pytest -q`: **351 passed**, 1 third-party Starlette/httpx deprecation warning (branch `feat/phases-15-17`, pending push/CI).
- `ruff check .`: **All checks passed!**

## Limits / remaining gates

- Live Google Calendar / CRM OAuth/API adapters require real credentials and user-approved test accounts.
- Phase 15 completion audit remains **PENDING** until push/CI and live integration tests pass.
