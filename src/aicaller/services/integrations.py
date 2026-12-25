from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from aicaller.security.controls import OperatorSession


class ExternalIntegrationError(ValueError):
    """Raised when an external Calendar/CRM action is invalid or unconfirmed."""


class ExternalProviderNotConfigured(RuntimeError):
    """Raised until an external Calendar or CRM provider is configured."""


class ExternalActionTarget(StrEnum):
    CALENDAR = "CALENDAR"
    CRM = "CRM"


class CalendarEventAction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    target: Literal[ExternalActionTarget.CALENDAR] = ExternalActionTarget.CALENDAR
    action_id: str = Field(min_length=1, max_length=128)
    call_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=160)
    starts_at: datetime
    ends_at: datetime
    attendee_email: str | None = Field(default=None, max_length=254)
    notes: str | None = Field(default=None, max_length=500)
    requires_confirmation: bool = True


class CRMNoteAction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    target: Literal[ExternalActionTarget.CRM] = ExternalActionTarget.CRM
    action_id: str = Field(min_length=1, max_length=128)
    call_id: str = Field(min_length=1, max_length=128)
    contact_ref: str = Field(min_length=1, max_length=128)
    summary: str = Field(min_length=1, max_length=500)
    tags: tuple[str, ...] = Field(default=(), max_length=10)
    requires_confirmation: bool = True


class ActionConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    action_id: str = Field(min_length=1, max_length=128)
    confirmed_by: str = Field(min_length=1, max_length=128)
    confirmed_at: datetime
    approved: bool


class ExternalActionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    action_id: str
    target: ExternalActionTarget
    executed: bool
    provider_ref: str | None = None
    reason: str
    error: str | None = None


def validate_calendar_action(payload: dict[str, object]) -> CalendarEventAction:
    try:
        action = CalendarEventAction.model_validate(payload)
    except ValidationError as exc:
        raise ExternalIntegrationError(
            f"invalid calendar action schema: {exc.error_count()} errors"
        ) from exc
    if action.ends_at <= action.starts_at:
        raise ExternalIntegrationError("calendar event ends_at must be after starts_at")
    return action


def validate_crm_action(payload: dict[str, object]) -> CRMNoteAction:
    try:
        return CRMNoteAction.model_validate(payload)
    except ValidationError as exc:
        raise ExternalIntegrationError(
            f"invalid CRM action schema: {exc.error_count()} errors"
        ) from exc


class CalendarAdapter(Protocol):
    def create_event(self, action: CalendarEventAction) -> str: ...


class CRMAdapter(Protocol):
    def record_note(self, action: CRMNoteAction) -> str: ...


class FailClosedCalendarAdapter:
    """Default calendar boundary until provider credentials/OAuth are configured."""

    def create_event(self, action: CalendarEventAction) -> str:
        raise ExternalProviderNotConfigured(
            "calendar adapter requires configured provider credentials"
        )


class FailClosedCRMAdapter:
    """Default CRM boundary until provider credentials/API access are configured."""

    def record_note(self, action: CRMNoteAction) -> str:
        raise ExternalProviderNotConfigured(
            "CRM adapter requires configured provider credentials"
        )


class ExternalActionExecutor:
    """Executes Calendar/CRM actions only after RBAC and explicit confirmation."""

    def __init__(
        self,
        *,
        calendar_adapter: CalendarAdapter | None = None,
        crm_adapter: CRMAdapter | None = None,
        allowed_targets: frozenset[ExternalActionTarget] = frozenset(ExternalActionTarget),
    ) -> None:
        self.calendar_adapter = calendar_adapter or FailClosedCalendarAdapter()
        self.crm_adapter = crm_adapter or FailClosedCRMAdapter()
        self.allowed_targets = allowed_targets
        self._executed_ids: set[str] = set()

    def _preflight(
        self,
        *,
        action_id: str,
        target: ExternalActionTarget,
        requires_confirmation: bool,
        session: OperatorSession,
        confirmation: ActionConfirmation | None,
    ) -> ExternalActionResult | None:
        # Only OPERATOR/ADMIN roles with calls:control can trigger external side effects.
        session.require("calls:control")
        if target not in self.allowed_targets:
            raise ExternalIntegrationError(f"target {target.value} is not permitted")
        if action_id in self._executed_ids:
            return ExternalActionResult(
                action_id=action_id,
                target=target,
                executed=False,
                reason="duplicate action ignored",
            )
        if requires_confirmation:
            if confirmation is None or not confirmation.approved:
                return ExternalActionResult(
                    action_id=action_id,
                    target=target,
                    executed=False,
                    reason="explicit user confirmation required",
                )
            if confirmation.action_id != action_id:
                raise ExternalIntegrationError("confirmation action_id mismatch")
        return None

    def execute_calendar(
        self,
        action: CalendarEventAction,
        *,
        session: OperatorSession,
        confirmation: ActionConfirmation | None = None,
    ) -> ExternalActionResult:
        if action.ends_at <= action.starts_at:
            raise ExternalIntegrationError("calendar event ends_at must be after starts_at")
        blocked = self._preflight(
            action_id=action.action_id,
            target=action.target,
            requires_confirmation=action.requires_confirmation,
            session=session,
            confirmation=confirmation,
        )
        if blocked is not None:
            return blocked

        try:
            ref = self.calendar_adapter.create_event(action)
        except (ExternalProviderNotConfigured, RuntimeError, OSError, TimeoutError, ValueError) as exc:
            return ExternalActionResult(
                action_id=action.action_id,
                target=action.target,
                executed=False,
                reason="calendar action failed",
                error=type(exc).__name__,
            )
        self._executed_ids.add(action.action_id)
        return ExternalActionResult(
            action_id=action.action_id,
            target=action.target,
            executed=True,
            provider_ref=ref,
            reason="calendar event created",
        )

    def execute_crm(
        self,
        action: CRMNoteAction,
        *,
        session: OperatorSession,
        confirmation: ActionConfirmation | None = None,
    ) -> ExternalActionResult:
        blocked = self._preflight(
            action_id=action.action_id,
            target=action.target,
            requires_confirmation=action.requires_confirmation,
            session=session,
            confirmation=confirmation,
        )
        if blocked is not None:
            return blocked

        try:
            ref = self.crm_adapter.record_note(action)
        except (ExternalProviderNotConfigured, RuntimeError, OSError, TimeoutError, ValueError) as exc:
            return ExternalActionResult(
                action_id=action.action_id,
                target=action.target,
                executed=False,
                reason="CRM action failed",
                error=type(exc).__name__,
            )
        self._executed_ids.add(action.action_id)
        return ExternalActionResult(
            action_id=action.action_id,
            target=action.target,
            executed=True,
            provider_ref=ref,
            reason="CRM note recorded",
        )


def approve_action(action_id: str, *, confirmed_by: str) -> ActionConfirmation:
    return ActionConfirmation(
        action_id=action_id,
        confirmed_by=confirmed_by,
        confirmed_at=datetime.now(UTC),
        approved=True,
    )
