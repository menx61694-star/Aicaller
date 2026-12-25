from __future__ import annotations

from dataclasses import dataclass

from aicaller.audio.format import NormalizedAudioFrame
from aicaller.audio.vad import VADResult


class UtteranceError(ValueError):
    pass


@dataclass(frozen=True)
class AudioUtterance:
    stream_sid: str
    frames: tuple[NormalizedAudioFrame, ...]
    started_at_ms: int | None
    ended_at_ms: int | None

    @property
    def payload(self) -> bytes:
        return b"".join(frame.payload for frame in self.frames)


class UtteranceBuffer:
    """Collects one caller speech segment from normalized audio frames."""

    def __init__(self, max_frames: int = 1500) -> None:
        if max_frames < 1:
            raise UtteranceError("max_frames must be positive")
        self.max_frames = max_frames
        self._frames: list[NormalizedAudioFrame] = []
        self._active = False
        self._stream_sid: str | None = None
        self._started_at_ms: int | None = None

    def process(self, frame: NormalizedAudioFrame, vad: VADResult) -> AudioUtterance | None:
        if vad.speech_started or (vad.is_speech and not self._active):
            self._frames = []
            self._active = True
            self._stream_sid = frame.stream_sid
            self._started_at_ms = frame.timestamp_ms

        if self._active:
            if self._stream_sid is not None and frame.stream_sid != self._stream_sid:
                raise UtteranceError("utterance frame stream_sid does not match active utterance")
            self._frames.append(frame)

        if self._active and (vad.speech_ended or len(self._frames) >= self.max_frames):
            utterance = AudioUtterance(
                stream_sid=frame.stream_sid,
                frames=tuple(self._frames),
                started_at_ms=self._started_at_ms,
                ended_at_ms=frame.timestamp_ms,
            )
            self.reset()
            return utterance

        return None

    def reset(self) -> None:
        self._frames = []
        self._active = False
        self._stream_sid = None
        self._started_at_ms = None

    @property
    def active(self) -> bool:
        return self._active

    @property
    def frame_count(self) -> int:
        return len(self._frames)
