from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from aicaller.ai.response_validation import ResponseValidator
from aicaller.ai.transcript import TranscriptState
from aicaller.audio.format import NormalizedAudioFrame
from aicaller.domain.call import CallSession, CallState
from aicaller.services.call_service import CallService

_ACTIVE_COACH_STATES = frozenset(
    {
        CallState.AI_CALL,
        CallState.TAKEOVER_REQUESTED,
        CallState.HUMAN_CALL,
    }
)
_SENSITIVE_DIGITS = re.compile(r"(?<!\w)(?:\d[\s-]?){4,}\d(?!\w)|\b\d{4,}\b")


class WhisperCoachError(ValueError):
    """Raised when a Whisper/Coach transition or input is invalid."""


class WhisperCoachPrivacyError(WhisperCoachError):
    """Raised when an operation would violate private coach-channel isolation."""


class CoachMode(StrEnum):
    OFF = "OFF"
    LISTEN_ONLY = "LISTEN_ONLY"
    WHISPER = "WHISPER"


@dataclass(frozen=True)
class CoachPrivacyPolicy:
    """Privacy invariants for the private human coaching channel."""

    allow_coach_audio_to_caller: bool = False
    allow_suggestion_retention: bool = False
    redact_sensitive_digits: bool = True
    max_suggestions: int = 20
    max_suggestion_chars: int = 500

    def __post_init__(self) -> None:
        if self.allow_coach_audio_to_caller:
            raise WhisperCoachPrivacyError(
                "coach channel must never be routed to the caller leg"
            )
        if self.max_suggestions < 1:
            raise WhisperCoachError("max_suggestions must be positive")
        if self.max_suggestion_chars < 1:
            raise WhisperCoachError("max_suggestion_chars must be positive")


@dataclass(frozen=True)
class CallerAudioRouting:
    caller_to_human_enabled: bool
    human_to_caller_muted: bool
    coach_to_caller_enabled: bool = False

    def __post_init__(self) -> None:
        if self.coach_to_caller_enabled:
            raise WhisperCoachPrivacyError(
                "coach_to_caller_enabled must always remain False"
            )


@dataclass(frozen=True)
class CoachChannelMessage:
    """AI coaching suggestion strictly scoped to the human operator."""

    sequence: int
    text: str
    created_at: datetime
    redacted: bool
    audience: str = "human_only"

    def __post_init__(self) -> None:
        if self.sequence < 0:
            raise WhisperCoachError("suggestion sequence must be non-negative")
        if self.audience != "human_only":
            raise WhisperCoachPrivacyError("coach suggestions must target human_only")


@dataclass(frozen=True)
class WhisperCoachEvent:
    """Sanitized observability event; never includes raw suggestion text."""

    call_id: str
    event: str
    mode: CoachMode
    state: CallState
    caller_to_human_enabled: bool
    human_to_caller_muted: bool
    reason: str
    timestamp: datetime


@dataclass(frozen=True)
class CoachSnapshot:
    call_id: str
    stream_sid: str
    mode: CoachMode
    state: CallState
    routing: CallerAudioRouting
    suggestions: tuple[CoachChannelMessage, ...]
    transcript_sequence: int


class WhisperCoachSession:
    """Deterministic Phase 7 Whisper / Coach controller for one call stream.

    Maintains a strictly isolated human-only coaching channel with explicit
    listen-only monitoring, caller-to-human audio forwarding, human-to-caller
    mute gating, validated/redacted AI suggestions, and privacy cleanup.
    """

    def __init__(
        self,
        call_id: str,
        stream_sid: str,
        call_service: CallService,
        *,
        transcript_state: TranscriptState | None = None,
        privacy_policy: CoachPrivacyPolicy | None = None,
    ) -> None:
        if not call_id:
            raise WhisperCoachError("call_id is required")
        if not stream_sid:
            raise WhisperCoachError("stream_sid is required")
        if transcript_state is not None and transcript_state.stream_sid != stream_sid:
            raise WhisperCoachError("transcript stream_sid does not match coach stream_sid")
        self.call_id = call_id
        self.stream_sid = stream_sid
        self.call_service = call_service
        self.transcript_state = transcript_state
        self.privacy_policy = privacy_policy or CoachPrivacyPolicy()
        self._validator = ResponseValidator(max_chars=self.privacy_policy.max_suggestion_chars)

        self._mode = CoachMode.OFF
        self._caller_to_human_enabled = False
        self._human_to_caller_muted = True
        self._suggestions: list[CoachChannelMessage] = []
        self._next_sequence = 1
        self._events: list[WhisperCoachEvent] = []

    @property
    def mode(self) -> CoachMode:
        return self._mode

    @property
    def routing(self) -> CallerAudioRouting:
        return CallerAudioRouting(
            caller_to_human_enabled=self._caller_to_human_enabled,
            human_to_caller_muted=self._human_to_caller_muted,
            coach_to_caller_enabled=False,
        )

    @property
    def suggestions(self) -> tuple[CoachChannelMessage, ...]:
        return tuple(self._suggestions)

    @property
    def events(self) -> tuple[WhisperCoachEvent, ...]:
        return tuple(self._events)

    def _get_session(self) -> CallSession:
        session = self.call_service.get(self.call_id)
        if session is None:
            raise KeyError(self.call_id)
        return session

    def _require_active_call(self) -> CallSession:
        session = self._get_session()
        if session.state not in _ACTIVE_COACH_STATES:
            raise WhisperCoachError(f"coaching is not allowed in call state {session.state}")
        return session

    def _emit(
        self,
        event: str,
        state: CallState,
        reason: str,
        timestamp: datetime,
    ) -> None:
        self._events.append(
            WhisperCoachEvent(
                call_id=self.call_id,
                event=event,
                mode=self._mode,
                state=state,
                caller_to_human_enabled=self._caller_to_human_enabled,
                human_to_caller_muted=self._human_to_caller_muted,
                reason=reason,
                timestamp=timestamp,
            )
        )

    def enter_listen_only(self, *, now: datetime | None = None) -> CoachSnapshot:
        timestamp = now or datetime.now(UTC)
        session = self._require_active_call()
        self._mode = CoachMode.LISTEN_ONLY
        self._caller_to_human_enabled = True
        self._human_to_caller_muted = True
        self._emit("listen_only_enabled", session.state, "listen-only monitoring active", timestamp)
        return self.snapshot()

    def enter_whisper(self, *, now: datetime | None = None) -> CoachSnapshot:
        timestamp = now or datetime.now(UTC)
        session = self._require_active_call()
        self._mode = CoachMode.WHISPER
        self._caller_to_human_enabled = True
        self._human_to_caller_muted = True
        self._emit(
            "whisper_enabled",
            session.state,
            "private coach channel active with human mic muted",
            timestamp,
        )
        return self.snapshot()

    def set_human_to_caller_mute(
        self,
        muted: bool,
        *,
        now: datetime | None = None,
    ) -> CallerAudioRouting:
        timestamp = now or datetime.now(UTC)
        session = self._require_active_call()
        if not muted:
            if self._mode is CoachMode.LISTEN_ONLY:
                raise WhisperCoachError(
                    "cannot unmute human-to-caller audio in LISTEN_ONLY mode"
                )
            if self._mode is CoachMode.OFF:
                raise WhisperCoachError("cannot unmute human-to-caller audio while coaching is OFF")
            if session.state is not CallState.HUMAN_CALL:
                raise WhisperCoachError(
                    f"cannot unmute human-to-caller audio in state {session.state}"
                )
        self._human_to_caller_muted = muted
        self._emit(
            "human_muted" if muted else "human_unmuted",
            session.state,
            "human-to-caller mute updated",
            timestamp,
        )
        return self.routing

    def route_caller_audio(self, frame: NormalizedAudioFrame) -> NormalizedAudioFrame | None:
        if frame.stream_sid != self.stream_sid:
            raise WhisperCoachPrivacyError("caller frame stream_sid does not match coach session")
        if not self._caller_to_human_enabled:
            return None
        return frame

    def push_suggestion(
        self,
        text: str,
        *,
        now: datetime | None = None,
    ) -> CoachChannelMessage:
        timestamp = now or datetime.now(UTC)
        session = self._require_active_call()
        if self._mode is not CoachMode.WHISPER:
            raise WhisperCoachError("AI suggestions require WHISPER mode")

        validated = self._validator.validate(text)
        final_text = validated.text
        redacted = False
        if self.privacy_policy.redact_sensitive_digits:
            sanitized, count = _SENSITIVE_DIGITS.subn("[REDACTED]", final_text)
            if count > 0:
                final_text = sanitized
                redacted = True

        message = CoachChannelMessage(
            sequence=self._next_sequence,
            text=final_text,
            created_at=timestamp,
            redacted=redacted,
            audience="human_only",
        )
        self._next_sequence += 1
        self._suggestions.append(message)
        if len(self._suggestions) > self.privacy_policy.max_suggestions:
            self._suggestions = self._suggestions[-self.privacy_policy.max_suggestions :]
        self._emit(
            "suggestion_delivered",
            session.state,
            "redacted suggestion delivered to human_only"
            if redacted
            else "suggestion delivered to human_only",
            timestamp,
        )
        return message

    def route_coach_to_caller(self, message: CoachChannelMessage) -> None:
        """Explicitly forbid sending any private coaching message to the caller."""
        raise WhisperCoachPrivacyError(
            f"blocked attempt to route {message.audience} message to caller leg"
        )

    def stop(
        self,
        *,
        reason: str = "coaching ended",
        now: datetime | None = None,
    ) -> CoachSnapshot:
        timestamp = now or datetime.now(UTC)
        session = self._get_session()
        self._mode = CoachMode.OFF
        self._caller_to_human_enabled = False
        self._human_to_caller_muted = True
        if not self.privacy_policy.allow_suggestion_retention:
            self._suggestions.clear()
        self._emit("coaching_stopped", session.state, reason, timestamp)
        return self.snapshot()

    def snapshot(self) -> CoachSnapshot:
        session = self._get_session()
        transcript_seq = self.transcript_state.last_sequence if self.transcript_state else -1
        return CoachSnapshot(
            call_id=self.call_id,
            stream_sid=self.stream_sid,
            mode=self._mode,
            state=session.state,
            routing=self.routing,
            suggestions=self.suggestions,
            transcript_sequence=transcript_seq,
        )
