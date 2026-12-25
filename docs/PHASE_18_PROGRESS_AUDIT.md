# Phase 18 — Latency & Cost Progress Audit

## Scope

Centralized latency budget evaluation (STT, LLM TTFT, TTS first audio, end-to-end, barge-in, telephony), optimization recommendations, deterministic per-call cost estimation, and duration/per-call/daily/monthly spend guards.

## Implemented and locally verified

- `src/aicaller/services/latency_cost.py`:
  - `CallLatencySample`, `LatencyViolation`, `LatencyEvaluation`, and `evaluate_latency_budgets()` comparing observed stage latencies directly against `TimeoutBudgets` and generating actionable optimization hints.
  - `CostRates`, `CallUsage`, `CallCostBreakdown`, and `calculate_call_cost()` computing telephony, STT, LLM input/output token, TTS character, and recording costs.
  - `BudgetConfig`, `BudgetDecision`, and `BudgetGuard` enforcing call-duration, per-call cost, daily budget, and monthly budget caps keyed by UTC date/month.
- `tests/test_latency_cost.py`: verifies budget violations/hints, cost math, duration/per-call/daily/monthly limits, day rollover, and validation guards.

## Local verification

- `pytest -q`: **361 passed**, 1 third-party Starlette/httpx deprecation warning (branch `feat/phases-18-20`, pending push/CI).
- `ruff check .`: **All checks passed!**

## Limits / remaining gates

- Real-call latency distributions and provider billing reconciliation remain pending live deployment.
- Phase 18 completion audit remains **PENDING** until push/CI and live-call measurements pass.
