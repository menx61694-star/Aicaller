from datetime import UTC, datetime

import pytest

from aicaller.ai.intent import CallIntent
from aicaller.services.notifications import (
    FCMNotificationAdapter,
    NotificationChannel,
    NotificationDispatcher,
    NotificationError,
    NotificationEventType,
    NotificationPayload,
    NotificationPreferences,
    NotificationPriority,
    NotificationProviderNotConfigured,
    SMSNotificationAdapter,
    TelegramNotificationAdapter,
    build_android_notification,
    build_fcm_message,
)


class FakeAdapter:
    def __init__(
        self,
        channel: NotificationChannel,
        *,
        failures_before_success: int = 0,
        always_fail_with: Exception | None = None,
    ) -> None:
        self.channel = channel
        self.failures_before_success = failures_before_success
        self.always_fail_with = always_fail_with
        self.sent: list[NotificationPayload] = []

    def send(self, payload: NotificationPayload) -> str:
        self.sent.append(payload)
        if self.always_fail_with is not None:
            raise self.always_fail_with
        if self.failures_before_success > 0:
            self.failures_before_success -= 1
            raise OSError("temporary network failure")
        return f"msg-{self.channel.value}-1"


def _payload(
    *,
    event_type: NotificationEventType = NotificationEventType.URGENT_ESCALATION,
    priority: NotificationPriority = NotificationPriority.URGENT,
    body: str = "Caller needs help right away.",
) -> NotificationPayload:
    return NotificationPayload(
        notification_id="notif-1",
        call_id="call-42",
        event_type=event_type,
        title="Urgent Call",
        body=body,
        priority=priority,
        intent=CallIntent.URGENT,
    )


def test_android_and_fcm_payload_builders() -> None:
    payload = _payload()
    android = build_android_notification(payload)
    assert android["channel_id"] == "aicaller_urgent"
    assert android["priority"] == "high"
    assert android["deep_link"] == "aicaller://calls/call-42"
    assert android["data"]["intent"] == "urgent"

    fcm = build_fcm_message(payload, device_token="fcm-tok-1")
    assert fcm["message"]["token"] == "fcm-tok-1"
    assert fcm["message"]["android"]["priority"] == "HIGH"
    assert fcm["message"]["notification"]["title"] == "Urgent Call"

    with pytest.raises(NotificationError, match="device_token"):
        build_fcm_message(payload, device_token="   ")


def test_unconfigured_provider_adapters_fail_closed() -> None:
    payload = _payload()
    for adapter in (
        FCMNotificationAdapter(),
        TelegramNotificationAdapter(),
        SMSNotificationAdapter(),
    ):
        with pytest.raises(NotificationProviderNotConfigured):
            adapter.send(payload)


def test_preferences_filter_spam_and_quiet_hours_with_urgent_bypass() -> None:
    fcm = FakeAdapter(NotificationChannel.FCM)
    prefs = NotificationPreferences(
        enabled_channels=(NotificationChannel.FCM,),
        notify_on_spam=False,
        quiet_hours_start_hour=22,
        quiet_hours_end_hour=7,
        allow_urgent_during_quiet_hours=True,
    )
    dispatcher = NotificationDispatcher((fcm,), preferences=prefs)

    spam = dispatcher.dispatch(
        _payload(event_type=NotificationEventType.SPAM_ALERT, priority=NotificationPriority.LOW),
        now=datetime(2026, 12, 25, 12, 0, tzinfo=UTC),
    )
    assert spam.skipped
    assert "spam" in spam.skip_reason

    normal_quiet = dispatcher.dispatch(
        _payload(
            event_type=NotificationEventType.POST_CALL_SUMMARY,
            priority=NotificationPriority.NORMAL,
        ),
        now=datetime(2026, 12, 25, 23, 30, tzinfo=UTC),
    )
    assert normal_quiet.skipped
    assert "quiet hours" in normal_quiet.skip_reason

    urgent_quiet = dispatcher.dispatch(
        _payload(priority=NotificationPriority.URGENT),
        now=datetime(2026, 12, 25, 2, 0, tzinfo=UTC),
    )
    assert not urgent_quiet.skipped
    assert urgent_quiet.any_succeeded
    assert len(fcm.sent) == 1


def test_dispatch_redacts_secrets_retries_and_isolates_channel_failures() -> None:
    fcm = FakeAdapter(NotificationChannel.FCM, failures_before_success=1)
    telegram = FakeAdapter(
        NotificationChannel.TELEGRAM,
        always_fail_with=RuntimeError("sensitive-bot-token-payload"),
    )
    prefs = NotificationPreferences(
        enabled_channels=(
            NotificationChannel.FCM,
            NotificationChannel.TELEGRAM,
            NotificationChannel.SMS,
        ),
        max_retries_per_channel=1,
    )
    dispatcher = NotificationDispatcher((fcm, telegram), preferences=prefs)

    result = dispatcher.dispatch(
        _payload(body="Caller shared OTP 482910 during call"),
        now=datetime(2026, 12, 25, 12, 0, tzinfo=UTC),
    )
    assert result.any_succeeded
    assert not result.all_failed
    by_channel = {item.channel: item for item in result.results}

    assert by_channel[NotificationChannel.FCM].success
    assert by_channel[NotificationChannel.FCM].attempts == 2
    assert "482910" not in fcm.sent[0].body

    assert not by_channel[NotificationChannel.TELEGRAM].success
    assert by_channel[NotificationChannel.TELEGRAM].attempts == 2
    assert by_channel[NotificationChannel.TELEGRAM].error == "RuntimeError"
    assert "sensitive-bot-token" not in (by_channel[NotificationChannel.TELEGRAM].error or "")

    assert not by_channel[NotificationChannel.SMS].success
    assert by_channel[NotificationChannel.SMS].error == "adapter_not_configured"


def test_preferences_validation_guards() -> None:
    with pytest.raises(NotificationError):
        NotificationPreferences(quiet_hours_start_hour=22, quiet_hours_end_hour=None)
    with pytest.raises(NotificationError):
        NotificationPreferences(quiet_hours_start_hour=24, quiet_hours_end_hour=7)
    with pytest.raises(NotificationError):
        NotificationPreferences(max_retries_per_channel=-1)
