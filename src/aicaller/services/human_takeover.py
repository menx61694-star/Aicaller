from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Protocol

from aicaller.ai.transcript import TranscriptState
from aicaller.audio.output import AudioOutputFrame, OutboundAudioPipeline
from aicaller.audio.tts_cancel import TTSCancellationController
from aicaller.config import TimeoutBudgets
from aicaller.domain.call import CallSession, CallState
from aicaller.services.call_service import CallService


class HumanTakeoverError(ValueError):
    """Raised when a takeover operation is invalid for the current call state."""


class BridgeStatus(StrEnum):
    IDLE = "IDLE"
    REQUESTED = "REQUESTED"
    LEG_ACTIVE = "LEG_ACTIVE"
    CONFIRMED = "CONFIRMED"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"


class HumanBridgeAdapter(Protocol):
    """Provider boundary for establishing a live human leg/bridge.

    Concrete telephony adapters must remain fail-closed until their
    account-specific bridge/transfer action is configured and verified.
    """

    def request_bridge(self, provider_call_id: str, destination: str) -> None: ...


@dataclass(frozen=True)
class AIMuteState:
    input_muted: bool = False
    output_muted: bool = False

    @property
    def both_muted(self) -> bool:
        return self.input_muted and self.output_muted


@dataclass(frozen=True)
class TakeoverContinuitySnapshot:
    call_id: str
    stream_sid: str
    transcript_sequence: int
    transcript_text: str
    recording_active: bool
    caller_connected: bool


@dataclass(frozen=True)
class TakeoverEvent:
    """Sanitized structured event emitted at each takeover step."""

    call_id: str
    event: str
    state: CallState
    reason: str
    human_leg_active: bool
    elapsed_ms: float | None = None
    fallback: str | None = None


@dataclass(frozen=True)
class TakeoverResult:
    call_session: CallSession
    bridge_status: BridgeStatus
    mute_state: AIMuteState
    flushed_frames: tuple[AudioOutputFrame, ...]
    tts_cancelled: bool
    continuity: TakeoverContinuitySnapshot
    events: tuple[TakeoverEvent, ...]
    transitioned: bool
    reason: str


class HumanTakeoverController:
    """Deterministic Phase 6 takeover orchestrator scoped to one call stream.

    Enforces the sequence from docs/TIMEOUT_FAILURE_MATRIX.md:
      1. Set TAKEOVER_REQUESTED.
      2. Request human leg/bridge via the injected provider boundary.
      3. Confirm bridge active.
      4. Stop AI generation (idempotent TTS cancellation).
      5. Mute AI input/output and flush pending outbound AI audio.
      6. Set HUMAN_CALL while preserving caller, transcript, and recording continuity.
      7. On failure/timeout, restore AI_CALL only if no human leg is active;
         otherwise mute/flush and move to FAILURE for safe termination.
    """

    def __init__(
        self,
        call_id: str,
        stream_sid: str,
        call_service: CallService,
        *,
        tts_cancel: TTSCancellationController | None = None,
        outbound_pipeline: OutboundAudioPipeline | None = None,
        transcript_state: TranscriptState | None = None,
        bridge_adapter: HumanBridgeAdapter | None = None,
        human_destination: str | None = None,
        budgets: TimeoutBudgets | None = None,
        recording_active: bool = False,
    ) -> None:
        if not call_id:
            raise HumanTakeoverError("call_id is required")
        if not stream_sid:
            raise HumanTakeoverError("stream_sid is required")
        if transcript_state is not None and transcript_state.stream_sid != stream_sid:
            raise HumanTakeoverError("transcript stream_sid does not match takeover stream_sid")
        self.call_id = call_id
        self.stream_sid = stream_sid
        self.call_service = call_service
        self.tts_cancel = tts_cancel or TTSCancellationController()
        self.outbound_pipeline = outbound_pipeline or OutboundAudioPipeline()
        self.transcript_state = transcript_state
        self.bridge_adapter = bridge_adapter
        self.human_destination = human_destination.strip() if human_destination else None
        self.budgets = budgets or TimeoutBudgets()
        self.recording_active = recording_active

        self._bridge_status = BridgeStatus.IDLE
        self._mute_state = AIMuteState()
        self._human_leg_active = False
        self._caller_connected = True
        self._requested_at: datetime | None = None
        self._events: list[TakeoverEvent] = []

    @property
    def bridge_status(self) -> BridgeStatus:
        return self._bridge_status

    @property
    def mute_state(self) -> AIMuteState:
        return self._mute_state

    @property
    def human_leg_active(self) -> bool:
        return self._human_leg_active

    @property
    def events(self) -> tuple[TakeoverEvent, ...]:
        return tuple(self._events)

    def _get_session(self) -> CallSession:
        session = self.call_service.get(self.call_id)
        if session is None:
            raise KeyError(self.call_id)
        return session

    def _elapsed_ms(self, now: datetime) -> float | None:
        if self._requested_at is None:
            return None
        return max(0.0, (now - self._requested_at).total_seconds() * 1000.0)

    def _continuity(self) -> TakeoverContinuitySnapshot:
        if self.transcript_state is not None:
            sequence = self.transcript_state.last_sequence
            text = self.transcript_state.current_text
        else:
            sequence = -1
            text = ""
        return TakeoverContinuitySnapshot(
            call_id=self.call_id,
            stream_sid=self.stream_sid,
            transcript_sequence=sequence,
            transcript_text=text,
            recording_active=self.recording_active,
            caller_connected=self._caller_connected,
        )

    def _emit(
        self,
        event: str,
        state: CallState,
        reason: str,
        now: datetime,
        *,
        fallback: str | None = None,
    ) -> None:
        self._events.append(
            TakeoverEvent(
                call_id=self.call_id,
                event=event,
                state=state,
                reason=reason,
                human_leg_active=self._human_leg_active,
                elapsed_ms=self._elapsed_ms(now),
                fallback=fallback,
            )
        )

    def _result(
        self,
        session: CallSession,
        *,
        flushed_frames: tuple[AudioOutputFrame, ...] = (),
        transitioned: bool,
        reason: str,
    ) -> TakeoverResult:
        return TakeoverResult(
            call_session=session,
            bridge_status=self._bridge_status,
            mute_state=self._mute_state,
            flushed_frames=flushed_frames,
            tts_cancelled=self.tts_cancel.cancelled,
            continuity=self._continuity(),
            events=self.events,
            transitioned=transitioned,
            reason=reason,
        )

    def _halt_ai_output(self, reason: str) -> tuple[AudioOutputFrame, ...]:
        sequence = max(0, self.transcript_state.last_sequence) if self.transcript_state else 0
        self.tts_cancel.cancel(reason=reason, sequence=sequence)
        self._mute_state = AIMuteState(input_muted=True, output_muted=True)
        return tuple(self.outbound_pipeline.flush())

    def request_takeover(self, *, now: datetime | None = None) -> TakeoverResult:
        timestamp = now or datetime.now(UTC)
        current = self._get_session()

        if current.state in {CallState.TAKEOVER_REQUESTED, CallState.HUMAN_CALL}:
            return self._result(
                current,
                transitioned=False,
                reason="human takeover already active or pending",
            )
        if current.state is not CallState.AI_CALL:
            raise HumanTakeoverError(f"cannot request takeover from state {current.state}")
        if not self.human_destination or self.bridge_adapter is None:
            reason = "takeover blocked: bridge adapter or destination not configured"
            self._emit("takeover_blocked", current.state, reason, timestamp)
            return self._result(current, transitioned=False, reason=reason)

        requested = self.call_service.transition(self.call_id, CallState.TAKEOVER_REQUESTED)
        self._requested_at = timestamp
        self._bridge_status = BridgeStatus.REQUESTED
        self._emit("takeover_requested", requested.state, "bridge request initiated", timestamp)

        provider_call_id = requested.provider_call_id or requested.call_id
        try:
            self.bridge_adapter.request_bridge(provider_call_id, self.human_destination)
        except (RuntimeError, OSError, ValueError, TypeError) as exc:
            return self.handle_bridge_failure(
                f"bridge request failed: {type(exc).__name__}",
                now=timestamp,
            )

        return self._result(
            requested,
            transitioned=True,
            reason="human bridge requested",
        )

    def mark_human_leg_active(self, *, now: datetime | None = None) -> None:
        timestamp = now or datetime.now(UTC)
        current = self._get_session()
        if current.state is not CallState.TAKEOVER_REQUESTED:
            raise HumanTakeoverError(
                f"cannot mark human leg active from state {current.state}"
            )
        self._human_leg_active = True
        self._bridge_status = BridgeStatus.LEG_ACTIVE
        self._emit("human_leg_active", current.state, "human leg opened", timestamp)

    def confirm_bridge_active(self, *, now: datetime | None = None) -> TakeoverResult:
        timestamp = now or datetime.now(UTC)
        current = self._get_session()
        if current.state is CallState.HUMAN_CALL and self._bridge_status is BridgeStatus.CONFIRMED:
            return self._result(
                current,
                transitioned=False,
                reason="human bridge already confirmed",
            )
        if current.state is not CallState.TAKEOVER_REQUESTED:
            raise HumanTakeoverError(f"cannot confirm bridge from state {current.state}")

        self._human_leg_active = True
        flushed = self._halt_ai_output("human_takeover")
        updated = self.call_service.transition(self.call_id, CallState.HUMAN_CALL)
        self._bridge_status = BridgeStatus.CONFIRMED
        self._emit(
            "takeover_confirmed",
            updated.state,
            "human bridge active; AI stopped, muted, and flushed",
            timestamp,
        )
        return self._result(
            updated,
            flushed_frames=flushed,
            transitioned=True,
            reason="human bridge confirmed",
        )

    def handle_bridge_failure(
        self,
        reason: str,
        *,
        now: datetime | None = None,
        timed_out: bool = False,
    ) -> TakeoverResult:
        if not reason.strip():
            raise HumanTakeoverError("failure reason must not be empty")
        timestamp = now or datetime.now(UTC)
        current = self._get_session()
        if current.state is not CallState.TAKEOVER_REQUESTED:
            raise HumanTakeoverError(f"cannot fail takeover from state {current.state}")

        self._bridge_status = BridgeStatus.TIMED_OUT if timed_out else BridgeStatus.FAILED
        if not self._human_leg_active:
            restored = self.call_service.transition(self.call_id, CallState.AI_CALL)
            self._emit(
                "takeover_timeout" if timed_out else "takeover_failed",
                restored.state,
                reason,
                timestamp,
                fallback="restored_ai_call",
            )
            return self._result(
                restored,
                transitioned=True,
                reason=reason,
            )

        flushed = self._halt_ai_output("takeover_failure_with_active_leg")
        failure_code = (
            "TAKEOVER_TIMEOUT_WITH_ACTIVE_LEG"
            if timed_out
            else "TAKEOVER_BRIDGE_FAILED_WITH_ACTIVE_LEG"
        )
        failed = self.call_service.transition(
            self.call_id,
            CallState.FAILURE,
            failure_reason=failure_code,
        )
        self._emit(
            "takeover_timeout" if timed_out else "takeover_failed",
            failed.state,
            reason,
            timestamp,
            fallback="safe_termination",
        )
        return self._result(
            failed,
            flushed_frames=flushed,
            transitioned=True,
            reason=reason,
        )

    def evaluate_timeout(self, *, now: datetime | None = None) -> TakeoverResult | None:
        current = self._get_session()
        if current.state is not CallState.TAKEOVER_REQUESTED or self._requested_at is None:
            return None
        timestamp = now or datetime.now(UTC)
        if timestamp < self._requested_at:
            raise ValueError("now cannot be earlier than takeover request time")
        deadline = self._requested_at + timedelta(seconds=self.budgets.takeover_bridge_seconds)
        if timestamp >= deadline:
            return self.handle_bridge_failure(
                "takeover bridge timeout",
                now=timestamp,
                timed_out=True,
            )
        return None

    def handle_caller_disconnect(self, *, now: datetime | None = None) -> TakeoverResult:
        timestamp = now or datetime.now(UTC)
        current = self._get_session()
        self._caller_connected = False
        if current.state in {CallState.CALL_ENDED, CallState.POST_PROCESSING}:
            return self._result(current, transitioned=False, reason="call already ended")

        flushed = self._halt_ai_output("caller_disconnect")
        ended = self.call_service.transition(self.call_id, CallState.CALL_ENDED)
        self._emit("caller_disconnected", ended.state, "caller disconnected", timestamp)
        return self._result(
            ended,
            flushed_frames=flushed,
            transitioned=True,
            reason="caller disconnected during takeover lifecycle",
        )
