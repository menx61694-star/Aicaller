from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

from aicaller.ai.intent import CallIntent
from aicaller.security.policy import SensitiveDataPolicy


class NotificationError(ValueError):
    """Raised when notification configuration or payload input is invalid."""


class NotificationProviderNotConfigured(RuntimeError):
    """Raised until provider credentials and HTTP transport are configured."""


class NotificationChannel(StrEnum):
    ANDROID = "ANDROID"
    FCM = "FCM"
    TELEGRAM = "TELEGRAM"
    SMS = "SMS"


class NotificationPriority(StrEnum):
    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    URGENT = "URGENT"


class NotificationEventType(StrEnum):
    INCOMING_CALL = "INCOMING_CALL"
    TAKEOVER_REQUESTED = "TAKEOVER_REQUESTED"
    URGENT_ESCALATION = "URGENT_ESCALATION"
    POST_CALL_SUMMARY = "POST_CALL_SUMMARY"
    MISSED_CALL = "MISSED_CALL"
    SPAM_ALERT = "SPAM_ALERT"


@dataclass(frozen=True)
class NotificationPreferences:
    """User preferences governing channels, quiet hours, retries, and redaction."""

    enabled_channels: tuple[NotificationChannel, ...] = (
        NotificationChannel.ANDROID,
        NotificationChannel.FCM,
    )
    notify_on_spam: bool = False
    quiet_hours_start_hour: int | None = None
    quiet_hours_end_hour: int | None = None
    allow_urgent_during_quiet_hours: bool = True
    max_retries_per_channel: int = 1
    redact_sensitive_content: bool = True

    def __post_init__(self) -> None:
        start = self.quiet_hours_start_hour
        end = self.quiet_hours_end_hour
        if (start is None) != (end is None):
            raise NotificationError(
                "quiet_hours_start_hour and quiet_hours_end_hour must both be set or unset"
            )
        if start is not None and not 0 <= start <= 23:
            raise NotificationError("quiet_hours_start_hour must be between 0 and 23")
        if end is not None and not 0 <= end <= 23:
            raise NotificationError("quiet_hours_end_hour must be between 0 and 23")
        if self.max_retries_per_channel < 0:
            raise NotificationError("max_retries_per_channel must be non-negative")

    def in_quiet_hours(self, hour: int) -> bool:
        if self.quiet_hours_start_hour is None or self.quiet_hours_end_hour is None:
            return False
        start = self.quiet_hours_start_hour
        end = self.quiet_hours_end_hour
        if start == end:
            return False
        if start < end:
            return start <= hour < end
        return hour >= start or hour < end


@dataclass(frozen=True)
class NotificationPayload:
    notification_id: str
    call_id: str
    event_type: NotificationEventType
    title: str
    body: str
    priority: NotificationPriority = NotificationPriority.NORMAL
    intent: CallIntent | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    metadata: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.notification_id.strip():
            raise NotificationError("notification_id is required")
        if not self.call_id.strip():
            raise NotificationError("call_id is required")
        if not self.title.strip():
            raise NotificationError("notification title is required")
        if not self.body.strip():
            raise NotificationError("notification body is required")


@dataclass(frozen=True)
class ChannelDeliveryResult:
    channel: NotificationChannel
    success: bool
    attempts: int
    provider_message_id: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class NotificationDispatchResult:
    notification_id: str
    skipped: bool
    skip_reason: str | None
    results: tuple[ChannelDeliveryResult, ...]

    @property
    def any_succeeded(self) -> bool:
        return any(item.success for item in self.results)

    @property
    def all_failed(self) -> bool:
        return bool(self.results) and all(not item.success for item in self.results)


class NotificationChannelAdapter(Protocol):
    """Provider-neutral contract for one outbound notification channel."""

    channel: NotificationChannel

    def send(self, payload: NotificationPayload) -> str | None: ...


def build_android_notification(payload: NotificationPayload) -> dict[str, object]:
    """Build an Android notification payload with urgency-aware channel routing."""
    high_priority = payload.priority in {
        NotificationPriority.HIGH,
        NotificationPriority.URGENT,
    }
    return {
        "notification_id": payload.notification_id,
        "channel_id": "aicaller_urgent" if high_priority else "aicaller_calls",
        "priority": "high" if high_priority else "default",
        "title": payload.title,
        "body": payload.body,
        "deep_link": f"aicaller://calls/{payload.call_id}",
        "data": {
            "call_id": payload.call_id,
            "event_type": payload.event_type.value,
            "intent": payload.intent.value if payload.intent else "",
            **payload.metadata,
        },
    }


def build_fcm_message(
    payload: NotificationPayload,
    *,
    device_token: str,
) -> dict[str, object]:
    """Build an FCM HTTP v1-compatible message envelope."""
    token = device_token.strip()
    if not token:
        raise NotificationError("FCM device_token is required")
    android_spec = build_android_notification(payload)
    return {
        "message": {
            "token": token,
            "notification": {
                "title": payload.title,
                "body": payload.body,
            },
            "android": {
                "priority": "HIGH"
                if payload.priority in {NotificationPriority.HIGH, NotificationPriority.URGENT}
                else "NORMAL",
                "notification": {
                    "channel_id": android_spec["channel_id"],
                },
            },
            "data": android_spec["data"],
        }
    }


class FCMNotificationAdapter:
    """Fail-closed FCM adapter boundary until server credentials are configured."""

    channel = NotificationChannel.FCM

    def send(self, payload: NotificationPayload) -> str | None:
        raise NotificationProviderNotConfigured(
            "FCM adapter requires configured Firebase credentials and HTTP transport"
        )


class TelegramNotificationAdapter:
    """Fail-closed optional Telegram adapter boundary."""

    channel = NotificationChannel.TELEGRAM

    def send(self, payload: NotificationPayload) -> str | None:
        raise NotificationProviderNotConfigured(
            "Telegram adapter requires configured bot token and chat ID"
        )


class SMSNotificationAdapter:
    """Fail-closed optional SMS adapter boundary."""

    channel = NotificationChannel.SMS

    def send(self, payload: NotificationPayload) -> str | None:
        raise NotificationProviderNotConfigured(
            "SMS adapter requires configured SMS provider credentials"
        )


class NotificationDispatcher:
    """Applies preferences, redaction, quiet hours, fan-out, and bounded retries."""

    def __init__(
        self,
        adapters: tuple[NotificationChannelAdapter, ...] = (),
        *,
        preferences: NotificationPreferences | None = None,
        sensitive_policy: SensitiveDataPolicy | None = None,
    ) -> None:
        self._adapters = {adapter.channel: adapter for adapter in adapters}
        self.preferences = preferences or NotificationPreferences()
        self.sensitive_policy = sensitive_policy or SensitiveDataPolicy()

    def _sanitize(self, payload: NotificationPayload) -> NotificationPayload:
        if not self.preferences.redact_sensitive_content:
            return payload
        title = self.sensitive_policy.evaluate(payload.title).redacted_text
        body = self.sensitive_policy.evaluate(payload.body).redacted_text
        if title == payload.title and body == payload.body:
            return payload
        return NotificationPayload(
            notification_id=payload.notification_id,
            call_id=payload.call_id,
            event_type=payload.event_type,
            title=title,
            body=body,
            priority=payload.priority,
            intent=payload.intent,
            created_at=payload.created_at,
            metadata=dict(payload.metadata),
        )

    def dispatch(
        self,
        payload: NotificationPayload,
        *,
        now: datetime | None = None,
    ) -> NotificationDispatchResult:
        if (
            payload.event_type is NotificationEventType.SPAM_ALERT
            and not self.preferences.notify_on_spam
        ):
            return NotificationDispatchResult(
                notification_id=payload.notification_id,
                skipped=True,
                skip_reason="spam notifications disabled by preferences",
                results=(),
            )

        current = now or datetime.now(UTC)
        is_urgent = payload.priority is NotificationPriority.URGENT
        if self.preferences.in_quiet_hours(current.hour) and not (
            is_urgent and self.preferences.allow_urgent_during_quiet_hours
        ):
            return NotificationDispatchResult(
                notification_id=payload.notification_id,
                skipped=True,
                skip_reason="suppressed during quiet hours",
                results=(),
            )

        sanitized = self._sanitize(payload)
        max_attempts = 1 + self.preferences.max_retries_per_channel
        results: list[ChannelDeliveryResult] = []

        for channel in self.preferences.enabled_channels:
            adapter = self._adapters.get(channel)
            if adapter is None:
                results.append(
                    ChannelDeliveryResult(
                        channel=channel,
                        success=False,
                        attempts=0,
                        error="adapter_not_configured",
                    )
                )
                continue

            last_error: str | None = None
            delivered_id: str | None = None
            success = False
            attempts = 0
            for _ in range(max_attempts):
                attempts += 1
                try:
                    delivered_id = adapter.send(sanitized)
                    success = True
                    last_error = None
                    break
                except (RuntimeError, OSError, TimeoutError, ValueError) as exc:
                    # Record error class only so provider responses never leak secrets.
                    last_error = type(exc).__name__

            results.append(
                ChannelDeliveryResult(
                    channel=channel,
                    success=success,
                    attempts=attempts,
                    provider_message_id=delivered_id,
                    error=last_error,
                )
            )

        return NotificationDispatchResult(
            notification_id=payload.notification_id,
            skipped=False,
            skip_reason=None,
            results=tuple(results),
        )
