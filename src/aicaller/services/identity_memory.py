from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from aicaller.ai.intent import CallIntent

_STRIP_SEPARATORS = re.compile(r"[\s\-().]+")
_E164_DIGITS = re.compile(r"^\+[1-9]\d{6,14}$")


class IdentityMemoryError(ValueError):
    """Raised when identity, contact, memory, or history input is invalid."""


class IdentityPrivacyError(IdentityMemoryError):
    """Raised when an operation violates the local contact privacy boundary."""


class CallerIdentityStatus(StrEnum):
    KNOWN = "KNOWN"
    UNKNOWN = "UNKNOWN"
    ANONYMOUS = "ANONYMOUS"


def normalize_phone_number(
    raw: str,
    *,
    default_country_code: str = "+91",
) -> str:
    """Normalize a phone number into canonical E.164 format.

    Strips whitespace and common punctuation. Bare 10-digit numbers are
    prefixed with ``default_country_code`` (India ``+91`` by default).
    """
    cleaned = _STRIP_SEPARATORS.sub("", raw.strip())
    if not cleaned:
        raise IdentityMemoryError("phone number must not be empty")
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    elif not cleaned.startswith("+") and len(cleaned) == 10 and cleaned.isdigit():
        if not default_country_code.startswith("+"):
            raise IdentityMemoryError("default_country_code must start with '+'")
        cleaned = f"{default_country_code}{cleaned}"
    elif not cleaned.startswith("+") and cleaned.isdigit():
        cleaned = f"+{cleaned}"

    if not _E164_DIGITS.match(cleaned):
        raise IdentityMemoryError("invalid phone number format")
    return cleaned


@dataclass(frozen=True)
class ContactRecord:
    """Local-only contact entry protected by the contact privacy boundary."""

    contact_id: str
    display_name: str
    phone_number: str
    tags: tuple[str, ...] = ()
    is_vip: bool = False
    allow_external_export: bool = False

    def __post_init__(self) -> None:
        if not self.contact_id.strip():
            raise IdentityMemoryError("contact_id is required")
        if not self.display_name.strip():
            raise IdentityMemoryError("display_name is required")
        normalized = normalize_phone_number(self.phone_number)
        object.__setattr__(self, "phone_number", normalized)


class LocalContactBook:
    """Local-only contact store that refuses unapproved external exports."""

    def __init__(self) -> None:
        self._by_number: dict[str, ContactRecord] = {}

    def upsert(self, contact: ContactRecord) -> ContactRecord:
        self._by_number[contact.phone_number] = contact
        return contact

    def lookup(self, phone_number: str | None) -> ContactRecord | None:
        if not phone_number or not phone_number.strip():
            return None
        try:
            normalized = normalize_phone_number(phone_number)
        except IdentityMemoryError:
            return None
        return self._by_number.get(normalized)

    def delete(self, phone_number: str) -> bool:
        normalized = normalize_phone_number(phone_number)
        return self._by_number.pop(normalized, None) is not None

    def export_external(
        self,
        phone_number: str,
        *,
        strict: bool = False,
    ) -> dict[str, object]:
        """Return only fields approved for leaving the local contact boundary."""
        contact = self.lookup(phone_number)
        if contact is None:
            return {"known": False, "caller_status": CallerIdentityStatus.UNKNOWN.value}
        if not contact.allow_external_export:
            if strict:
                raise IdentityPrivacyError(
                    "contact record is local-only and cannot be exported externally"
                )
            return {
                "known": True,
                "caller_status": CallerIdentityStatus.KNOWN.value,
                "is_vip": contact.is_vip,
            }
        return {
            "known": True,
            "caller_status": CallerIdentityStatus.KNOWN.value,
            "contact_id": contact.contact_id,
            "display_name": contact.display_name,
            "phone_number": contact.phone_number,
            "is_vip": contact.is_vip,
            "tags": list(contact.tags),
        }


@dataclass(frozen=True)
class CallerInteractionMetadata:
    """Metadata summary of a completed caller interaction."""

    call_id: str
    phone_number: str
    intent: CallIntent
    outcome: str
    timestamp: datetime
    duration_seconds: float | None = None
    summary: str | None = None

    def __post_init__(self) -> None:
        if not self.call_id.strip():
            raise IdentityMemoryError("call_id is required")
        if not self.outcome.strip():
            raise IdentityMemoryError("outcome is required")
        if self.duration_seconds is not None and self.duration_seconds < 0:
            raise IdentityMemoryError("duration_seconds must be non-negative")
        normalized = normalize_phone_number(self.phone_number)
        object.__setattr__(self, "phone_number", normalized)


class CallerHistoryStore:
    """Bounded local caller history store with retention pruning and deletion."""

    def __init__(
        self,
        *,
        max_per_caller: int = 10,
        retention_days: int = 30,
    ) -> None:
        if max_per_caller < 1:
            raise IdentityMemoryError("max_per_caller must be positive")
        if retention_days < 1:
            raise IdentityMemoryError("retention_days must be positive")
        self.max_per_caller = max_per_caller
        self.retention_days = retention_days
        self._items: dict[str, list[CallerInteractionMetadata]] = {}

    def _active(
        self,
        normalized: str,
        now: datetime,
    ) -> list[CallerInteractionMetadata]:
        cutoff = now - timedelta(days=self.retention_days)
        retained = [item for item in self._items.get(normalized, []) if item.timestamp >= cutoff]
        retained.sort(key=lambda item: item.timestamp, reverse=True)
        if retained:
            self._items[normalized] = retained[: self.max_per_caller]
        else:
            self._items.pop(normalized, None)
        return list(self._items.get(normalized, []))

    def record(self, interaction: CallerInteractionMetadata) -> CallerInteractionMetadata:
        items = self._items.setdefault(interaction.phone_number, [])
        items.append(interaction)
        items.sort(key=lambda item: item.timestamp, reverse=True)
        self._items[interaction.phone_number] = items[: self.max_per_caller]
        return interaction

    def history(
        self,
        phone_number: str | None,
        *,
        now: datetime | None = None,
    ) -> tuple[CallerInteractionMetadata, ...]:
        if not phone_number or not phone_number.strip():
            return ()
        try:
            normalized = normalize_phone_number(phone_number)
        except IdentityMemoryError:
            return ()
        return tuple(self._active(normalized, now or datetime.now(UTC)))

    def last_interaction(
        self,
        phone_number: str | None,
        *,
        now: datetime | None = None,
    ) -> CallerInteractionMetadata | None:
        entries = self.history(phone_number, now=now)
        return entries[0] if entries else None

    def previous_intent(
        self,
        phone_number: str | None,
        *,
        now: datetime | None = None,
    ) -> CallIntent | None:
        latest = self.last_interaction(phone_number, now=now)
        return latest.intent if latest is not None else None

    def delete_caller(self, phone_number: str) -> int:
        normalized = normalize_phone_number(phone_number)
        removed = self._items.pop(normalized, [])
        return len(removed)


@dataclass(frozen=True)
class MemoryEntry:
    """Short-term per-call conversation memory item with explicit TTL expiry."""

    key: str
    value: str
    created_at: datetime
    expires_at: datetime


class ShortTermMemoryStore:
    """Bounded per-call short-term memory with automatic TTL expiration."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 3600.0,
        max_entries_per_call: int = 20,
    ) -> None:
        if ttl_seconds <= 0:
            raise IdentityMemoryError("ttl_seconds must be positive")
        if max_entries_per_call < 1:
            raise IdentityMemoryError("max_entries_per_call must be positive")
        self.ttl_seconds = ttl_seconds
        self.max_entries_per_call = max_entries_per_call
        self._by_call: dict[str, list[MemoryEntry]] = {}

    def put(
        self,
        call_id: str,
        key: str,
        value: str,
        *,
        ttl_seconds: float | None = None,
        now: datetime | None = None,
    ) -> MemoryEntry:
        if not call_id.strip():
            raise IdentityMemoryError("call_id is required")
        if not key.strip():
            raise IdentityMemoryError("memory key is required")
        if not value.strip():
            raise IdentityMemoryError("memory value is required")
        effective_ttl = self.ttl_seconds if ttl_seconds is None else ttl_seconds
        if effective_ttl <= 0:
            raise IdentityMemoryError("ttl_seconds must be positive")

        timestamp = now or datetime.now(UTC)
        entry = MemoryEntry(
            key=key.strip(),
            value=value.strip(),
            created_at=timestamp,
            expires_at=timestamp + timedelta(seconds=effective_ttl),
        )
        active = [item for item in self._by_call.get(call_id, []) if item.expires_at > timestamp]
        active = [item for item in active if item.key != entry.key]
        active.append(entry)
        self._by_call[call_id] = active[-self.max_entries_per_call :]
        return entry

    def get_all(
        self,
        call_id: str,
        *,
        now: datetime | None = None,
    ) -> tuple[MemoryEntry, ...]:
        timestamp = now or datetime.now(UTC)
        items = self._by_call.get(call_id)
        if not items:
            return ()
        active = [item for item in items if item.expires_at > timestamp]
        if active:
            self._by_call[call_id] = active
        else:
            self._by_call.pop(call_id, None)
        return tuple(active)

    def get_value(
        self,
        call_id: str,
        key: str,
        *,
        now: datetime | None = None,
    ) -> str | None:
        for entry in self.get_all(call_id, now=now):
            if entry.key == key:
                return entry.value
        return None

    def purge_expired(self, *, now: datetime | None = None) -> int:
        timestamp = now or datetime.now(UTC)
        removed = 0
        for call_id in list(self._by_call):
            items = self._by_call[call_id]
            active = [item for item in items if item.expires_at > timestamp]
            removed += len(items) - len(active)
            if active:
                self._by_call[call_id] = active
            else:
                self._by_call.pop(call_id, None)
        return removed

    def clear_call(self, call_id: str) -> int:
        return len(self._by_call.pop(call_id, []))


@dataclass(frozen=True)
class ResolvedCaller:
    """Deterministic caller identity + prior interaction view."""

    status: CallerIdentityStatus
    normalized_number: str | None
    display_name: str | None
    contact_id: str | None
    is_vip: bool
    previous_intent: CallIntent | None
    last_interaction: CallerInteractionMetadata | None
    interaction_count: int


class CallerIdentityResolver:
    """Combines local contact resolution with caller history and prior intent."""

    def __init__(
        self,
        contacts: LocalContactBook | None = None,
        history: CallerHistoryStore | None = None,
    ) -> None:
        self.contacts = contacts or LocalContactBook()
        self.history = history or CallerHistoryStore()

    def resolve(
        self,
        caller_number: str | None,
        *,
        now: datetime | None = None,
    ) -> ResolvedCaller:
        if not caller_number or not caller_number.strip():
            return ResolvedCaller(
                status=CallerIdentityStatus.ANONYMOUS,
                normalized_number=None,
                display_name=None,
                contact_id=None,
                is_vip=False,
                previous_intent=None,
                last_interaction=None,
                interaction_count=0,
            )

        try:
            normalized = normalize_phone_number(caller_number)
        except IdentityMemoryError:
            return ResolvedCaller(
                status=CallerIdentityStatus.UNKNOWN,
                normalized_number=None,
                display_name=None,
                contact_id=None,
                is_vip=False,
                previous_intent=None,
                last_interaction=None,
                interaction_count=0,
            )

        contact = self.contacts.lookup(normalized)
        entries = self.history.history(normalized, now=now)
        latest = entries[0] if entries else None
        status = CallerIdentityStatus.KNOWN if contact is not None else CallerIdentityStatus.UNKNOWN
        return ResolvedCaller(
            status=status,
            normalized_number=normalized,
            display_name=contact.display_name if contact is not None else None,
            contact_id=contact.contact_id if contact is not None else None,
            is_vip=contact.is_vip if contact is not None else False,
            previous_intent=latest.intent if latest is not None else None,
            last_interaction=latest,
            interaction_count=len(entries),
        )
