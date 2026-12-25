from aicaller.config import Settings
from aicaller.services.release_readiness import (
    BetaScopeConfig,
    evaluate_production_readiness,
)


def test_beta_scope_enforces_one_number_and_one_user_allowlist() -> None:
    scope = BetaScopeConfig(
        allowed_numbers=frozenset({"98765 43210"}),
        allowed_operators=frozenset({"owner-1"}),
    )
    assert scope.is_one_number_beta
    assert scope.is_one_user_beta
    assert scope.allow_number("+919876543210")
    assert not scope.allow_number("+919000000000")
    assert not scope.allow_number(None)
    assert scope.allow_operator("owner-1")
    assert not scope.allow_operator("stranger")


def test_readiness_fails_closed_when_live_gates_missing() -> None:
    empty = Settings()
    report = evaluate_production_readiness(empty)
    assert not report.ready_for_beta
    assert not report.ready_for_production
    assert "missing_exotel_auth_credentials" in report.blockers
    assert "missing_openai_api_key" in report.blockers
    assert "exotel_human_bridge_not_verified" in report.blockers
    assert "encryption_at_rest_not_configured" in report.blockers


def test_readiness_distinguishes_beta_vs_full_production() -> None:
    configured = Settings(
        exotel_api_key="ex-key",
        exotel_api_token="ex-tok",
        openai_api_key="sk-test",
        human_phone_number="+919876543210",
        dashboard_auth_secret="a-long-enough-secret-value",
        database_url="postgresql://user:pass@host/db",
    )
    scope = BetaScopeConfig(
        allowed_numbers=frozenset({"+919876543210"}),
        allowed_operators=frozenset({"owner-1"}),
    )

    beta_only = evaluate_production_readiness(
        configured,
        beta_scope=scope,
        tls_verified=True,
        openai_handshake_verified=True,
        exotel_bridge_verified=False,
        encryption_at_rest_configured=False,
        live_monitoring_configured=False,
    )
    assert beta_only.ready_for_beta
    assert not beta_only.ready_for_production

    prod = evaluate_production_readiness(
        configured,
        beta_scope=scope,
        tls_verified=True,
        openai_handshake_verified=True,
        exotel_bridge_verified=True,
        encryption_at_rest_configured=True,
        live_monitoring_configured=True,
    )
    assert prod.ready_for_beta
    assert prod.ready_for_production
    assert prod.blockers == ()
