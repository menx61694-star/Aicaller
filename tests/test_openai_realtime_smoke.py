import importlib.util
from pathlib import Path

import pytest

from aicaller.ai.openai_realtime_transport import OpenAIRealtimeTransportError

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "openai_realtime_smoke.py"


def _load_smoke_module():
    spec = importlib.util.spec_from_file_location("openai_realtime_smoke", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
async def test_smoke_missing_api_key_returns_2(monkeypatch, capsys) -> None:
    smoke = _load_smoke_module()
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    code = await smoke.main()

    assert code == 2
    assert "OPENAI_API_KEY is not configured" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_smoke_success_closes_transport_and_returns_0(monkeypatch, capsys) -> None:
    smoke = _load_smoke_module()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret")

    class FakeTransport:
        def __init__(self) -> None:
            self.closed = False

        async def close(self) -> None:
            self.closed = True

    transport = FakeTransport()

    async def fake_connect(api_key: str):
        assert api_key == "sk-test-secret"
        return transport

    monkeypatch.setattr(smoke.OpenAIRealtimeTranscriptionTransport, "connect", fake_connect)

    code = await smoke.main()

    output = capsys.readouterr().out
    assert code == 0
    assert transport.closed
    assert "PASS: OpenAI Realtime session created" in output
    assert "sk-test-secret" not in output


@pytest.mark.asyncio
async def test_smoke_transport_error_redacts_details_and_returns_1(monkeypatch, capsys) -> None:
    smoke = _load_smoke_module()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret")

    async def fake_connect(api_key: str):
        raise OpenAIRealtimeTransportError("sensitive-provider-payload")

    monkeypatch.setattr(smoke.OpenAIRealtimeTranscriptionTransport, "connect", fake_connect)

    code = await smoke.main()

    output = capsys.readouterr().out
    assert code == 1
    assert "OpenAIRealtimeTransportError" in output
    assert "sensitive-provider-payload" not in output
    assert "sk-test-secret" not in output
