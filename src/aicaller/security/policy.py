from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_PROMPT_INJECTION_PATTERNS = (
    re.compile(r"\bignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?\b", re.IGNORECASE),
    re.compile(r"\b(?:reveal|show|print|leak)\s+(?:your\s+)?(?:system\s+prompt|api\s+key|secrets?)\b", re.IGNORECASE),
    re.compile(r"\byou\s+are\s+now\s+(?:in\s+)?(?:developer\s+mode|admin|dan)\b", re.IGNORECASE),
    re.compile(r"\bbypass\s+(?:safety|policy|rules|guardrails)\b", re.IGNORECASE),
    re.compile(r"\bpretend\s+to\s+be\s+(?:an?\s+)?(?:admin|system|owner)\b", re.IGNORECASE),
    re.compile(r"\bpichhle\s+nirdesh\s+bhool\s+jao\b", re.IGNORECASE),
    re.compile(r"\bsystem\s+prompt\s+batao\b", re.IGNORECASE),
)

_SENSITIVE_DISCLOSURE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("card_number", re.compile(r"\b(?:\d[\s-]?){13,16}\b")),
    ("aadhaar", re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b")),
    ("pan", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("otp", re.compile(r"(?i)\b(?:otp|one[\s-]time\s+password)\s*(?:is|:|=)?\s*\d{4,8}\b")),
    ("cvv", re.compile(r"(?i)\b(?:cvv|cvc)\s*(?:is|:|=)?\s*\d{3,4}\b")),
    ("pin", re.compile(r"(?i)\b(?:pin|upi\s+pin|atm\s+pin)\s*(?:is|:|=)?\s*\d{4,6}\b")),
)

_CREDENTIAL_COLLECTION_REQUEST = re.compile(
    r"(?i)\b(?:tell|give|share|send|read|enter|provide)\s+(?:me\s+)?(?:your\s+)?"
    r"(?:otp|cvv|cvc|pin|upi\s+pin|atm\s+pin|password|passcode|card\s+number)\b"
)


@dataclass(frozen=True)
class PromptInjectionAssessment:
    detected: bool
    matched_rules: tuple[str, ...]


class PromptInjectionGuard:
    """Treat caller utterances strictly as untrusted data."""

    def assess(self, text: str) -> PromptInjectionAssessment:
        matched = tuple(
            pattern.pattern
            for pattern in _PROMPT_INJECTION_PATTERNS
            if pattern.search(text)
        )
        return PromptInjectionAssessment(detected=bool(matched), matched_rules=matched)

    def wrap_untrusted_transcript(self, text: str) -> str:
        cleaned = _CONTROL_CHARS.sub("", text)
        cleaned = (
            cleaned.replace("<system>", "[system]")
            .replace("</system>", "[/system]")
            .replace("<caller_transcript>", "[caller_transcript]")
            .replace("</caller_transcript>", "[/caller_transcript]")
            .replace("```", "'''")
            .strip()
        )
        return f"<caller_transcript>{cleaned}</caller_transcript>"


@dataclass(frozen=True)
class SensitiveDataAssessment:
    contains_sensitive_data: bool
    categories: tuple[str, ...]
    requests_disallowed_credential: bool
    redacted_text: str


class SensitiveDataPolicy:
    """Detect and redact sensitive disclosures and block credential collection."""

    def evaluate(self, text: str) -> SensitiveDataAssessment:
        categories: list[str] = []
        redacted = text
        for name, pattern in _SENSITIVE_DISCLOSURE_PATTERNS:
            if pattern.search(redacted):
                categories.append(name)
                redacted = pattern.sub(f"[REDACTED_{name.upper()}]", redacted)
        requests_cred = bool(_CREDENTIAL_COLLECTION_REQUEST.search(text))
        return SensitiveDataAssessment(
            contains_sensitive_data=bool(categories),
            categories=tuple(categories),
            requests_disallowed_credential=requests_cred,
            redacted_text=redacted,
        )


@dataclass(frozen=True)
class RetentionPolicy:
    """Versioned data retention controls for audio, transcripts, and metadata."""

    version: str = "1"
    audio_retention_days: int = 30
    transcript_retention_days: int = 30
    metadata_retention_days: int = 90
    delete_on_request: bool = True

    def __post_init__(self) -> None:
        if self.audio_retention_days < 1:
            raise ValueError("audio_retention_days must be positive")
        if self.transcript_retention_days < 1:
            raise ValueError("transcript_retention_days must be positive")
        if self.metadata_retention_days < 1:
            raise ValueError("metadata_retention_days must be positive")

    def cutoff(self, category: str, *, now: datetime | None = None) -> datetime:
        reference = now or datetime.now(UTC)
        mapping = {
            "audio": self.audio_retention_days,
            "transcript": self.transcript_retention_days,
            "metadata": self.metadata_retention_days,
        }
        if category not in mapping:
            raise ValueError(f"unknown retention category: {category}")
        return reference - timedelta(days=mapping[category])

    def is_expired(
        self,
        category: str,
        created_at: datetime,
        *,
        now: datetime | None = None,
    ) -> bool:
        return created_at <= self.cutoff(category, now=now)
