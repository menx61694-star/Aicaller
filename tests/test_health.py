from fastapi.testclient import TestClient

import aicaller.api.routes.health as health_route
from aicaller.main import app


def test_health() -> None:
    response = TestClient(app).get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_ready_reports_sanitized_configuration_flags(monkeypatch) -> None:
    monkeypatch.setattr(health_route.settings, "exotel_api_key", "")
    monkeypatch.setattr(health_route.settings, "exotel_api_token", "")
    monkeypatch.setattr(health_route.settings, "openai_api_key", "")
    monkeypatch.setattr(health_route.settings, "human_phone_number", "")
    monkeypatch.setattr(health_route.settings, "database_url", "")

    degraded = TestClient(app).get("/api/ready")
    assert degraded.status_code == 200
    body = degraded.json()
    assert body["status"] == "degraded"
    assert body["checks"] == {
        "telephony_auth_configured": False,
        "openai_configured": False,
        "human_destination_configured": False,
        "database_configured": False,
        "exotel_human_escalation": "not_configured",
    }

    monkeypatch.setattr(health_route.settings, "exotel_api_key", "super-secret-key")
    monkeypatch.setattr(health_route.settings, "exotel_api_token", "super-secret-token")
    monkeypatch.setattr(health_route.settings, "openai_api_key", "sk-super-secret")
    monkeypatch.setattr(health_route.settings, "human_phone_number", "+919999999999")
    monkeypatch.setattr(health_route.settings, "database_url", "postgresql://user:pass@db/app")

    ready = TestClient(app).get("/api/ready")
    assert ready.status_code == 200
    text = ready.text
    assert "super-secret" not in text
    assert "sk-super-secret" not in text
    assert "+919999999999" not in text
    assert "pass@db" not in text
    assert ready.json()["status"] == "ready"
    assert ready.json()["checks"] == {
        "telephony_auth_configured": True,
        "openai_configured": True,
        "human_destination_configured": True,
        "database_configured": True,
        "exotel_human_escalation": "not_configured",
    }
