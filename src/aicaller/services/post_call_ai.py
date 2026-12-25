from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from aicaller.ai.classification import CallerClassifier
from aicaller.ai.intent import CallIntent
from aicaller.domain.call import CallState
from aicaller.security.policy import PromptInjectionGuard, SensitiveDataPolicy
from aicaller.services.call_service import CallService
from aicaller.services.recording_transcript import (
    StoredTranscript,
    TranscriptSegmentInput,
)

_CALLBACK_PATTERN = re.compile(
    r"\b(?:call\s+(?:me\s+)?back|callback|ring\s+me\s+back|wapas\s+call)\b",
    re.IGNORECASE,
)
_MEETING_PATTERN = re.compile(
    r"\b(?:appointment|meeting|schedule|reschedule|book\s+(?:a\s+)?slot|time\s+confirm)\b",
    re.IGNORECASE,
)
_DETAILS_PATTERN = re.compile(
    r"\b(?:send\s+(?:me\s+)?(?:details|invoice|link|address)|email\s+me|whatsapp|details\s+bhejo)\b",
    re.IGNORECASE,
)
_DUE_HINT_PATTERN = re.compile(
    r"\b(?:today|tomorrow|tonight|this\s+evening|monday|tuesday|wednesday|thursday|friday|saturday|sunday|kal|aaj)\b",
    re.IGNORECASE,
)


class PostCallAIError(ValueError):
    """Raised when post-call transcript finalization or output validation fails."""


class ActionKind(StrEnum):
    CALLBACK = "CALLBACK"
    SCHEDULE_MEETING = "SCHEDULE_MEETING"
    SEND_DETAILS = "SEND_DETAILS"
    ESCALATE_HUMAN = "ESCALATE_HUMAN"
    FOLLOW_UP = "FOLLOW_UP"
    BLOCK_REVIEW = "BLOCK_REVIEW"


class ExtractedAction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: ActionKind
    description: str = Field(min_length=1, max_length=300)
    requires_confirmation: bool = True
    due_hint: str | None = Field(default=None, max_length=80)
    confidence: float = Field(ge=0.0, le=1.0)


class PostCallAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    call_id: str = Field(min_length=1, max_length=128)
    transcript_id: str = Field(min_length=1, max_length=128)
    summary: str = Field(min_length=1, max_length=600)
    intent: CallIntent
    urgency_score: float = Field(ge=0.0, le=1.0)
    is_urgent: bool
    spam_score: float = Field(ge=0.0, le=1.0)
    human_request_score: float = Field(ge=0.0, le=1.0)
    actions: list[ExtractedAction] = Field(default_factory=list, max_length=10)
    prompt_injection_detected: bool = False
    redacted_segment_count: int = Field(default=0, ge=0)
    generated_at: datetime


def validate_post_call_output(payload: dict[str, object]) -> PostCallAnalysis:
    """Validate structured post-call AI output against the strict schema."""
    try:
        return PostCallAnalysis.model_validate(payload)
    except ValidationError as exc:
        raise PostCallAIError(f"invalid post-call analysis output: {exc.error_count()} errors") from exc


@dataclass(frozen=True)
class FinalizedSegment:
    speaker: str
    text: str
    sequence: int
    redacted: bool
    language: str | None = None


@dataclass(frozen=True)
class FinalizedTranscript:
    call_id: str
    transcript_id: str
    segments: tuple[FinalizedSegment, ...]
    caller_text: str
    full_text: str
    prompt_injection_detected: bool
    redacted_segment_count: int


class PostCallLLMProvider(Protocol):
    """Optional external LLM analyzer whose output must pass strict validation."""

    def analyze(self, transcript: FinalizedTranscript) -> dict[str, object]: ...


class PostCallAnalyzer:
    """Deterministic post-call finalizer, summarizer, classifier, and action extractor."""

    def __init__(
        self,
        *,
        classifier: CallerClassifier | None = None,
        sensitive_policy: SensitiveDataPolicy | None = None,
        injection_guard: PromptInjectionGuard | None = None,
        llm_provider: PostCallLLMProvider | None = None,
    ) -> None:
        self.classifier = classifier or CallerClassifier()
        self.sensitive_policy = sensitive_policy or SensitiveDataPolicy()
        self.injection_guard = injection_guard or PromptInjectionGuard()
        self.llm_provider = llm_provider

    def finalize_transcript(
        self,
        *,
        call_id: str,
        transcript_id: str,
        segments: Sequence[TranscriptSegmentInput],
        redact_sensitive: bool = True,
    ) -> FinalizedTranscript:
        if not call_id.strip():
            raise PostCallAIError("call_id is required")
        if not transcript_id.strip():
            raise PostCallAIError("transcript_id is required")

        last_sequence = -1
        finalized: list[FinalizedSegment] = []
        caller_lines: list[str] = []
        full_lines: list[str] = []
        injection_detected = False
        redacted_count = 0

        for segment in segments:
            if segment.sequence <= last_sequence:
                raise PostCallAIError("transcript sequence must strictly increase")
            cleaned = " ".join(segment.text.split())
            if not cleaned:
                continue
            last_sequence = segment.sequence

            if segment.speaker.lower() == "caller" and self.injection_guard.assess(cleaned).detected:
                injection_detected = True

            redacted = False
            if redact_sensitive:
                assessment = self.sensitive_policy.evaluate(cleaned)
                if assessment.contains_sensitive_data:
                    cleaned = assessment.redacted_text
                    redacted = True
                    redacted_count += 1

            finalized.append(
                FinalizedSegment(
                    speaker=segment.speaker,
                    text=cleaned,
                    sequence=segment.sequence,
                    redacted=redacted,
                    language=segment.language,
                )
            )
            full_lines.append(f"{segment.speaker}: {cleaned}")
            if segment.speaker.lower() == "caller":
                caller_lines.append(cleaned)

        return FinalizedTranscript(
            call_id=call_id,
            transcript_id=transcript_id,
            segments=tuple(finalized),
            caller_text=" ".join(caller_lines),
            full_text="\n".join(full_lines),
            prompt_injection_detected=injection_detected,
            redacted_segment_count=redacted_count,
        )

    def finalize_stored_transcript(
        self,
        stored: StoredTranscript,
    ) -> FinalizedTranscript:
        inputs = tuple(
            TranscriptSegmentInput(
                speaker=seg.speaker,
                text=seg.text,
                sequence=seg.sequence,
                language=seg.language,
            )
            for seg in stored.segments
        )
        return self.finalize_transcript(
            call_id=stored.call_id,
            transcript_id=stored.transcript_id,
            segments=inputs,
            redact_sensitive=True,
        )

    def _extract_actions(
        self,
        caller_text: str,
        *,
        is_urgent: bool,
        human_requested: bool,
        is_spam: bool,
    ) -> list[ExtractedAction]:
        due_match = _DUE_HINT_PATTERN.search(caller_text)
        due_hint = due_match.group(0).lower() if due_match else None
        actions: list[ExtractedAction] = []

        if is_urgent:
            actions.append(
                ExtractedAction(
                    kind=ActionKind.ESCALATE_HUMAN,
                    description="Urgent call requires immediate human follow-up.",
                    requires_confirmation=True,
                    due_hint=due_hint,
                    confidence=0.90,
                )
            )
        elif human_requested:
            actions.append(
                ExtractedAction(
                    kind=ActionKind.ESCALATE_HUMAN,
                    description="Caller explicitly asked to speak with a human.",
                    requires_confirmation=True,
                    due_hint=due_hint,
                    confidence=0.90,
                )
            )

        if caller_text and _CALLBACK_PATTERN.search(caller_text):
            actions.append(
                ExtractedAction(
                    kind=ActionKind.CALLBACK,
                    description="Return the caller's phone call.",
                    requires_confirmation=True,
                    due_hint=due_hint,
                    confidence=0.80,
                )
            )
        if caller_text and _MEETING_PATTERN.search(caller_text):
            actions.append(
                ExtractedAction(
                    kind=ActionKind.SCHEDULE_MEETING,
                    description="Review or confirm the requested appointment/meeting.",
                    requires_confirmation=True,
                    due_hint=due_hint,
                    confidence=0.78,
                )
            )
        if caller_text and _DETAILS_PATTERN.search(caller_text):
            actions.append(
                ExtractedAction(
                    kind=ActionKind.SEND_DETAILS,
                    description="Send the requested details or invoice to the caller.",
                    requires_confirmation=True,
                    due_hint=due_hint,
                    confidence=0.75,
                )
            )
        if is_spam and not is_urgent and not human_requested:
            actions.append(
                ExtractedAction(
                    kind=ActionKind.BLOCK_REVIEW,
                    description="Review caller for potential spam blocking.",
                    requires_confirmation=True,
                    confidence=0.85,
                )
            )
        return actions[:10]

    @staticmethod
    def _build_summary(
        transcript: FinalizedTranscript,
        *,
        intent: CallIntent,
        is_urgent: bool,
        action_count: int,
    ) -> str:
        if not transcript.caller_text:
            return f"No caller speech captured (intent: {intent.value})."
        snippet = transcript.caller_text
        if len(snippet) > 360:
            snippet = snippet[:357].rstrip() + "..."
        urgency_note = " Flagged urgent." if is_urgent else ""
        action_note = f" Extracted {action_count} action(s)." if action_count else ""
        return f"Intent: {intent.value}.{urgency_note} Caller said: {snippet}{action_note}"[:600]

    def analyze(
        self,
        transcript: FinalizedTranscript,
        *,
        call_service: CallService | None = None,
        now: datetime | None = None,
    ) -> PostCallAnalysis:
        timestamp = now or datetime.now(UTC)
        if call_service is not None:
            session = call_service.get(transcript.call_id)
            if session is not None and session.state is CallState.CALL_ENDED:
                call_service.transition(transcript.call_id, CallState.POST_PROCESSING)

        if self.llm_provider is not None:
            raw_output = self.llm_provider.analyze(transcript)
            return validate_post_call_output(raw_output)

        if transcript.caller_text:
            classification = self.classifier.classify(transcript.caller_text)
        else:
            classification = None

        intent = classification.intent if classification else CallIntent.UNKNOWN
        urgency_score = classification.urgency_score if classification else 0.0
        spam_score = classification.spam_score if classification else 0.0
        human_score = classification.human_request_score if classification else 0.0
        is_urgent = urgency_score >= self.classifier.thresholds.urgent
        human_requested = human_score >= self.classifier.thresholds.human_request
        is_spam = spam_score >= self.classifier.thresholds.spam

        actions = self._extract_actions(
            transcript.caller_text,
            is_urgent=is_urgent,
            human_requested=human_requested,
            is_spam=is_spam,
        )
        summary = self._build_summary(
            transcript,
            intent=intent,
            is_urgent=is_urgent,
            action_count=len(actions),
        )
        payload: dict[str, object] = {
            "call_id": transcript.call_id,
            "transcript_id": transcript.transcript_id,
            "summary": summary,
            "intent": intent.value,
            "urgency_score": urgency_score,
            "is_urgent": is_urgent,
            "spam_score": spam_score,
            "human_request_score": human_score,
            "actions": [action.model_dump() for action in actions],
            "prompt_injection_detected": transcript.prompt_injection_detected,
            "redacted_segment_count": transcript.redacted_segment_count,
            "generated_at": timestamp,
        }
        return validate_post_call_output(payload)
