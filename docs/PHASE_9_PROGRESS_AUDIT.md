# Phase 9 — Identity & Memory Progress Audit

## Scope

Deterministic contact resolution, local-only contact privacy boundary, known/unknown/anonymous caller classification, short-term per-call memory with TTL expiry, and bounded caller history with previous intent and interaction metadata.

## Implemented and locally verified

- `src/aicaller/services/identity_memory.py`:
  - `normalize_phone_number()`: canonical E.164 normalization (strips spaces/punctuation, prefixes bare 10-digit numbers with `+91` by default).
  - `ContactRecord` & `LocalContactBook`: local-only contact store with `export_external(strict=...)` refusing to expose `display_name`, `phone_number`, or `tags` unless `allow_external_export=True`.
  - `CallerIdentityStatus` (`KNOWN`, `UNKNOWN`, `ANONYMOUS`) & `CallerIdentityResolver`: resolves normalized caller identity together with VIP status, previous intent, interaction count, and latest interaction metadata.
  - `ShortTermMemoryStore` & `MemoryEntry`: bounded per-call memory (`max_entries_per_call=20`) with explicit TTL expiry (`ttl_seconds=3600.0`), automatic expiry pruning on read/write, `purge_expired()`, and `clear_call()`.
  - `CallerHistoryStore` & `CallerInteractionMetadata`: bounded per-caller history (`max_per_caller=10`, `retention_days=30`), newest-first retrieval, `previous_intent()`, `last_interaction()`, retention pruning, and `delete_caller()`.
- `tests/test_identity_memory.py`: covers E.164/India normalization, local contact privacy boundary, known/unknown/anonymous/malformed resolution, history retention/deletion, TTL memory bounds/expiry/clear, and validation guards.

## Local verification

- `pytest -q`: **304 passed**, 1 third-party Starlette/httpx deprecation warning (on branch `feat/phase9-identity-memory`, pending push/CI).
- `ruff check .`: **All checks passed!**

## Limits / remaining gates

- Persistent PostgreSQL backing for contacts/caller history (with encryption at rest and deletion audit trails) remains pending Phase 11/12.
- Live AgentStream/dashboard wiring to populate `ResolvedCaller` labels and post-call history records remains pending.
- Phase 9 completion audit remains **PENDING** until push/CI and persistence/security wiring pass.
