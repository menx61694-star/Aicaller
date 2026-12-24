import pytest
from fastapi.testclient import TestClient

import aicaller.api.routes.dashboard as dashboard_route
from aicaller.domain.call import CallState
from aicaller.main import app
from aicaller.services.call_repository import InMemoryCallRepository
from aicaller.services.call_service import CallService
from aicaller.services.live_dashboard import (
    ConnectionState,
    DashboardSignalScores,
    LiveCallRegistry,
)


def _setup_isolated(monkeypatch, state: CallState = CallState.AI_CALL, call_id: str = "dash-1"):
    calls = CallService(InMemoryCallRepository())
    registry = LiveCallRegistry(max_transcript_entries=3)
    calls.create_incoming(call_id, "+919876543210")
    if state is not CallState.INCOMING:
        calls.transition(call_id, CallState.RINGING)
    if state in {CallState.AI_ANSWERING, CallState.AI_CALL, CallState.TAKEOVER_REQUESTED, CallState.HUMAN_CALL}:
        calls.transition(call_id, CallState.AI_ANSWERING)
    if state in {CallState.AI_CALL, CallState.TAKEOVER_REQUESTED, CallState.HUMAN_CALL}:
        calls.transition(call_id, CallState.AI_CALL)
    if state in {CallState.TAKEOVER_REQUESTED, CallState.HUMAN_CALL}:
        calls.transition(call_id, CallState.TAKEOVER_REQUESTED)
    if state is CallState.HUMAN_CALL:
        calls.transition(call_id, CallState.HUMAN_CALL)

    registry.upsert_call(
        call_id,
        state=state,
        caller_number="+919876543210",
        caller_label="Priya Sharma",
        stream_sid="stream-dash-1",
        connection_status=ConnectionState.CONNECTED,
    )
    monkeypatch.setattr(dashboard_route, "call_service", calls)
    monkeypatch.setattr(dashboard_route, "registry", registry)
    monkeypatch.setattr(dashboard_route, "_coach_sessions", {})
    return calls, registry


def test_dashboard_html_served_without_unsafe_innerhtml() -> None:
    response = TestClient(app).get("/dashboard")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    html = response.text
    assert "Aicaller — Live Call Console" in html
    assert "takeover-btn" in html
    assert "coach-whisper-btn" in html
    assert "end-btn" in html
    assert "error-banner" in html
    assert "innerHTML" not in html


def test_registry_bounds_transcript_and_replaces_partials() -> None:
    registry = LiveCallRegistry(max_transcript_entries=2)
    registry.upsert_call("c1", state=CallState.AI_CALL, caller_number="+911")
    registry.record_transcript("c1", text="he", is_final=False, sequence=1, language="en")
    registry.record_transcript("c1", text="hello there", is_final=True, sequence=2, language="en")
    registry.record_transcript("c1", text="need help", is_final=True, sequence=3, language="en")
    registry.record_transcript("c1", text="now please", is_final=True, sequence=4, language="en")
    registry.update_signals(
        "c1",
        DashboardSignalScores(
            intent="URGENT",
            confidence=0.9,
            urgency_score=0.9,
            spam_score=0.0,
            human_request_score=0.0,
            routing_action="REQUEST_HUMAN",
            routing_reason="urgent_escalation",
        ),
    )

    view = registry.get_call("c1")
    assert view is not None
    assert [e.text for e in view.transcript] == ["need help", "now please"]
    assert view.signals.intent == "URGENT"
    assert view.to_dict()["coach"]["coach_to_caller_enabled"] is False


def test_dashboard_list_detail_and_404(monkeypatch) -> None:
    _setup_isolated(monkeypatch)
    client = TestClient(app)

    listing = client.get("/api/dashboard/calls")
    assert listing.status_code == 200
    assert listing.json()["active_count"] == 1
    assert listing.json()["calls"][0]["caller_label"] == "Priya Sharma"

    detail = client.get("/api/dashboard/calls/dash-1")
    assert detail.status_code == 200
    assert detail.json()["call_id"] == "dash-1"

    assert client.get("/api/dashboard/calls/missing").status_code == 404


def test_dashboard_takeover_fails_closed_and_surfaces_error(monkeypatch) -> None:
    _, registry = _setup_isolated(monkeypatch, state=CallState.AI_CALL)
    client = TestClient(app)

    response = client.post("/api/dashboard/calls/dash-1/takeover")
    assert response.status_code == 503
    assert "not configured" in response.json()["detail"]
    assert "not configured" in registry.get_call("dash-1").last_error

    _setup_isolated(monkeypatch, state=CallState.RINGING, call_id="dash-ring")
    assert client.post("/api/dashboard/calls/dash-ring/takeover").status_code == 409
    assert client.post("/api/dashboard/calls/missing/takeover").status_code == 404


def test_dashboard_whisper_controls_respect_phase7_mute_rules(monkeypatch) -> None:
    calls, _ = _setup_isolated(monkeypatch, state=CallState.AI_CALL)
    client = TestClient(app)

    listen = client.post("/api/dashboard/calls/dash-1/whisper", json={"mode": "LISTEN_ONLY"})
    assert listen.status_code == 200
    assert listen.json()["call"]["coach"]["mode"] == "LISTEN_ONLY"
    assert listen.json()["call"]["coach"]["human_to_caller_muted"] is True

    bad_unmute = client.post(
        "/api/dashboard/calls/dash-1/whisper",
        json={"mode": "LISTEN_ONLY", "human_to_caller_muted": False},
    )
    assert bad_unmute.status_code == 409

    whisper = client.post("/api/dashboard/calls/dash-1/whisper", json={"mode": "WHISPER"})
    assert whisper.status_code == 200
    assert whisper.json()["call"]["coach"]["mode"] == "WHISPER"
    assert whisper.json()["call"]["coach"]["human_to_caller_muted"] is True

    # Unmuting in AI_CALL is rejected until takeover reaches HUMAN_CALL.
    assert (
        client.post(
            "/api/dashboard/calls/dash-1/whisper",
            json={"mode": "WHISPER", "human_to_caller_muted": False},
        ).status_code
        == 409
    )

    calls.transition("dash-1", CallState.TAKEOVER_REQUESTED)
    calls.transition("dash-1", CallState.HUMAN_CALL)
    live_mic = client.post(
        "/api/dashboard/calls/dash-1/whisper",
        json={"mode": "WHISPER", "human_to_caller_muted": False},
    )
    assert live_mic.status_code == 200
    assert live_mic.json()["call"]["coach"]["human_to_caller_muted"] is False


def test_dashboard_end_call_and_websocket_push(monkeypatch) -> None:
    _, registry = _setup_isolated(monkeypatch, state=CallState.AI_CALL)
    client = TestClient(app)

    with client.websocket_connect("/api/dashboard/ws") as websocket:
        initial = websocket.receive_json()
        assert initial["type"] == "dashboard.snapshot"
        assert initial["active_count"] == 1

        ended = client.post("/api/dashboard/calls/dash-1/end")
        assert ended.status_code == 200
        assert ended.json()["call"]["state"] == "CALL_ENDED"
        assert ended.json()["call"]["connection_status"] == "disconnected"

        update = websocket.receive_json()
        assert update["type"] == "dashboard.snapshot"
        assert registry.get_call("dash-1").state is CallState.CALL_ENDED


def test_registry_rejects_non_positive_transcript_limit() -> None:
    with pytest.raises(ValueError, match="max_transcript_entries"):
        LiveCallRegistry(max_transcript_entries=0)
