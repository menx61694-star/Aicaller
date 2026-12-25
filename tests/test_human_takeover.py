from datetime import UTC, datetime, timedelta

import pytest

from aicaller.ai.transcript import TranscriptState, TranscriptUpdate
from aicaller.audio.output import AudioOutputFrame, OutboundAudioPipeline
from aicaller.audio.tts_cancel import TTSCancellationController
from aicaller.config import TimeoutBudgets
from aicaller.domain.call import CallState
from aicaller.services.call_repository import InMemoryCallRepository
from aicaller.services.call_service import CallService
from aicaller.services.human_takeover import (
    BridgeStatus,
    HumanTakeoverController,
    HumanTakeoverError,
)


class FakeBridgeAdapter:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.error = error

    def request_bridge(self, provider_call_id: str, destination: str) -> None:
        self.calls.append((provider_call_id, destination))
        if self.error is not None:
            raise self.error


def _make_active_call(call_id: str = "call-1") -> CallService:
    calls = CallService(InMemoryCallRepository())
    calls.create_incoming(call_id, "+919999999999")
    calls.transition(call_id, CallState.RINGING)
    calls.transition(call_id, CallState.AI_ANSWERING)
    calls.transition(call_id, CallState.AI_CALL)
    return calls


def _make_transcript(stream_sid: str = "stream-1") -> TranscriptState:
    transcript = TranscriptState(stream_sid)
    transcript.apply(
        TranscriptUpdate(
            stream_sid=stream_sid,
            text="Please connect me to a human",
            is_final=True,
            sequence=3,
            language="en",
        )
    )
    return transcript


def _make_outbound(stream_sid: str = "stream-1") -> OutboundAudioPipeline:
    pipeline = OutboundAudioPipeline()
    pipeline.enqueue(AudioOutputFrame(stream_sid=stream_sid, sequence_number=1, payload=b"\x00\x01"))
    pipeline.enqueue(AudioOutputFrame(stream_sid=stream_sid, sequence_number=2, payload=b"\x02\x03"))
    return pipeline


def test_takeover_happy_path_stops_mutes_flushes_and_preserves_continuity() -> None:
    t0 = datetime(2026, 12, 24, 7, 0, tzinfo=UTC)
    calls = _make_active_call()
    bridge = FakeBridgeAdapter()
    tts_cancel = TTSCancellationController()
    outbound = _make_outbound()
    transcript = _make_transcript()

    controller = HumanTakeoverController(
        "call-1",
        "stream-1",
        calls,
        tts_cancel=tts_cancel,
        outbound_pipeline=outbound,
        transcript_state=transcript,
        bridge_adapter=bridge,
        human_destination="+911234567890",
        recording_active=True,
    )

    requested = controller.request_takeover(now=t0)
    assert requested.transitioned
    assert requested.call_session.state is CallState.TAKEOVER_REQUESTED
    assert requested.bridge_status is BridgeStatus.REQUESTED
    assert bridge.calls == [("call-1", "+911234567890")]
    assert not requested.mute_state.input_muted
    assert not requested.mute_state.output_muted
    assert not requested.tts_cancelled
    assert outbound.pending_count == 2

    confirmed = controller.confirm_bridge_active(now=t0 + timedelta(milliseconds=950))
    assert confirmed.transitioned
    assert confirmed.call_session.state is CallState.HUMAN_CALL
    assert confirmed.bridge_status is BridgeStatus.CONFIRMED
    assert confirmed.tts_cancelled
    assert tts_cancel.cancelled
    assert tts_cancel.signal is not None
    assert tts_cancel.signal.reason == "human_takeover"
    assert confirmed.mute_state.both_muted
    assert len(confirmed.flushed_frames) == 2
    assert outbound.pending_count == 0
    assert confirmed.continuity.caller_connected
    assert confirmed.continuity.recording_active
    assert confirmed.continuity.transcript_sequence == 3
    assert confirmed.continuity.transcript_text == "Please connect me to a human"
    assert confirmed.events[-1].event == "takeover_confirmed"
    assert confirmed.events[-1].elapsed_ms == pytest.approx(950.0)


def test_takeover_blocks_fail_closed_without_adapter_or_destination() -> None:
    calls = _make_active_call()
    controller = HumanTakeoverController(
        "call-1",
        "stream-1",
        calls,
        bridge_adapter=None,
        human_destination="",
    )

    result = controller.request_takeover()
    assert not result.transitioned
    assert result.call_session.state is CallState.AI_CALL
    assert result.bridge_status is BridgeStatus.IDLE
    assert "not configured" in result.reason


def test_bridge_request_error_restores_ai_call_when_no_human_leg_active() -> None:
    calls = _make_active_call()
    bridge = FakeBridgeAdapter(error=OSError("provider unreachable"))
    outbound = _make_outbound()
    controller = HumanTakeoverController(
        "call-1",
        "stream-1",
        calls,
        outbound_pipeline=outbound,
        bridge_adapter=bridge,
        human_destination="+911234567890",
    )

    result = controller.request_takeover()
    assert result.call_session.state is CallState.AI_CALL
    assert result.bridge_status is BridgeStatus.FAILED
    assert not result.mute_state.input_muted
    assert not result.mute_state.output_muted
    assert outbound.pending_count == 2
    assert result.events[-1].fallback == "restored_ai_call"


def test_timeout_before_and_after_budget_without_active_leg() -> None:
    t0 = datetime(2026, 12, 24, 7, 0, tzinfo=UTC)
    calls = _make_active_call()
    controller = HumanTakeoverController(
        "call-1",
        "stream-1",
        calls,
        bridge_adapter=FakeBridgeAdapter(),
        human_destination="+911234567890",
        budgets=TimeoutBudgets(takeover_bridge_seconds=3.0),
    )

    controller.request_takeover(now=t0)
    assert controller.evaluate_timeout(now=t0 + timedelta(seconds=2.9)) is None

    timed_out = controller.evaluate_timeout(now=t0 + timedelta(seconds=3.0))
    assert timed_out is not None
    assert timed_out.call_session.state is CallState.AI_CALL
    assert timed_out.bridge_status is BridgeStatus.TIMED_OUT
    assert timed_out.events[-1].fallback == "restored_ai_call"


def test_timeout_with_active_human_leg_fails_safely_and_halts_ai() -> None:
    t0 = datetime(2026, 12, 24, 7, 0, tzinfo=UTC)
    calls = _make_active_call()
    outbound = _make_outbound()
    tts_cancel = TTSCancellationController()
    controller = HumanTakeoverController(
        "call-1",
        "stream-1",
        calls,
        tts_cancel=tts_cancel,
        outbound_pipeline=outbound,
        bridge_adapter=FakeBridgeAdapter(),
        human_destination="+911234567890",
        budgets=TimeoutBudgets(takeover_bridge_seconds=3.0),
    )

    controller.request_takeover(now=t0)
    controller.mark_human_leg_active(now=t0 + timedelta(seconds=1.0))

    timed_out = controller.evaluate_timeout(now=t0 + timedelta(seconds=3.1))
    assert timed_out is not None
    assert timed_out.call_session.state is CallState.FAILURE
    assert timed_out.call_session.failure_reason == "TAKEOVER_TIMEOUT_WITH_ACTIVE_LEG"
    assert timed_out.bridge_status is BridgeStatus.TIMED_OUT
    assert timed_out.tts_cancelled
    assert timed_out.mute_state.both_muted
    assert len(timed_out.flushed_frames) == 2
    assert timed_out.events[-1].fallback == "safe_termination"


def test_duplicate_takeover_request_and_confirmation_are_idempotent() -> None:
    calls = _make_active_call()
    bridge = FakeBridgeAdapter()
    controller = HumanTakeoverController(
        "call-1",
        "stream-1",
        calls,
        bridge_adapter=bridge,
        human_destination="+911234567890",
    )

    first = controller.request_takeover()
    second = controller.request_takeover()
    assert first.transitioned
    assert not second.transitioned
    assert len(bridge.calls) == 1

    confirmed_first = controller.confirm_bridge_active()
    confirmed_second = controller.confirm_bridge_active()
    assert confirmed_first.transitioned
    assert not confirmed_second.transitioned
    assert confirmed_second.call_session.state is CallState.HUMAN_CALL


def test_caller_disconnect_during_takeover_ends_call_and_flushes_audio() -> None:
    calls = _make_active_call()
    outbound = _make_outbound()
    controller = HumanTakeoverController(
        "call-1",
        "stream-1",
        calls,
        outbound_pipeline=outbound,
        bridge_adapter=FakeBridgeAdapter(),
        human_destination="+911234567890",
    )

    controller.request_takeover()
    disconnected = controller.handle_caller_disconnect()
    assert disconnected.transitioned
    assert disconnected.call_session.state is CallState.CALL_ENDED
    assert not disconnected.continuity.caller_connected
    assert disconnected.tts_cancelled
    assert disconnected.mute_state.both_muted
    assert len(disconnected.flushed_frames) == 2


def test_takeover_rejects_mismatched_stream_and_invalid_states() -> None:
    calls = CallService(InMemoryCallRepository())
    calls.create_incoming("call-ring", "+919")
    calls.transition("call-ring", CallState.RINGING)

    with pytest.raises(HumanTakeoverError, match="stream_sid"):
        HumanTakeoverController(
            "call-ring",
            "stream-1",
            calls,
            transcript_state=_make_transcript("stream-other"),
        )

    controller = HumanTakeoverController(
        "call-ring",
        "stream-1",
        calls,
        bridge_adapter=FakeBridgeAdapter(),
        human_destination="+911234567890",
    )
    with pytest.raises(HumanTakeoverError, match="cannot request takeover"):
        controller.request_takeover()
    with pytest.raises(HumanTakeoverError, match="cannot confirm bridge"):
        controller.confirm_bridge_active()
