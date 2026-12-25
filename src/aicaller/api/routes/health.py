from fastapi import APIRouter

from aicaller.config import settings

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": settings.app_name, "version": settings.app_version}


@router.get("/ready")
def ready() -> dict[str, object]:
    telephony_auth_configured = bool(
        settings.exotel_api_key.strip() and settings.exotel_api_token.strip()
    )
    openai_configured = bool(settings.openai_api_key.strip())
    human_destination_configured = bool(settings.human_phone_number.strip())
    database_configured = bool(settings.database_url.strip())
    return {
        "status": "ready" if telephony_auth_configured else "degraded",
        "service": settings.app_name,
        "version": settings.app_version,
        "checks": {
            "telephony_auth_configured": telephony_auth_configured,
            "openai_configured": openai_configured,
            "human_destination_configured": human_destination_configured,
            "database_configured": database_configured,
            "exotel_human_escalation": "not_configured",
        },
    }
