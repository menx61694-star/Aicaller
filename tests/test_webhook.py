from fastapi.testclient import TestClient

import aicaller.api.routes.exotel_stream as stream_route
import aicaller.api.routes.webhooks as webhook_route
from aicaller.adapters.telephony.exotel import ExotelAdapter
from aicaller.domain.call import CallState
from aicaller.main import app
from aicaller.services.call_repository import InMemoryCallRepository
from aicaller.services.call_service import CallService

client = TestClient(app)


def test_webhook_rejects_unverified_request():
    response = client.post(
        "/api/webhooks/telephony",
        content=b'{"event_type":"INCOMING_CALL","call_id":"call-1"}',
    )
    assert response.status_code == 401


def test_webhook_returns_400_on_malformed_payload(monkeypatch) -> None:
    class VerifiedAdapter(ExotelAdapter):
        def verify_request(self, payload: bytes, headers: dict[str, str]) -> bool:
            return True

    monkeypatch.setattr(webhook_route, "adapter", VerifiedAdapter())

    response = client.post("/api/webhooks/telephony", content=b"not-json")
    assert response.status_code == 400
    assert response.json()["detail"] == "invalid telephony webhook payload"


def test_webhook_duplicate_incoming_call_is_idempotent(monkeypatch) -> None:
    class VerifiedAdapter(ExotelAdapter):
        def verify_request(self, payload: bytes, headers: dict[str, str]) -> bool:
            return True

    calls = CallService(InMemoryCallRepository())
    monkeypatch.setattr(webhook_route, "adapter", VerifiedAdapter())
    monkeypatch.setattr(webhook_route, "call_service", calls)

    payload = b'{"event_type":"INCOMING_CALL","call_id":"call-dup","caller_number":"+911"}'
    first = client.post("/api/webhooks/telephony", content=payload)
    second = client.post("/api/webhooks/telephony", content=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    assert calls.get("call-dup").state is CallState.RINGING


def test_webhook_and_agentstream_share_default_call_service() -> None:
    assert webhook_route.call_service is stream_route.call_service
