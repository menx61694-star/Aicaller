import pytest

from aicaller.ai.response_validation import ResponseValidationError
from aicaller.ai.transcript import TranscriptState, TranscriptUpdate
from aicaller.audio.format import AudioEncoding, AudioFormat, NormalizedAudioFrame
from aicaller.domain.call import CallState
from aicaller.services.call_repository import InMemoryCallRepository
from aicaller.services.call_service import CallService
from aicaller.services.whisper_coach import (
    CallerAudioRouting,
    CoachChannelMessage,
    CoachMode,
    CoachPrivacyPolicy,
    WhisperCoachError,
    WhisperCoachPrivacyError,
    WhisperCoachSession,
)

FMT = AudioFormat(AudioEncoding.PCM16_LE, 8000)


def _make_call(state: CallState = CallState.AI_CALL, call_id: str = "call-1") -> CallService:
    calls = CallService(InMemoryCallRepository())
    calls.create_incoming(call_id, "+919999999999")
    if state is CallState.INCOMING:
        return calls
    calls.transition(call_id, CallState.RINGING)
    if state is CallState.RINGING:
        return calls
    calls.transition(call_id, CallState.AI_ANSWERING)
    if state is CallState.AI_ANSWERING:
        return calls
    calls.transition(call_id, CallState.AI_CALL)
    if state is CallState.AI_CALL:
        return calls
    calls.transition(call_id, CallState.TAKEOVER_REQUESTED)
    if state is CallState.TAKEOVER_REQUESTED:
        return calls
    calls.transition(call_id, CallState.HUMAN_CALL)
    return calls


def _frame(stream_sid: str = "stream-1", seq: int = 1) -> NormalizedAudioFrame:
    return NormalizedAudioFrame(stream_sid, seq, seq * 20, b"\x00\x01", FMT)


def test_listen_only_forwards_caller_audio_keeps_human_muted_and_blocks_suggestions() -> None:
    calls = _make_call(CallState.AI_CALL)
    coach = WhisperCoachSession("call-1", "stream-1", calls)

    assert coach.route_caller_audio(_frame()) is None

    snap = coach.enter_listen_only()
    assert snap.mode is CoachMode.LISTEN_ONLY
    assert snap.routing.caller_to_human_enabled
    assert snap.routing.human_to_caller_muted
    assert not snap.routing.coach_to_caller_enabled
    assert coach.route_caller_audio(_frame()) == _frame()

    with pytest.raises(WhisperCoachError, match="LISTEN_ONLY"):
        coach.set_human_to_caller_mute(False)
    with pytest.raises(WhisperCoachError, match="WHISPER mode"):
        coach.push_suggestion("Ask for their order reference")


def test_whisper_delivers_human_only_redacted_suggestions_and_isolates_caller() -> None:
    calls = _make_call(CallState.AI_CALL)
    transcript = TranscriptState("stream-1")
    transcript.apply(
        TranscriptUpdate(stream_sid="stream-1", text="Checking booking", is_final=True, sequence=2)
    )
    coach = WhisperCoachSession("call-1", "stream-1", calls, transcript_state=transcript)
    coach.enter_whisper()

    msg = coach.push_suggestion("Ask them to verify OTP 482910 or card 4111-1111-1111-1111")
    assert msg.audience == "human_only"
    assert msg.redacted
    assert "482910" not in msg.text
    assert "4111-1111-1111-1111" not in msg.text
    assert "[REDACTED]" in msg.text
    assert coach.snapshot().transcript_sequence == 2
    assert all("482910" not in event.reason for event in coach.events)

    with pytest.raises(WhisperCoachPrivacyError, match="caller leg"):
        coach.route_coach_to_caller(msg)


def test_unmute_human_mic_requires_whisper_and_human_call_state() -> None:
    calls = _make_call(CallState.AI_CALL)
    coach = WhisperCoachSession("call-1", "stream-1", calls)
    coach.enter_whisper()

    with pytest.raises(WhisperCoachError, match="state CallState.AI_CALL|state AI_CALL"):
        coach.set_human_to_caller_mute(False)

    calls.transition("call-1", CallState.TAKEOVER_REQUESTED)
    calls.transition("call-1", CallState.HUMAN_CALL)
    routing = coach.set_human_to_caller_mute(False)
    assert not routing.human_to_caller_muted
    assert routing.caller_to_human_enabled
    assert not routing.coach_to_caller_enabled

    muted = coach.set_human_to_caller_mute(True)
    assert muted.human_to_caller_muted


def test_privacy_controls_block_cross_stream_audio_and_invalid_policies() -> None:
    calls = _make_call(CallState.AI_CALL)
    with pytest.raises(WhisperCoachPrivacyError):
        CoachPrivacyPolicy(allow_coach_audio_to_caller=True)
    with pytest.raises(WhisperCoachPrivacyError):
        CallerAudioRouting(
            caller_to_human_enabled=True,
            human_to_caller_muted=True,
            coach_to_caller_enabled=True,
        )
    with pytest.raises(WhisperCoachPrivacyError):
        CoachChannelMessage(
            sequence=0,
            text="secret",
            created_at=calls.get("call-1").created_at,
            redacted=False,
            audience="caller",
        )
    with pytest.raises(WhisperCoachError, match="stream_sid"):
        WhisperCoachSession("call-1", "stream-1", calls, transcript_state=TranscriptState("other"))

    coach = WhisperCoachSession("call-1", "stream-1", calls)
    coach.enter_listen_only()
    with pytest.raises(WhisperCoachPrivacyError, match="stream_sid"):
        coach.route_caller_audio(_frame(stream_sid="stream-2"))


def test_suggestion_validation_bounds_and_stop_clears_by_default() -> None:
    calls = _make_call(CallState.HUMAN_CALL)
    policy = CoachPrivacyPolicy(
        max_suggestions=2,
        max_suggestion_chars=60,
        allow_suggestion_retention=False,
    )
    coach = WhisperCoachSession("call-1", "stream-1", calls, privacy_policy=policy)
    coach.enter_whisper()

    with pytest.raises(ResponseValidationError):
        coach.push_suggestion("   ")
    with pytest.raises(ResponseValidationError):
        coach.push_suggestion("x" * 61)

    coach.push_suggestion("First suggestion")
    coach.push_suggestion("Second suggestion")
    coach.push_suggestion("Third suggestion")
    assert [m.text for m in coach.suggestions] == ["Second suggestion", "Third suggestion"]

    stopped = coach.stop(reason="call finished")
    assert stopped.mode is CoachMode.OFF
    assert not stopped.routing.caller_to_human_enabled
    assert stopped.routing.human_to_caller_muted
    assert stopped.suggestions == ()


def test_stop_retains_suggestions_only_when_explicitly_opted_in() -> None:
    calls = _make_call(CallState.HUMAN_CALL)
    policy = CoachPrivacyPolicy(allow_suggestion_retention=True, redact_sensitive_digits=False)
    coach = WhisperCoachSession("call-1", "stream-1", calls, privacy_policy=policy)
    coach.enter_whisper()
    coach.push_suggestion("Confirm reference 12345")

    stopped = coach.stop()
    assert len(stopped.suggestions) == 1
    assert stopped.suggestions[0].text == "Confirm reference 12345"
    assert not stopped.suggestions[0].redacted


def test_coaching_rejects_inactive_call_states() -> None:
    calls = _make_call(CallState.RINGING)
    coach = WhisperCoachSession("call-1", "stream-1", calls)
    with pytest.raises(WhisperCoachError, match="not allowed in call state"):
        coach.enter_listen_only()
