import pytest

from aicaller.audio.format import AudioEncoding, AudioFormat, NormalizedAudioFrame
from aicaller.audio.utterance import UtteranceBuffer, UtteranceError
from aicaller.audio.vad import VADResult

FMT = AudioFormat(AudioEncoding.PCM16_LE, 8000)


def frame(ts: int, stream_sid: str = "stream-1") -> NormalizedAudioFrame:
    return NormalizedAudioFrame(stream_sid, ts, ts, b"ab", FMT)


def test_utterance_collects_frames_until_speech_ends() -> None:
    buffer = UtteranceBuffer()
    assert buffer.process(frame(0), VADResult(False, 0.0)) is None
    assert buffer.process(frame(20), VADResult(True, 0.2, speech_started=True)) is None
    assert buffer.process(frame(40), VADResult(True, 0.2)) is None
    result = buffer.process(frame(60), VADResult(False, 0.0, speech_ended=True))
    assert result is not None
    assert len(result.frames) == 3
    assert result.payload == b"ababab"
    assert result.started_at_ms == 20
    assert result.ended_at_ms == 60
    assert not buffer.active


def test_reset_discards_partial_utterance() -> None:
    buffer = UtteranceBuffer()
    buffer.process(frame(20), VADResult(True, 0.2, speech_started=True))
    buffer.reset()
    assert not buffer.active
    assert buffer.frame_count == 0


def test_utterance_flushes_when_max_frames_reached() -> None:
    buffer = UtteranceBuffer(max_frames=3)
    assert buffer.process(frame(0), VADResult(True, 0.2, speech_started=True)) is None
    assert buffer.process(frame(20), VADResult(True, 0.2)) is None
    flushed = buffer.process(frame(40), VADResult(True, 0.2))
    assert flushed is not None
    assert len(flushed.frames) == 3
    assert flushed.started_at_ms == 0
    assert flushed.ended_at_ms == 40
    assert not buffer.active
    assert buffer.frame_count == 0


def test_utterance_rejects_invalid_max_frames_and_cross_stream_frame() -> None:
    with pytest.raises(UtteranceError, match="max_frames must be positive"):
        UtteranceBuffer(max_frames=0)

    buffer = UtteranceBuffer()
    buffer.process(frame(0, stream_sid="stream-1"), VADResult(True, 0.2, speech_started=True))
    with pytest.raises(UtteranceError, match="stream_sid"):
        buffer.process(frame(20, stream_sid="stream-2"), VADResult(True, 0.2))
