from datetime import UTC, datetime, timedelta

import pytest

from aicaller.config import TimeoutBudgets
from aicaller.services.latency_cost import (
    BudgetConfig,
    BudgetError,
    BudgetGuard,
    CallLatencySample,
    CallUsage,
    CostRates,
    calculate_call_cost,
    evaluate_latency_budgets,
)


def test_latency_budget_evaluation_flags_violations_and_hints() -> None:
    budgets = TimeoutBudgets()
    ok = evaluate_latency_budgets(
        CallLatencySample(
            stt_ms=900,
            llm_ttft_ms=650,
            tts_first_audio_ms=500,
            e2e_first_audio_ms=1600,
            barge_in_ms=180,
            telephony_ms=400,
        ),
        budgets,
    )
    assert ok.within_budget
    assert ok.violations == ()
    assert ok.slowest_stage == "e2e_first_audio_ms"

    slow = evaluate_latency_budgets(
        CallLatencySample(stt_ms=1800, barge_in_ms=320, llm_ttft_ms=500),
        budgets,
    )
    assert not slow.within_budget
    assert {v.metric for v in slow.violations} == {"stt_ms", "barge_in_ms"}
    assert len(slow.recommendations) == 2


def test_call_cost_calculation_and_budget_guard_limits() -> None:
    rates = CostRates(
        telephony_per_minute=0.02,
        stt_per_minute=0.01,
        llm_input_per_1k_tokens=0.002,
        llm_output_per_1k_tokens=0.01,
        tts_per_1k_chars=0.02,
        recording_per_minute=0.005,
    )
    cost = calculate_call_cost(
        CallUsage(
            duration_seconds=120.0,
            llm_input_tokens=1000,
            llm_output_tokens=500,
            tts_chars=500,
            recorded=True,
        ),
        rates,
    )
    # 2 min * (0.02+0.01+0.005) + (0.002+0.005) + 0.01 = 0.07 + 0.007 + 0.01 = 0.087
    assert cost.total_cost == pytest.approx(0.087)

    t0 = datetime(2026, 12, 25, 14, 0, tzinfo=UTC)
    guard = BudgetGuard(
        BudgetConfig(
            max_call_duration_seconds=300.0,
            max_per_call_cost=0.50,
            daily_budget=1.00,
            monthly_budget=1.20,
        )
    )
    assert guard.check_call_allowed(duration_seconds=120, estimated_cost=0.40, now=t0).allowed
    assert (
        guard.check_call_allowed(duration_seconds=301, estimated_cost=0.10, now=t0).reason
        == "duration_limit_exceeded"
    )
    assert (
        guard.check_call_allowed(duration_seconds=60, estimated_cost=0.60, now=t0).reason
        == "per_call_budget_exceeded"
    )

    guard.record_cost(0.80, now=t0)
    assert (
        guard.check_call_allowed(duration_seconds=60, estimated_cost=0.25, now=t0).reason
        == "daily_budget_exceeded"
    )
    # Next day resets daily spend but monthly spend still blocks 0.45.
    next_day = t0 + timedelta(days=1)
    assert (
        guard.check_call_allowed(duration_seconds=60, estimated_cost=0.45, now=next_day).reason
        == "monthly_budget_exceeded"
    )
    assert guard.check_call_allowed(duration_seconds=60, estimated_cost=0.35, now=next_day).allowed


def test_latency_and_budget_validation_guards() -> None:
    with pytest.raises(BudgetError):
        CallLatencySample(stt_ms=-1)
    with pytest.raises(BudgetError):
        CostRates(telephony_per_minute=-0.1)
    with pytest.raises(BudgetError):
        BudgetConfig(daily_budget=20.0, monthly_budget=10.0)
