from __future__ import annotations

from dataclasses import dataclass

from aicaller.config import Settings
from aicaller.services.identity_memory import (
    IdentityMemoryError,
    normalize_phone_number,
)


class BetaScopeError(ValueError):
    """Raised when beta allowlist configuration is invalid."""


@dataclass(frozen=True)
class BetaScopeConfig:
    """Restricts beta rollout strictly to approved numbers and operators."""

    allowed_numbers: frozenset[str] = frozenset()
    allowed_operators: frozenset[str] = frozenset()
    enforce_allowlist: bool = True

    def __post_init__(self) -> None:
        normalized = frozenset(normalize_phone_number(num) for num in self.allowed_numbers)
        object.__setattr__(self, "allowed_numbers", normalized)
        ops = frozenset(op.strip() for op in self.allowed_operators if op.strip())
        object.__setattr__(self, "allowed_operators", ops)

    @property
    def is_one_number_beta(self) -> bool:
        return len(self.allowed_numbers) == 1

    @property
    def is_one_user_beta(self) -> bool:
        return len(self.allowed_operators) == 1

    def allow_number(self, phone_number: str | None) -> bool:
        if not self.enforce_allowlist:
            return True
        if not phone_number or not phone_number.strip():
            return False
        try:
            normalized = normalize_phone_number(phone_number)
        except IdentityMemoryError:
            return False
        return normalized in self.allowed_numbers

    def allow_operator(self, operator_id: str | None) -> bool:
        if not self.enforce_allowlist:
            return True
        if not operator_id or not operator_id.strip():
            return False
        return operator_id.strip() in self.allowed_operators


@dataclass(frozen=True)
class ReadinessReport:
    """Fail-closed beta and production readiness evaluation."""

    ready_for_beta: bool
    ready_for_production: bool
    blockers: tuple[str, ...]
    warnings: tuple[str, ...]


def evaluate_production_readiness(
    settings: Settings,
    *,
    beta_scope: BetaScopeConfig | None = None,
    tls_verified: bool = False,
    exotel_bridge_verified: bool = False,
    openai_handshake_verified: bool = False,
    encryption_at_rest_configured: bool = False,
    live_monitoring_configured: bool = False,
) -> ReadinessReport:
    """Evaluate deployment readiness strictly without ever masking missing gates."""
    blockers: list[str] = []
    warnings: list[str] = []

    if not settings.exotel_api_key.strip() or not settings.exotel_api_token.strip():
        blockers.append("missing_exotel_auth_credentials")
    if not settings.openai_api_key.strip():
        blockers.append("missing_openai_api_key")
    if not settings.human_phone_number.strip():
        blockers.append("missing_human_phone_number")
    if not settings.dashboard_auth_secret.strip():
        blockers.append("missing_dashboard_auth_secret")
    if not settings.database_url.strip():
        blockers.append("missing_database_url")
    if not tls_verified:
        blockers.append("tls_wss_not_verified")
    if not exotel_bridge_verified:
        blockers.append("exotel_human_bridge_not_verified")
    if not openai_handshake_verified:
        blockers.append("openai_realtime_handshake_not_verified")
    if not encryption_at_rest_configured:
        blockers.append("encryption_at_rest_not_configured")
    if not live_monitoring_configured:
        warnings.append("live_monitoring_exporter_not_configured")

    scope_ok = (
        beta_scope is not None
        and bool(beta_scope.allowed_numbers)
        and bool(beta_scope.allowed_operators)
    )
    if not scope_ok:
        warnings.append("beta_allowlist_not_configured")

    ready_for_beta = (
        scope_ok
        and "missing_exotel_auth_credentials" not in blockers
        and "missing_openai_api_key" not in blockers
        and "missing_dashboard_auth_secret" not in blockers
        and tls_verified
        and openai_handshake_verified
    )
    ready_for_production = not blockers and live_monitoring_configured
    return ReadinessReport(
        ready_for_beta=ready_for_beta,
        ready_for_production=ready_for_production,
        blockers=tuple(blockers),
        warnings=tuple(warnings),
    )
