from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from aicaller.ai.classification import CallerClassifier

_VALID_DTMF_DIGIT = re.compile(r"^[0-9*#A-D]$", re.IGNORECASE)
_IVR_PRESS_PATTERN = re.compile(
    r"\b(?:press|dial)\s+(?:[0-9]|one|two|three|four|five|six|seven|eight|nine|zero|star|hash)\b",
    re.IGNORECASE,
)


class AutomatedCallerError(ValueError):
    """Raised when automated caller configuration or DTMF input is invalid."""


class CallerKind(StrEnum):
    HUMAN = "HUMAN"
    IVR = "IVR"
    VOICEMAIL = "VOICEMAIL"
    SPAM = "SPAM"
    UNKNOWN = "UNKNOWN"


class AutomatedCallerAction(StrEnum):
    CONTINUE_AI = "CONTINUE_AI"
    LEAVE_MESSAGE = "LEAVE_MESSAGE"
    HANG_UP = "HANG_UP"
    SEND_DTMF = "SEND_DTMF"
    ESCALATE_HUMAN = "ESCALATE_HUMAN"
    SCREEN_SILENTLY = "SCREEN_SILENTLY"


@dataclass(frozen=True)
class AutomatedCallerPolicy:
    """Configurable actions and thresholds for automated-caller handling."""

    human_action: AutomatedCallerAction = AutomatedCallerAction.CONTINUE_AI
    ivr_action: AutomatedCallerAction = AutomatedCallerAction.CONTINUE_AI
    voicemail_action: AutomatedCallerAction = AutomatedCallerAction.LEAVE_MESSAGE
    spam_action: AutomatedCallerAction = AutomatedCallerAction.SCREEN_SILENTLY
    unknown_action: AutomatedCallerAction = AutomatedCallerAction.CONTINUE_AI
    ivr_threshold: float = 0.70
    voicemail_threshold: float = 0.70
    spam_threshold: float = 0.80
    max_dtmf_buffer: int = 16

    def __post_init__(self) -> None:
        for name, value in (
            ("ivr_threshold", self.ivr_threshold),
            ("voicemail_threshold", self.voicemail_threshold),
            ("spam_threshold", self.spam_threshold),
        ):
            if not 0.0 <= value <= 1.0:
                raise AutomatedCallerError(f"{name} must be between 0 and 1")
        if self.max_dtmf_buffer < 1:
            raise AutomatedCallerError("max_dtmf_buffer must be positive")

    def action_for(self, kind: CallerKind) -> AutomatedCallerAction:
        mapping = {
            CallerKind.HUMAN: self.human_action,
            CallerKind.IVR: self.ivr_action,
            CallerKind.VOICEMAIL: self.voicemail_action,
            CallerKind.SPAM: self.spam_action,
            CallerKind.UNKNOWN: self.unknown_action,
        }
        return mapping[kind]


@dataclass(frozen=True)
class AutomatedCallerDecision:
    kind: CallerKind
    confidence: float
    action: AutomatedCallerAction
    reason: str
    dtmf_digits: tuple[str, ...] = ()
    requires_confirmation: bool = False


class DTMFTracker:
    """Validated bounded tracker for DTMF digits observed on one stream."""

    def __init__(self, *, max_digits: int = 16) -> None:
        if max_digits < 1:
            raise AutomatedCallerError("max_digits must be positive")
        self.max_digits = max_digits
        self._digits: list[str] = []

    def record(self, digit: str) -> str:
        normalized = digit.strip().upper()
        if not _VALID_DTMF_DIGIT.match(normalized):
            raise AutomatedCallerError(f"invalid DTMF digit: {digit!r}")
        self._digits.append(normalized)
        if len(self._digits) > self.max_digits:
            self._digits = self._digits[-self.max_digits :]
        return normalized

    @property
    def digits(self) -> tuple[str, ...]:
        return tuple(self._digits)

    @property
    def sequence_str(self) -> str:
        return "".join(self._digits)

    def clear(self) -> None:
        self._digits.clear()


class AutomatedCallerDetector:
    """Deterministic Hindi/English detector for human, IVR, voicemail, and spam."""

    _VOICEMAIL_PHRASES = (
        "leave a message",
        "leave your message",
        "after the beep",
        "after the tone",
        "record your message",
        "not available to take your call",
        "mailbox is full",
        "voicemail",
        "beep ke baad",
        "sandesh chhodein",
        "sandesh record",
        "बीप के बाद",
        "संदेश छोड़ें",
    )
    _IVR_PHRASES = (
        "for english",
        "for hindi",
        "main menu",
        "automated message",
        "automated call",
        "customer care menu",
        "stay on the line",
        "hindi ke liye",
        "english ke liye",
        "menu mein wapas",
        "हिंदी के लिए",
        "मुख्य मेनू",
    )

    def __init__(
        self,
        policy: AutomatedCallerPolicy | None = None,
        classifier: CallerClassifier | None = None,
    ) -> None:
        self.policy = policy or AutomatedCallerPolicy()
        self.classifier = classifier or CallerClassifier()

    @staticmethod
    def _matches_any(normalized: str, phrases: tuple[str, ...]) -> bool:
        for phrase in phrases:
            folded = phrase.casefold()
            if folded.isascii():
                pattern = re.compile(rf"(?<![a-z0-9_]){re.escape(folded)}(?![a-z0-9_])")
                if pattern.search(normalized):
                    return True
            elif folded in normalized:
                return True
        return False

    def detect(
        self,
        transcript: str | None,
        *,
        dtmf_digits: tuple[str, ...] = (),
    ) -> AutomatedCallerDecision:
        cleaned = " ".join((transcript or "").casefold().split())
        has_dtmf = bool(dtmf_digits)

        if cleaned and self._matches_any(cleaned, self._VOICEMAIL_PHRASES):
            score = 0.90
            if score >= self.policy.voicemail_threshold:
                return AutomatedCallerDecision(
                    kind=CallerKind.VOICEMAIL,
                    confidence=score,
                    action=self.policy.action_for(CallerKind.VOICEMAIL),
                    reason="voicemail prompt phrase matched",
                    dtmf_digits=dtmf_digits,
                )

        ivr_phrase_match = bool(
            cleaned
            and (
                self._matches_any(cleaned, self._IVR_PHRASES)
                or _IVR_PRESS_PATTERN.search(cleaned)
            )
        )
        if ivr_phrase_match or has_dtmf:
            score = 0.88 if ivr_phrase_match else 0.72
            if score >= self.policy.ivr_threshold:
                reason = (
                    "IVR menu prompt matched"
                    if ivr_phrase_match
                    else "DTMF digits observed on call stream"
                )
                return AutomatedCallerDecision(
                    kind=CallerKind.IVR,
                    confidence=score,
                    action=self.policy.action_for(CallerKind.IVR),
                    reason=reason,
                    dtmf_digits=dtmf_digits,
                )

        if not cleaned:
            return AutomatedCallerDecision(
                kind=CallerKind.UNKNOWN,
                confidence=0.0,
                action=self.policy.action_for(CallerKind.UNKNOWN),
                reason="no transcript or DTMF signals observed",
                dtmf_digits=dtmf_digits,
            )

        classification = self.classifier.classify(cleaned)
        if (
            classification.spam_score >= self.policy.spam_threshold
            and classification.urgency_score < self.classifier.thresholds.urgent
            and classification.human_request_score < self.classifier.thresholds.human_request
        ):
            action = self.policy.action_for(CallerKind.SPAM)
            return AutomatedCallerDecision(
                kind=CallerKind.SPAM,
                confidence=classification.spam_score,
                action=action,
                reason="spam indicators matched without urgency or human request",
                dtmf_digits=dtmf_digits,
                requires_confirmation=(
                    action is AutomatedCallerAction.HANG_UP and classification.spam_score < 0.95
                ),
            )

        return AutomatedCallerDecision(
            kind=CallerKind.HUMAN,
            confidence=0.75,
            action=self.policy.action_for(CallerKind.HUMAN),
            reason="caller speech shows no automated markers",
            dtmf_digits=dtmf_digits,
        )
