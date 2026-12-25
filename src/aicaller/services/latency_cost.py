from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from aicaller.config import TimeoutBudgets


class BudgetError(ValueError):
    """Raised when latency or cost budget configuration is invalid."""


@dataclass(frozen=True)
class CallLatencySample:
    """Observed stage latencies (ms) for one call or turn."""

    stt_ms: float | None = None
    llm_ttft_ms: float | None = None
    tts_first_audio_ms: float | None = None
    e2e_first_audio_ms: float | None = None
    barge_in_ms: float | None = None
    telephony_ms: float | None = None

    def __post_init__(self) -> None:
        for name, value in self._items():
            if value is not None and value < 0:
                raise BudgetError(f"{name} must be non-negative")

    def _items(self) -> tuple[tuple[str, float | None], ...]:
        return (
            ("stt_ms", self.stt_ms),
            ("llm_ttft_ms", self.llm_ttft_ms),
            ("tts_first_audio_ms", self.tts_first_audio_ms),
            ("e2e_first_audio_ms", self.e2e_first_audio_ms),
            ("barge_in_ms", self.barge_in_ms),
            ("telephony_ms", self.telephony_ms),
        )


@dataclass(frozen=True)
class LatencyViolation:
    metric: str
    observed_ms: float
    budget_ms: float


@dataclass(frozen=True)
class LatencyEvaluation:
    within_budget: bool
    violations: tuple[LatencyViolation, ...]
    slowest_stage: str | None
    recommendations: tuple[str, ...]


_STAGE_HINTS = {
    "stt_ms": "Check audio chunking, jitter depth, and streaming STT endpoint region.",
    "llm_ttft_ms": "Shorten prompt context or switch to a lower-latency model tier.",
    "tts_first_audio_ms": "Enable streaming TTS chunking or select a faster voice model.",
    "e2e_first_audio_ms": "Pipeline STT partials and LLM streaming to reduce serial waits.",
    "barge_in_ms": "Tighten VAD speech hysteresis and confirm immediate outbound queue flush.",
    "telephony_ms": "Inspect telephony POP routing and WebSocket keep-alive latency.",
}


def evaluate_latency_budgets(
    sample: CallLatencySample,
    budgets: TimeoutBudgets | None = None,
) -> LatencyEvaluation:
    """Compare observed call latencies against centralized TimeoutBudgets."""
    cfg = budgets or TimeoutBudgets()
    limits: dict[str, float] = {
        "stt_ms": cfg.stt_timeout_seconds * 1000.0,
        "llm_ttft_ms": cfg.llm_ttft_seconds * 1000.0,
        "tts_first_audio_ms": cfg.tts_first_audio_seconds * 1000.0,
        "e2e_first_audio_ms": cfg.e2e_response_seconds * 1000.0,
        "barge_in_ms": float(cfg.barge_in_ms),
        "telephony_ms": cfg.media_connect_seconds * 1000.0,
    }
    observed = {name: val for name, val in sample._items() if val is not None}
    violations = tuple(
        LatencyViolation(metric=name, observed_ms=val, budget_ms=limits[name])
        for name, val in observed.items()
        if val > limits[name]
    )
    slowest = max(observed, key=lambda name: observed[name]) if observed else None
    recommendations = tuple(_STAGE_HINTS[v.metric] for v in violations)
    return LatencyEvaluation(
        within_budget=not violations,
        violations=violations,
        slowest_stage=slowest,
        recommendations=recommendations,
    )


@dataclass(frozen=True)
class CostRates:
    """Unit cost rates for deterministic per-call cost estimation (currency-neutral)."""

    telephony_per_minute: float = 0.015
    stt_per_minute: float = 0.006
    llm_input_per_1k_tokens: float = 0.0025
    llm_output_per_1k_tokens: float = 0.010
    tts_per_1k_chars: float = 0.015
    recording_per_minute: float = 0.002

    def __post_init__(self) -> None:
        for name, value in (
            ("telephony_per_minute", self.telephony_per_minute),
            ("stt_per_minute", self.stt_per_minute),
            ("llm_input_per_1k_tokens", self.llm_input_per_1k_tokens),
            ("llm_output_per_1k_tokens", self.llm_output_per_1k_tokens),
            ("tts_per_1k_chars", self.tts_per_1k_chars),
            ("recording_per_minute", self.recording_per_minute),
        ):
            if value < 0:
                raise BudgetError(f"{name} must be non-negative")


@dataclass(frozen=True)
class CallUsage:
    duration_seconds: float
    llm_input_tokens: int = 0
    llm_output_tokens: int = 0
    tts_chars: int = 0
    recorded: bool = False

    def __post_init__(self) -> None:
        if self.duration_seconds < 0:
            raise BudgetError("duration_seconds must be non-negative")
        if self.llm_input_tokens < 0 or self.llm_output_tokens < 0 or self.tts_chars < 0:
            raise BudgetError("usage quantities must be non-negative")


@dataclass(frozen=True)
class CallCostBreakdown:
    telephony_cost: float
    stt_cost: float
    llm_cost: float
    tts_cost: float
    recording_cost: float
    total_cost: float


def calculate_call_cost(
    usage: CallUsage,
    rates: CostRates | None = None,
) -> CallCostBreakdown:
    rate = rates or CostRates()
    minutes = usage.duration_seconds / 60.0
    telephony = minutes * rate.telephony_per_minute
    stt = minutes * rate.stt_per_minute
    llm = (
        (usage.llm_input_tokens / 1000.0) * rate.llm_input_per_1k_tokens
        + (usage.llm_output_tokens / 1000.0) * rate.llm_output_per_1k_tokens
    )
    tts = (usage.tts_chars / 1000.0) * rate.tts_per_1k_chars
    recording = minutes * rate.recording_per_minute if usage.recorded else 0.0
    total = telephony + stt + llm + tts + recording
    return CallCostBreakdown(
        telephony_cost=round(telephony, 6),
        stt_cost=round(stt, 6),
        llm_cost=round(llm, 6),
        tts_cost=round(tts, 6),
        recording_cost=round(recording, 6),
        total_cost=round(total, 6),
    )


@dataclass(frozen=True)
class BudgetConfig:
    max_call_duration_seconds: float = 600.0
    max_per_call_cost: float = 1.0
    daily_budget: float = 25.0
    monthly_budget: float = 500.0

    def __post_init__(self) -> None:
        if self.max_call_duration_seconds <= 0:
            raise BudgetError("max_call_duration_seconds must be positive")
        if self.max_per_call_cost <= 0 or self.daily_budget <= 0 or self.monthly_budget <= 0:
            raise BudgetError("cost budgets must be positive")
        if self.daily_budget > self.monthly_budget:
            raise BudgetError("daily_budget cannot exceed monthly_budget")


@dataclass(frozen=True)
class BudgetDecision:
    allowed: bool
    reason: str
    daily_spend: float
    monthly_spend: float


class BudgetGuard:
    """Enforces call-duration, per-call, daily, and monthly spend limits."""

    def __init__(self, config: BudgetConfig | None = None) -> None:
        self.config = config or BudgetConfig()
        self._daily_spend: dict[str, float] = {}
        self._monthly_spend: dict[str, float] = {}

    @staticmethod
    def _keys(now: datetime) -> tuple[str, str]:
        utc = now.astimezone(UTC) if now.tzinfo is not None else now.replace(tzinfo=UTC)
        return utc.strftime("%Y-%m-%d"), utc.strftime("%Y-%m")

    def check_call_allowed(
        self,
        *,
        duration_seconds: float,
        estimated_cost: float,
        now: datetime | None = None,
    ) -> BudgetDecision:
        if duration_seconds < 0 or estimated_cost < 0:
            raise BudgetError("duration_seconds and estimated_cost must be non-negative")
        day_key, month_key = self._keys(now or datetime.now(UTC))
        daily = self._daily_spend.get(day_key, 0.0)
        monthly = self._monthly_spend.get(month_key, 0.0)

        if duration_seconds > self.config.max_call_duration_seconds:
            return BudgetDecision(False, "duration_limit_exceeded", round(daily, 6), round(monthly, 6))
        if estimated_cost > self.config.max_per_call_cost:
            return BudgetDecision(False, "per_call_budget_exceeded", round(daily, 6), round(monthly, 6))
        if daily + estimated_cost > self.config.daily_budget:
            return BudgetDecision(False, "daily_budget_exceeded", round(daily, 6), round(monthly, 6))
        if monthly + estimated_cost > self.config.monthly_budget:
            return BudgetDecision(False, "monthly_budget_exceeded", round(daily, 6), round(monthly, 6))
        return BudgetDecision(True, "within_budget", round(daily, 6), round(monthly, 6))

    def record_cost(self, cost: float, *, now: datetime | None = None) -> tuple[float, float]:
        if cost < 0:
            raise BudgetError("cost must be non-negative")
        day_key, month_key = self._keys(now or datetime.now(UTC))
        daily = self._daily_spend.get(day_key, 0.0) + cost
        monthly = self._monthly_spend.get(month_key, 0.0) + cost
        self._daily_spend[day_key] = daily
        self._monthly_spend[month_key] = monthly
        return round(daily, 6), round(monthly, 6)
