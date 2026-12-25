from datetime import UTC, datetime, timedelta

import pytest

from aicaller.security.controls import AuthorizationError, OperatorSession, Role
from aicaller.services.integrations import (
    ExternalActionExecutor,
    ExternalActionTarget,
    ExternalIntegrationError,
    approve_action,
    validate_calendar_action,
    validate_crm_action,
)


def _session(role: Role) -> OperatorSession:
    now = datetime(2026, 12, 25, 13, 30, tzinfo=UTC)
    return OperatorSession(
        subject="op-1",
        role=role,
        device_id="dev-1",
        issued_at=now,
        expires_at=now + timedelta(minutes=15),
        token_id="tok-1",
    )


def test_calendar_and_crm_schema_validation() -> None:
    t0 = datetime(2026, 12, 26, 10, 0, tzinfo=UTC)
    valid = validate_calendar_action(
        {
            "action_id": "cal-1",
            "call_id": "call-1",
            "title": "Clinic follow-up",
            "starts_at": t0,
            "ends_at": t0 + timedelta(minutes=30),
        }
    )
    assert valid.requires_confirmation is True

    with pytest.raises(ExternalIntegrationError, match="ends_at"):
        validate_calendar_action(
            {
                "action_id": "cal-bad",
                "call_id": "call-1",
                "title": "Invalid window",
                "starts_at": t0,
                "ends_at": t0,
            }
        )

    with pytest.raises(ExternalIntegrationError, match="schema"):
        validate_crm_action({"action_id": "crm-1", "extra": "forbidden"})


def test_executor_requires_confirmation_rbac_and_prevents_duplicates() -> None:
    class FakeCalendar:
        def __init__(self) -> None:
            self.created: list[str] = []

        def create_event(self, action) -> str:
            self.created.append(action.action_id)
            return f"evt-{action.action_id}"

    class FakeCRM:
        def __init__(self) -> None:
            self.notes: list[str] = []

        def record_note(self, action) -> str:
            self.notes.append(action.action_id)
            return f"note-{action.action_id}"

    t0 = datetime(2026, 12, 26, 10, 0, tzinfo=UTC)
    cal = FakeCalendar()
    crm = FakeCRM()
    executor = ExternalActionExecutor(calendar_adapter=cal, crm_adapter=crm)

    event = validate_calendar_action(
        {
            "action_id": "cal-1",
            "call_id": "call-1",
            "title": "Demo call",
            "starts_at": t0,
            "ends_at": t0 + timedelta(minutes=30),
        }
    )
    note = validate_crm_action(
        {
            "action_id": "crm-1",
            "call_id": "call-1",
            "contact_ref": "contact-9",
            "summary": "Caller requested pricing follow-up.",
        }
    )

    viewer = _session(Role.VIEWER)
    operator = _session(Role.OPERATOR)

    with pytest.raises(AuthorizationError):
        executor.execute_calendar(event, session=viewer)

    unconfirmed = executor.execute_calendar(event, session=operator)
    assert not unconfirmed.executed
    assert "confirmation required" in unconfirmed.reason
    assert cal.created == []

    with pytest.raises(ExternalIntegrationError, match="mismatch"):
        executor.execute_calendar(
            event,
            session=operator,
            confirmation=approve_action("other-id", confirmed_by="op-1"),
        )

    confirmed = executor.execute_calendar(
        event,
        session=operator,
        confirmation=approve_action("cal-1", confirmed_by="op-1"),
    )
    assert confirmed.executed
    assert confirmed.provider_ref == "evt-cal-1"

    duplicate = executor.execute_calendar(
        event,
        session=operator,
        confirmation=approve_action("cal-1", confirmed_by="op-1"),
    )
    assert not duplicate.executed
    assert "duplicate" in duplicate.reason

    crm_result = executor.execute_crm(
        note,
        session=operator,
        confirmation=approve_action("crm-1", confirmed_by="op-1"),
    )
    assert crm_result.executed
    assert crm_result.provider_ref == "note-crm-1"


def test_default_adapters_fail_closed_and_target_allowlist_enforced() -> None:
    t0 = datetime(2026, 12, 26, 10, 0, tzinfo=UTC)
    operator = _session(Role.OPERATOR)
    executor = ExternalActionExecutor()
    event = validate_calendar_action(
        {
            "action_id": "cal-fc",
            "call_id": "call-1",
            "title": "Check",
            "starts_at": t0,
            "ends_at": t0 + timedelta(minutes=15),
        }
    )
    result = executor.execute_calendar(
        event,
        session=operator,
        confirmation=approve_action("cal-fc", confirmed_by="op-1"),
    )
    assert not result.executed
    assert result.error == "ExternalProviderNotConfigured"

    crm_only = ExternalActionExecutor(allowed_targets=frozenset({ExternalActionTarget.CRM}))
    with pytest.raises(ExternalIntegrationError, match="not permitted"):
        crm_only.execute_calendar(
            event,
            session=operator,
            confirmation=approve_action("cal-fc", confirmed_by="op-1"),
        )
