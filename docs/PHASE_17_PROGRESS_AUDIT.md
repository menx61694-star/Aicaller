# Phase 17 — Observability Progress Audit

## Scope

Call correlation IDs, secret-redacted structured telemetry events/logs, in-memory counters/gauges/percentile latency metrics, takeover & failure metrics, sanitized error tracking, and monotonic latency tracing spans.

## Implemented and locally verified

- `src/aicaller/services/observability.py`:
  - `generate_correlation_id` & `CorrelationContext` linking logs, metrics, spans, and errors per call/stream.
  - `TelemetryEvent` & `sanitize_event_fields` (JSON serialization with `redact_secrets` applied to all string fields).
  - `MetricsRegistry`: counters, gauges, bounded percentile summaries (`min_ms`, `p50_ms`, `p95_ms`, `max_ms`), `record_takeover()`, and `record_failure()`.
  - `InMemoryErrorTracker` & `ErrorTracker` protocol capturing sanitized error classes without raw payloads.
  - `ObservabilityRecorder` & `LatencySpan` context manager (Python 3.11+ `typing.Self`) measuring stage durations with `time.perf_counter()` and auto-capturing exceptions.
- `tests/test_observability.py`: covers correlation IDs, JSON secret redaction, counters/gauges/percentiles, takeover/failure metrics, latency spans, sanitized error tracking, and validation guards.

## Local verification

- `pytest -q`: **351 passed**, 1 third-party Starlette/httpx deprecation warning (branch `feat/phases-15-17`, pending push/CI).
- `ruff check .`: **All checks passed!**

## Limits / remaining gates

- Exporting metrics/traces/errors to production collectors (Prometheus/OpenTelemetry/Sentry) remains pending deployment infrastructure.
- Phase 17 completion audit remains **PENDING** until push/CI and production telemetry sink wiring pass.
