from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from aicaller.domain.call import CallState
from aicaller.services.whisper_coach import CoachMode


class ConnectionState(StrEnum):
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    DISCONNECTED = "disconnected"


@dataclass(frozen=True)
class DashboardSignalScores:
    intent: str = "UNKNOWN"
    confidence: float = 0.0
    urgency_score: float = 0.0
    spam_score: float = 0.0
    human_request_score: float = 0.0
    routing_action: str = "CONTINUE_AI"
    routing_reason: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "intent": self.intent,
            "confidence": round(self.confidence, 4),
            "urgency_score": round(self.urgency_score, 4),
            "spam_score": round(self.spam_score, 4),
            "human_request_score": round(self.human_request_score, 4),
            "routing_action": self.routing_action,
            "routing_reason": self.routing_reason,
        }


@dataclass(frozen=True)
class DashboardTranscriptEntry:
    sequence: int
    text: str
    is_final: bool
    language: str | None = None
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_dict(self) -> dict[str, object]:
        return {
            "sequence": self.sequence,
            "text": self.text,
            "is_final": self.is_final,
            "language": self.language,
            "timestamp": self.timestamp,
        }


@dataclass(frozen=True)
class DashboardCoachView:
    mode: CoachMode = CoachMode.OFF
    human_to_caller_muted: bool = True
    caller_to_human_enabled: bool = False
    suggestions: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode.value,
            "human_to_caller_muted": self.human_to_caller_muted,
            "caller_to_human_enabled": self.caller_to_human_enabled,
            "coach_to_caller_enabled": False,
            "suggestions": list(self.suggestions),
        }


@dataclass(frozen=True)
class ActiveCallView:
    call_id: str
    caller_number: str | None
    caller_label: str | None
    stream_sid: str | None
    state: CallState
    connection_status: ConnectionState
    signals: DashboardSignalScores
    transcript: tuple[DashboardTranscriptEntry, ...]
    coach: DashboardCoachView
    started_at: str
    updated_at: str
    last_error: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "call_id": self.call_id,
            "caller_number": self.caller_number,
            "caller_label": self.caller_label,
            "stream_sid": self.stream_sid,
            "state": self.state.value,
            "connection_status": self.connection_status.value,
            "signals": self.signals.to_dict(),
            "transcript": [entry.to_dict() for entry in self.transcript],
            "coach": self.coach.to_dict(),
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "last_error": self.last_error,
        }


_TERMINAL_STATES = frozenset({CallState.CALL_ENDED, CallState.POST_PROCESSING})


class LiveCallRegistry:
    """In-memory live dashboard state store with bounded history and WS fan-out."""

    def __init__(self, *, max_transcript_entries: int = 100) -> None:
        if max_transcript_entries < 1:
            raise ValueError("max_transcript_entries must be positive")
        self.max_transcript_entries = max_transcript_entries
        self._calls: dict[str, ActiveCallView] = {}
        self._subscribers: set[asyncio.Queue[dict[str, object]]] = set()

    def _now_iso(self) -> str:
        return datetime.now(UTC).isoformat()

    def _notify(self) -> None:
        if not self._subscribers:
            return
        payload = self.snapshot_payload()
        for queue in list(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                continue

    def subscribe(self, *, maxsize: int = 16) -> asyncio.Queue[dict[str, object]]:
        queue: asyncio.Queue[dict[str, object]] = asyncio.Queue(maxsize=maxsize)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, object]]) -> None:
        self._subscribers.discard(queue)

    def clear(self) -> None:
        self._calls.clear()
        self._notify()

    def upsert_call(
        self,
        call_id: str,
        *,
        state: CallState,
        caller_number: str | None = None,
        caller_label: str | None = None,
        stream_sid: str | None = None,
        connection_status: ConnectionState | None = None,
        last_error: str | None = None,
    ) -> ActiveCallView:
        now = self._now_iso()
        existing = self._calls.get(call_id)
        if existing is None:
            view = ActiveCallView(
                call_id=call_id,
                caller_number=caller_number,
                caller_label=caller_label,
                stream_sid=stream_sid,
                state=state,
                connection_status=connection_status or ConnectionState.CONNECTED,
                signals=DashboardSignalScores(),
                transcript=(),
                coach=DashboardCoachView(),
                started_at=now,
                updated_at=now,
                last_error=last_error,
            )
        else:
            view = ActiveCallView(
                call_id=call_id,
                caller_number=caller_number if caller_number is not None else existing.caller_number,
                caller_label=caller_label if caller_label is not None else existing.caller_label,
                stream_sid=stream_sid if stream_sid is not None else existing.stream_sid,
                state=state,
                connection_status=(
                    connection_status
                    if connection_status is not None
                    else existing.connection_status
                ),
                signals=existing.signals,
                transcript=existing.transcript,
                coach=existing.coach,
                started_at=existing.started_at,
                updated_at=now,
                last_error=last_error if last_error is not None else existing.last_error,
            )
        self._calls[call_id] = view
        self._notify()
        return view

    def record_transcript(
        self,
        call_id: str,
        *,
        text: str,
        is_final: bool,
        sequence: int,
        language: str | None = None,
    ) -> ActiveCallView:
        existing = self._calls.get(call_id)
        if existing is None:
            raise KeyError(call_id)
        entry = DashboardTranscriptEntry(
            sequence=sequence,
            text=text.strip(),
            is_final=is_final,
            language=language,
            timestamp=self._now_iso(),
        )
        entries = [item for item in existing.transcript if item.is_final]
        entries.append(entry)
        bounded = tuple(entries[-self.max_transcript_entries :])
        updated = ActiveCallView(
            call_id=existing.call_id,
            caller_number=existing.caller_number,
            caller_label=existing.caller_label,
            stream_sid=existing.stream_sid,
            state=existing.state,
            connection_status=existing.connection_status,
            signals=existing.signals,
            transcript=bounded,
            coach=existing.coach,
            started_at=existing.started_at,
            updated_at=self._now_iso(),
            last_error=existing.last_error,
        )
        self._calls[call_id] = updated
        self._notify()
        return updated

    def update_signals(self, call_id: str, signals: DashboardSignalScores) -> ActiveCallView:
        existing = self._calls.get(call_id)
        if existing is None:
            raise KeyError(call_id)
        updated = ActiveCallView(
            call_id=existing.call_id,
            caller_number=existing.caller_number,
            caller_label=existing.caller_label,
            stream_sid=existing.stream_sid,
            state=existing.state,
            connection_status=existing.connection_status,
            signals=signals,
            transcript=existing.transcript,
            coach=existing.coach,
            started_at=existing.started_at,
            updated_at=self._now_iso(),
            last_error=existing.last_error,
        )
        self._calls[call_id] = updated
        self._notify()
        return updated

    def update_coach_state(
        self,
        call_id: str,
        *,
        mode: CoachMode,
        human_to_caller_muted: bool,
        caller_to_human_enabled: bool,
        suggestions: Iterable[str] | None = None,
    ) -> ActiveCallView:
        existing = self._calls.get(call_id)
        if existing is None:
            raise KeyError(call_id)
        suggestion_tuple = (
            tuple(suggestions) if suggestions is not None else existing.coach.suggestions
        )
        updated = ActiveCallView(
            call_id=existing.call_id,
            caller_number=existing.caller_number,
            caller_label=existing.caller_label,
            stream_sid=existing.stream_sid,
            state=existing.state,
            connection_status=existing.connection_status,
            signals=existing.signals,
            transcript=existing.transcript,
            coach=DashboardCoachView(
                mode=mode,
                human_to_caller_muted=human_to_caller_muted,
                caller_to_human_enabled=caller_to_human_enabled,
                suggestions=suggestion_tuple,
            ),
            started_at=existing.started_at,
            updated_at=self._now_iso(),
            last_error=existing.last_error,
        )
        self._calls[call_id] = updated
        self._notify()
        return updated

    def set_error(self, call_id: str, message: str | None) -> ActiveCallView:
        existing = self._calls.get(call_id)
        if existing is None:
            raise KeyError(call_id)
        updated = ActiveCallView(
            call_id=existing.call_id,
            caller_number=existing.caller_number,
            caller_label=existing.caller_label,
            stream_sid=existing.stream_sid,
            state=existing.state,
            connection_status=existing.connection_status,
            signals=existing.signals,
            transcript=existing.transcript,
            coach=existing.coach,
            started_at=existing.started_at,
            updated_at=self._now_iso(),
            last_error=message,
        )
        self._calls[call_id] = updated
        self._notify()
        return updated

    def get_call(self, call_id: str) -> ActiveCallView | None:
        return self._calls.get(call_id)

    def list_calls(self) -> list[ActiveCallView]:
        return sorted(
            self._calls.values(),
            key=lambda view: (view.state in _TERMINAL_STATES, view.updated_at),
            reverse=False,
        )

    def snapshot_payload(self) -> dict[str, object]:
        calls = self.list_calls()
        active_first = sorted(
            calls,
            key=lambda view: (0 if view.state not in _TERMINAL_STATES else 1, view.updated_at),
        )
        return {
            "type": "dashboard.snapshot",
            "generated_at": self._now_iso(),
            "active_count": sum(1 for view in calls if view.state not in _TERMINAL_STATES),
            "calls": [view.to_dict() for view in active_first],
        }


live_dashboard_registry = LiveCallRegistry()
