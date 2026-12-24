import pytest

from aicaller.config import Settings, TimeoutBudgets


def test_timeout_budgets_match_failure_matrix_defaults() -> None:
    budgets = TimeoutBudgets()

    assert budgets.version == "1"
    assert budgets.webhook_ack_seconds == 2.0
    assert budgets.human_ring_seconds == 7.0
    assert budgets.ai_answer_timeout_seconds == 3.0
    assert budgets.media_connect_seconds == 2.0
    assert budgets.stt_timeout_seconds == 1.5
    assert budgets.llm_ttft_seconds == 1.0
    assert budgets.tts_first_audio_seconds == 0.8
    assert budgets.e2e_response_seconds == 2.0
    assert budgets.barge_in_ms == 250
    assert budgets.takeover_bridge_seconds == 3.0
    assert budgets.ws_reconnect_max_attempts == 2
    assert budgets.postprocess_seconds == 30.0


def test_settings_builds_timeout_budgets_from_fields() -> None:
    custom = Settings(
        takeover_bridge_timeout_seconds=4.5,
        human_ring_seconds=6.0,
        ws_reconnect_max_attempts=3,
    )
    budgets = custom.timeout_budgets()

    assert budgets.takeover_bridge_seconds == 4.5
    assert budgets.human_ring_seconds == 6.0
    assert budgets.ws_reconnect_max_attempts == 3


@pytest.mark.parametrize(
    "kwargs",
    [
        {"webhook_ack_seconds": 0},
        {"takeover_bridge_seconds": -1.0},
        {"barge_in_ms": 0},
        {"human_ring_seconds": -0.1},
        {"ws_reconnect_max_attempts": -1},
    ],
)
def test_timeout_budgets_rejects_invalid_values(kwargs: dict[str, float | int]) -> None:
    with pytest.raises(ValueError):
        TimeoutBudgets(**kwargs)
