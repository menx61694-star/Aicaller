import pytest

from aicaller.config import TimeoutBudgets
from aicaller.domain.call import CallState
from aicaller.services.call_repository import InMemoryCallRepository
from aicaller.services.call_service import CallService
from aicaller.services.failure_recovery import (
    FailureRecoveryCoordinator,
    RecoveryAction,
    RetryPolicy,
    execute_with_retry,
)


def test_retry_policy_and_bounded_execution() -> None:
    attempts = 0

    def flaky():
        nonlocal attempts
        attempts += 1
        if attempts < 2:
            raise TimeoutError("transient timeout")
        return "ok"

    outcome = execute_with_retry(
        flaky,
        policy=RetryPolicy(max_attempts=3, base_backoff_seconds=0.5, max_backoff_seconds=1.5),
    )
    assert outcome.succeeded
    assert outcome.value == "ok"
    assert outcome.attempts == 2
    assert outcome.backoffs_seconds == (0.5,)

    def always_fail():
        raise OSError("network down")

    failed = execute_with_retry(
        always_fail,
        policy=RetryPolicy(max_attempts=3, base_backoff_seconds=0.5, max_backoff_seconds=0.8),
    )
    assert not failed.succeeded
    assert failed.attempts == 3
    assert failed.backoffs_seconds == (0.5, 0.8)
    assert failed.error == "OSError"


def test_recovery_decisions_cover_stt_llm_tts_ws_telephony_and_fallbacks() -> None:
    coordinator = FailureRecoveryCoordinator(
        budgets=TimeoutBudgets(ws_reconnect_max_attempts=2),
        human_available=True,
        voicemail_available=True,
        fallback_voice="en-IN-backup",
    )

    assert coordinator.decide_stt_failure(attempts_used=1, max_attempts=2).action is RecoveryAction.RETRY
    assert (
        coordinator.decide_stt_failure(attempts_used=2, max_attempts=2).action
        is RecoveryAction.HUMAN_FALLBACK
    )

    assert coordinator.decide_llm_failure(attempts_used=1, max_attempts=2).action is RecoveryAction.RETRY
    llm_fb = coordinator.decide_llm_failure(attempts_used=2, max_attempts=2)
    assert llm_fb.action is RecoveryAction.FALLBACK_PHRASE
    assert llm_fb.fallback_text

    assert coordinator.decide_tts_failure(attempts_used=1, max_attempts=2).action is RecoveryAction.RETRY
    assert (
        coordinator.decide_tts_failure(attempts_used=2, max_attempts=2).action
        is RecoveryAction.FALLBACK_VOICE
    )

    ws1 = coordinator.decide_ws_disconnect(reconnects_attempted=0)
    ws2 = coordinator.decide_ws_disconnect(reconnects_attempted=1)
    ws3 = coordinator.decide_ws_disconnect(reconnects_attempted=2)
    assert ws1.action is RecoveryAction.RECONNECT and ws1.backoff_seconds == 0.25
    assert ws2.action is RecoveryAction.RECONNECT and ws2.backoff_seconds == 0.5
    assert ws3.action is RecoveryAction.HUMAN_FALLBACK

    assert (
        coordinator.decide_telephony_failure(reason="carrier hangup").action
        is RecoveryAction.SAFE_TERMINATE
    )
    assert coordinator.decide_provider_failure(reason="503").action is RecoveryAction.HUMAN_FALLBACK
    assert coordinator.decide_network_disconnect().action is RecoveryAction.HUMAN_FALLBACK


def test_voicemail_fallback_and_safe_termination_idempotency() -> None:
    voicemail_only = FailureRecoveryCoordinator(human_available=False, voicemail_available=True)
    assert (
        voicemail_only.decide_provider_failure(reason="down").action
        is RecoveryAction.VOICEMAIL_FALLBACK
    )

    none_available = FailureRecoveryCoordinator(human_available=False, voicemail_available=False)
    assert (
        none_available.decide_network_disconnect().action is RecoveryAction.SAFE_TERMINATE
    )

    calls = CallService(InMemoryCallRepository())
    calls.create_incoming("rec-call-1", "+919999999999")
    calls.transition("rec-call-1", CallState.RINGING)
    calls.transition("rec-call-1", CallState.AI_ANSWERING)

    ended = none_available.safe_terminate(calls, "rec-call-1", failure_reason="PROVIDER_DOWN")
    assert ended.state is CallState.CALL_ENDED
    ended_again = none_available.safe_terminate(calls, "rec-call-1", failure_reason="SECOND")
    assert ended_again.state is CallState.CALL_ENDED


def test_retry_policy_validation() -> None:
    with pytest.raises(ValueError):
        RetryPolicy(max_attempts=0)
    with pytest.raises(ValueError):
        RetryPolicy(base_backoff_seconds=2.0, max_backoff_seconds=1.0)
