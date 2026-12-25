from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Generic, TypeVar

from aicaller.config import TimeoutBudgets
from aicaller.domain.call import CallSession, CallState
from aicaller.services.call_service import CallService

T = TypeVar("T")

_TERMINAL_STATES = frozenset({CallState.CALL_ENDED, CallState.POST_PROCESSING})


class FailureComponent(StrEnum):
    STT = "STT"
    LLM = "LLM"
    TTS = "TTS"
    TELEPHONY = "TELEPHONY"
    NETWORK = "NETWORK"
    WEBSOCKET = "WEBSOCKET"
    PROVIDER = "PROVIDER"


class RecoveryAction(StrEnum):
    RETRY = "RETRY"
    FALLBACK_PHRASE = "FALLBACK_PHRASE"
    FALLBACK_VOICE = "FALLBACK_VOICE"
    RECONNECT = "RECONNECT"
    HUMAN_FALLBACK = "HUMAN_FALLBACK"
    VOICEMAIL_FALLBACK = "VOICEMAIL_FALLBACK"
    SAFE_TERMINATE = "SAFE_TERMINATE"


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 2
    base_backoff_seconds: float = 0.25
    max_backoff_seconds: float = 2.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        if self.base_backoff_seconds < 0:
            raise ValueError("base_backoff_seconds must be non-negative")
        if self.max_backoff_seconds < self.base_backoff_seconds:
            raise ValueError("max_backoff_seconds must be >= base_backoff_seconds")

    def backoff_for_attempt(self, attempt_index: int) -> float:
        """Compute bounded exponential backoff for a 1-indexed failed attempt."""
        if attempt_index < 1:
            raise ValueError("attempt_index must be >= 1")
        delay = self.base_backoff_seconds * (2 ** (attempt_index - 1))
        return min(delay, self.max_backoff_seconds)


@dataclass(frozen=True)
class RetryOutcome(Generic[T]):
    succeeded: bool
    value: T | None
    attempts: int
    backoffs_seconds: tuple[float, ...]
    error: str | None = None


def execute_with_retry(
    operation: Callable[[], T],
    *,
    policy: RetryPolicy | None = None,
    retryable_exceptions: tuple[type[BaseException], ...] = (
        RuntimeError,
        OSError,
        TimeoutError,
    ),
) -> RetryOutcome[T]:
    """Run an operation with bounded retries and recorded backoff schedule."""
    cfg = policy or RetryPolicy()
    backoffs: list[float] = []
    last_error: str | None = None
    for attempt in range(1, cfg.max_attempts + 1):
        try:
            return RetryOutcome(
                succeeded=True,
                value=operation(),
                attempts=attempt,
                backoffs_seconds=tuple(backoffs),
            )
        except retryable_exceptions as exc:
            last_error = type(exc).__name__
            if attempt < cfg.max_attempts:
                backoffs.append(cfg.backoff_for_attempt(attempt))
    return RetryOutcome(
        succeeded=False,
        value=None,
        attempts=cfg.max_attempts,
        backoffs_seconds=tuple(backoffs),
        error=last_error,
    )


@dataclass(frozen=True)
class RecoveryDecision:
    component: FailureComponent
    action: RecoveryAction
    reason: str
    fallback_text: str | None = None
    backoff_seconds: float | None = None
    should_terminate: bool = False


class FailureRecoveryCoordinator:
    """Deterministic recovery policies aligned with docs/TIMEOUT_FAILURE_MATRIX.md."""

    DEFAULT_LLM_FALLBACK_PHRASE = (
        "I am having trouble processing that right now. "
        "Please wait while I connect you or take a message."
    )

    def __init__(
        self,
        *,
        budgets: TimeoutBudgets | None = None,
        human_available: bool = True,
        voicemail_available: bool = True,
        llm_fallback_phrase: str | None = None,
        fallback_voice: str | None = None,
    ) -> None:
        self.budgets = budgets or TimeoutBudgets()
        self.human_available = human_available
        self.voicemail_available = voicemail_available
        self.llm_fallback_phrase = llm_fallback_phrase or self.DEFAULT_LLM_FALLBACK_PHRASE
        self.fallback_voice = fallback_voice
        self.ws_retry_policy = RetryPolicy(
            max_attempts=max(1, self.budgets.ws_reconnect_max_attempts),
            base_backoff_seconds=0.25,
            max_backoff_seconds=2.0,
        )

    def _fallback_destination(self, component: FailureComponent, reason: str) -> RecoveryDecision:
        if self.human_available:
            return RecoveryDecision(
                component=component,
                action=RecoveryAction.HUMAN_FALLBACK,
                reason=reason,
            )
        if self.voicemail_available:
            return RecoveryDecision(
                component=component,
                action=RecoveryAction.VOICEMAIL_FALLBACK,
                reason=reason,
            )
        return RecoveryDecision(
            component=component,
            action=RecoveryAction.SAFE_TERMINATE,
            reason=reason,
            should_terminate=True,
        )

    def decide_stt_failure(self, *, attempts_used: int, max_attempts: int = 2) -> RecoveryDecision:
        if attempts_used < max_attempts:
            return RecoveryDecision(
                component=FailureComponent.STT,
                action=RecoveryAction.RETRY,
                reason="retrying transient STT failure",
            )
        return self._fallback_destination(FailureComponent.STT, "STT retries exhausted")

    def decide_llm_failure(self, *, attempts_used: int, max_attempts: int = 2) -> RecoveryDecision:
        if attempts_used < max_attempts:
            return RecoveryDecision(
                component=FailureComponent.LLM,
                action=RecoveryAction.RETRY,
                reason="retrying transient LLM failure",
            )
        return RecoveryDecision(
            component=FailureComponent.LLM,
            action=RecoveryAction.FALLBACK_PHRASE,
            reason="LLM unavailable; using deterministic fallback phrase",
            fallback_text=self.llm_fallback_phrase,
        )

    def decide_tts_failure(self, *, attempts_used: int, max_attempts: int = 2) -> RecoveryDecision:
        if attempts_used < max_attempts:
            return RecoveryDecision(
                component=FailureComponent.TTS,
                action=RecoveryAction.RETRY,
                reason="retrying transient TTS failure",
            )
        if self.fallback_voice:
            return RecoveryDecision(
                component=FailureComponent.TTS,
                action=RecoveryAction.FALLBACK_VOICE,
                reason=f"switching TTS to fallback voice {self.fallback_voice}",
            )
        return self._fallback_destination(FailureComponent.TTS, "TTS unavailable without fallback")

    def decide_ws_disconnect(self, *, reconnects_attempted: int) -> RecoveryDecision:
        if reconnects_attempted < self.budgets.ws_reconnect_max_attempts:
            next_attempt = reconnects_attempted + 1
            return RecoveryDecision(
                component=FailureComponent.WEBSOCKET,
                action=RecoveryAction.RECONNECT,
                reason="bounded WebSocket reconnect permitted",
                backoff_seconds=self.ws_retry_policy.backoff_for_attempt(next_attempt),
            )
        return self._fallback_destination(
            FailureComponent.WEBSOCKET,
            "WebSocket reconnect budget exhausted",
        )

    def decide_telephony_failure(self, *, reason: str) -> RecoveryDecision:
        return RecoveryDecision(
            component=FailureComponent.TELEPHONY,
            action=RecoveryAction.SAFE_TERMINATE,
            reason=reason,
            should_terminate=True,
        )

    def decide_provider_failure(self, *, reason: str) -> RecoveryDecision:
        return self._fallback_destination(FailureComponent.PROVIDER, reason)

    def decide_network_disconnect(self) -> RecoveryDecision:
        return self._fallback_destination(
            FailureComponent.NETWORK,
            "network disconnect detected",
        )

    def safe_terminate(
        self,
        call_service: CallService,
        call_id: str,
        *,
        failure_reason: str | None = None,
    ) -> CallSession:
        """Transition an active or failed call to CALL_ENDED exactly once."""
        session = call_service.get(call_id)
        if session is None:
            raise KeyError(call_id)
        if session.state in _TERMINAL_STATES:
            return session
        if failure_reason and session.state is not CallState.FAILURE:
            session = call_service.transition(
                call_id,
                CallState.FAILURE,
                failure_reason=failure_reason,
            )
        return call_service.transition(call_id, CallState.CALL_ENDED)
