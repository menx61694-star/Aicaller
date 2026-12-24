from __future__ import annotations

import asyncio
from contextlib import suppress
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel

from aicaller.config import settings
from aicaller.domain.call import CallState
from aicaller.security.controls import (
    AuthenticationError,
    AuthorizationError,
    SessionTokenService,
)
from aicaller.services.call_service import InvalidCallTransition
from aicaller.services.live_dashboard import (
    ConnectionState,
    live_dashboard_registry,
)
from aicaller.services.runtime import shared_call_service
from aicaller.services.whisper_coach import (
    CoachMode,
    WhisperCoachError,
    WhisperCoachSession,
)

router = APIRouter(tags=["dashboard"])
call_service = shared_call_service
registry = live_dashboard_registry
_coach_sessions: dict[str, WhisperCoachSession] = {}
token_service: SessionTokenService | None = None

_DASHBOARD_HTML = Path(__file__).resolve().parent.parent / "static" / "dashboard.html"


def _auth_required() -> bool:
    return bool(settings.dashboard_auth_secret.strip()) or (
        settings.app_env.strip().lower() == "production"
    )


def _get_token_service() -> SessionTokenService:
    if token_service is not None:
        return token_service
    if not settings.dashboard_auth_secret.strip():
        raise AuthenticationError("dashboard auth secret is not configured")
    return SessionTokenService(settings.dashboard_auth_secret)


def _extract_bearer(authorization: str) -> str:
    if not authorization.startswith("Bearer "):
        raise AuthenticationError("missing bearer token")
    return authorization[7:].strip()


def _authorize_headers(headers: dict[str, str], permission: str) -> None:
    if not _auth_required():
        return
    service = _get_token_service()
    session = service.verify(_extract_bearer(headers.get("authorization", "")))
    session.require(permission)


def _authorize_http(request: Request, permission: str) -> None:
    headers = {k.lower(): v for k, v in request.headers.items()}
    try:
        _authorize_headers(headers, permission)
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except AuthorizationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


class WhisperControlRequest(BaseModel):
    mode: CoachMode
    human_to_caller_muted: bool | None = None


def _get_coach_session(call_id: str, stream_sid: str | None) -> WhisperCoachSession:
    existing = _coach_sessions.get(call_id)
    if existing is not None:
        return existing
    session = WhisperCoachSession(
        call_id,
        stream_sid or f"dashboard-{call_id}",
        call_service,
    )
    _coach_sessions[call_id] = session
    return session


@router.get("/dashboard", include_in_schema=False)
def dashboard_ui() -> FileResponse:
    return FileResponse(_DASHBOARD_HTML, media_type="text/html; charset=utf-8")


@router.get("/api/dashboard/calls")
def list_dashboard_calls(request: Request) -> dict[str, object]:
    _authorize_http(request, "calls:read")
    return registry.snapshot_payload()


@router.get("/api/dashboard/calls/{call_id}")
def get_dashboard_call(call_id: str, request: Request) -> dict[str, object]:
    _authorize_http(request, "calls:read")
    view = registry.get_call(call_id)
    if view is None:
        raise HTTPException(status_code=404, detail="call not found")
    return view.to_dict()


@router.post("/api/dashboard/calls/{call_id}/takeover")
def request_dashboard_takeover(call_id: str, request: Request) -> dict[str, object]:
    _authorize_http(request, "calls:control")
    session = call_service.get(call_id)
    if session is None:
        raise HTTPException(status_code=404, detail="call not found")
    if session.state in {CallState.TAKEOVER_REQUESTED, CallState.HUMAN_CALL}:
        view = registry.upsert_call(call_id, state=session.state)
        return {"status": "already_active", "call": view.to_dict()}
    if session.state is not CallState.AI_CALL:
        message = f"takeover unavailable in state {session.state.value}"
        if registry.get_call(call_id) is not None:
            registry.set_error(call_id, message)
        raise HTTPException(status_code=409, detail=message)

    # Exotel live bridge/transfer intentionally fails closed until account flow is configured.
    message = "human takeover bridge is not configured for this telephony account"
    registry.upsert_call(call_id, state=session.state, last_error=message)
    raise HTTPException(status_code=503, detail=message)


@router.post("/api/dashboard/calls/{call_id}/whisper")
def update_dashboard_whisper(
    call_id: str,
    body: WhisperControlRequest,
    request: Request,
) -> dict[str, object]:
    _authorize_http(request, "coach:use")
    session = call_service.get(call_id)
    if session is None:
        raise HTTPException(status_code=404, detail="call not found")
    view = registry.get_call(call_id)
    coach = _get_coach_session(call_id, view.stream_sid if view else None)

    try:
        if body.mode is CoachMode.OFF:
            coach.stop(reason="operator disabled coaching")
        elif body.mode is CoachMode.LISTEN_ONLY:
            coach.enter_listen_only()
        elif body.mode is CoachMode.WHISPER:
            coach.enter_whisper()

        if body.human_to_caller_muted is not None and body.mode is not CoachMode.OFF:
            coach.set_human_to_caller_mute(body.human_to_caller_muted)
    except WhisperCoachError as exc:
        registry.upsert_call(call_id, state=session.state, last_error=str(exc))
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    snap = coach.snapshot()
    registry.upsert_call(call_id, state=session.state, caller_number=session.caller_number)
    registry.set_error(call_id, None)
    updated = registry.update_coach_state(
        call_id,
        mode=snap.mode,
        human_to_caller_muted=snap.routing.human_to_caller_muted,
        caller_to_human_enabled=snap.routing.caller_to_human_enabled,
        suggestions=[msg.text for msg in snap.suggestions],
    )
    return {"status": "updated", "call": updated.to_dict()}


@router.post("/api/dashboard/calls/{call_id}/end")
def end_dashboard_call(call_id: str, request: Request) -> dict[str, object]:
    _authorize_http(request, "calls:end")
    session = call_service.get(call_id)
    if session is None:
        raise HTTPException(status_code=404, detail="call not found")
    if session.state not in {CallState.CALL_ENDED, CallState.POST_PROCESSING}:
        try:
            session = call_service.transition(call_id, CallState.CALL_ENDED)
        except InvalidCallTransition as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    coach = _coach_sessions.pop(call_id, None)
    if coach is not None:
        coach.stop(reason="operator ended call")

    updated = registry.upsert_call(
        call_id,
        state=session.state,
        caller_number=session.caller_number,
        connection_status=ConnectionState.DISCONNECTED,
    )
    registry.set_error(call_id, None)
    registry.update_coach_state(
        call_id,
        mode=CoachMode.OFF,
        human_to_caller_muted=True,
        caller_to_human_enabled=False,
        suggestions=(),
    )
    return {"status": "ended", "call": updated.to_dict()}


@router.websocket("/api/dashboard/ws")
async def dashboard_websocket(websocket: WebSocket) -> None:
    headers = {k.lower(): v for k, v in websocket.headers.items()}
    try:
        _authorize_headers(headers, "calls:read")
    except (AuthenticationError, AuthorizationError):
        await websocket.close(code=1008, reason="unauthorized dashboard access")
        return

    await websocket.accept()
    queue = registry.subscribe()
    try:
        await websocket.send_json(registry.snapshot_payload())
        while True:
            send_task = asyncio.create_task(queue.get())
            recv_task = asyncio.create_task(websocket.receive())
            done, pending = await asyncio.wait(
                {send_task, recv_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            if recv_task in done:
                message = recv_task.result()
                if message.get("type") == "websocket.disconnect":
                    return
            if send_task in done:
                await websocket.send_json(send_task.result())
    except WebSocketDisconnect:
        return
    finally:
        registry.unsubscribe(queue)
