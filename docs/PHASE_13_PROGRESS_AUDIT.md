# Phase 13 — Post-call AI Progress Audit

## Scope

Post-call transcript finalization, sanitized summary generation, intent and urgency evaluation, confirmation-gated action extraction, and strict Pydantic structured output validation.

## Implemented and locally verified

- `src/aicaller/services/post_call_ai.py`:
  - `PostCallAnalyzer.finalize_transcript` & `finalize_stored_transcript`: enforces strictly increasing sequence numbers, strips empty segments, applies `SensitiveDataPolicy` redaction before summarization, and flags caller prompt-injection attempts via `PromptInjectionGuard`.
  - `PostCallAnalysis` & `ExtractedAction`: strict frozen Pydantic models (`extra="forbid"`, bounded strings/lists, `[0.0, 1.0]` score ranges, `requires_confirmation=True` by default on extracted actions).
  - `validate_post_call_output`: validates both deterministic and pluggable `PostCallLLMProvider` outputs against the strict schema, raising `PostCallAIError` on violations.
  - `PostCallAnalyzer.analyze`: optionally transitions `CALL_ENDED -> POST_PROCESSING`, classifies intent/urgency/spam/human-request via `CallerClassifier`, generates a redacted summary, and extracts follow-up actions (`CALLBACK`, `SCHEDULE_MEETING`, `SEND_DETAILS`, `ESCALATE_HUMAN`, `BLOCK_REVIEW`) with due-date hints.
- `tests/test_post_call_ai.py`: covers urgent call finalization/redaction/actions/`POST_PROCESSING` transition, stored transcript injection flagging & spam review, strict schema rejection of invalid/extra fields, LLM validation gating, and empty/out-of-order transcripts.

## Local verification

- `pytest -q`: **335 passed**, 1 third-party Starlette/httpx deprecation warning (on branch `feat/phase13-post-call-ai`, pending push/CI).
- `ruff check .`: **All checks passed!**

## Limits / remaining gates

- Baseline summarization and action extraction are deterministic; live LLM-backed summarization (`PostCallLLMProvider`) remains pending provider credentials and prompt evaluation.
- Phase 13 completion audit remains **PENDING** until push/CI and live LLM output evaluation pass.
