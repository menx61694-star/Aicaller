# Phase 12 — Recording & Transcript Progress Audit

## Scope

Consent-gated recording pipeline, fail-closed encrypted object-storage boundary, redacted transcript storage, call metadata records, retention expiry/purging, and RBAC-gated retrieval/deletion.

## Implemented and locally verified

- `src/aicaller/services/recording_transcript.py`:
  - `ObjectStorageBackend` protocol, `InMemoryObjectStorage`, and `EncryptedObjectStorage` (defaults to `FailClosedCipher`, blocks path traversal keys).
  - `RecordingPipeline`: requires explicit `consent_granted=True`, enforces `stream_sid` match and `max_bytes` cap, computes SHA-256 digest, writes encrypted payload via `EncryptedObjectStorage`, and clears raw in-memory chunks after finalization.
  - `StoredTranscript` & `TranscriptSegmentInput`: validates strictly increasing segment sequence and redacts sensitive disclosures (OTP/CVV/PIN/Aadhaar/PAN/card) via `SensitiveDataPolicy` by default.
  - `CallRecordMetadata`: stores direction, timestamps, duration, final `CallState`, `CallIntent`, outcome, and linked recording/transcript IDs.
  - `RecordingTranscriptService`: enforces RBAC permissions (`recordings:read` for decrypted audio, `calls:read` for transcripts/metadata, `admin:retention` for `purge_expired` and `delete_call_artifacts`), enforces `RetentionPolicy` expiry on reads, and deletes expired artifacts from storage.
- `tests/test_recording_transcript.py`: covers fail-closed encryption, key traversal guards, consent/bounds/stream checks, finalize buffer clearing, sensitive-data redaction, sequence validation, RBAC enforcement, retention expiry/purge, and right-to-be-forgotten deletion.

## Local verification

- `pytest -q`: **330 passed**, 1 third-party Starlette/httpx deprecation warning (on branch `feat/phase12-recording-transcript`, pending push/CI).
- `ruff check .`: **All checks passed!**

## Limits / remaining gates

- Real S3-compatible object-storage adapter and KMS/envelope encryption cipher remain pending deployment infrastructure.
- Durable PostgreSQL tables/migrations for transcripts and call metadata remain pending integration.
- Phase 12 completion audit remains **PENDING** until push/CI, S3/KMS wiring, and live storage verification pass.
