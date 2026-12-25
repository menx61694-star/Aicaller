from aicaller.services.call_repository import InMemoryCallRepository
from aicaller.services.postgres_call_repository import PostgresCallRepository
from aicaller.services.runtime import build_call_service


def test_build_call_service_defaults_to_in_memory() -> None:
    service = build_call_service("")
    assert isinstance(service.repository, InMemoryCallRepository)


def test_build_call_service_uses_postgres_when_database_url_configured(monkeypatch) -> None:
    import aicaller.db.session as db_session

    captured: dict[str, str] = {}
    sentinel_factory = object()

    def fake_build_session_factory(database_url: str | None = None):
        captured["url"] = database_url or ""
        return sentinel_factory

    monkeypatch.setattr(db_session, "build_session_factory", fake_build_session_factory)

    service = build_call_service("postgresql://user:pass@localhost/aicaller")
    assert captured["url"] == "postgresql://user:pass@localhost/aicaller"
    assert isinstance(service.repository, PostgresCallRepository)
    assert service.repository.session_factory is sentinel_factory
