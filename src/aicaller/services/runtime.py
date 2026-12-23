from __future__ import annotations

from aicaller.config import settings
from aicaller.services.call_repository import InMemoryCallRepository
from aicaller.services.call_service import CallService


def build_call_service(database_url: str = "") -> CallService:
    """Create a CallService backed by PostgreSQL when configured, else in-memory."""
    url = database_url.strip()
    if url:
        from aicaller.db.session import build_session_factory
        from aicaller.services.postgres_call_repository import PostgresCallRepository

        return CallService(PostgresCallRepository(build_session_factory(url)))
    return CallService(InMemoryCallRepository())


shared_call_service = build_call_service(settings.database_url)
