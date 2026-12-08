"""Bounded login surface; authentication and optional audit persistence stay independent."""

import asyncio
import json

from fastapi import APIRouter, Request
from starlette.responses import JSONResponse

from laicai.platform.access_control import AccessRejected, rejection, session_dto
from laicai.platform.access_observation_runtime import run_access_task
from laicai.platform.access_password import password_bytes
from laicai.platform.sensitive_access_capture import context_from_scope
from laicai.platform.sensitive_access_runtime import (
    capture_rejection,
    login_observed,
    logout_observed,
)

router = APIRouter(prefix="/auth", tags=["access"])
NO_STORE = {"Cache-Control": "no-store"}
BODY_READ_TIMEOUT = 10


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


async def _body(request):
    try:
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise ValueError
        length = request.headers.get("content-length")
        if length is not None and (not length.isdecimal() or int(length) > 1024):
            raise ValueError
        raw = bytearray()
        async with asyncio.timeout(BODY_READ_TIMEOUT):
            async for piece in request.stream():
                if len(raw) + len(piece) > 1024:
                    raise ValueError
                raw.extend(piece)
        result = json.loads(raw.decode("utf-8", errors="strict"), object_pairs_hook=_unique)
        if type(result) is not dict:
            raise ValueError
        return result
    except TimeoutError:
        raise AccessRejected("ACCESS_REQUEST_TIMED_OUT", 408) from None
    except Exception:
        raise AccessRejected("ACCESS_REQUEST_REJECTED", 400) from None


@router.get("/session")
def session(request: Request):
    runtime = request.app.state.access_runtime
    if not runtime.enabled:
        payload = session_dto(None, None, enabled=False)
    else:
        _, current, remaining = request.scope["laicai.access_session"]
        payload = session_dto(current, remaining)
    return JSONResponse(payload, headers=NO_STORE)


@router.post("/login")
async def login(request: Request):
    runtime = request.app.state.access_runtime
    context = context_from_scope(request.scope)
    if not runtime.enabled:
        error = AccessRejected("ACCESS_DISABLED", 409)
        registration = await run_access_task(
            context, capture_rejection, context, "access.login", error
        )
        response = rejection(error)
        response.headers.update(registration.headers())
        return response
    try:
        body = await _body(request)
        if set(body) != {"password"} or type(body["password"]) is not str:
            raise AccessRejected("ACCESS_REQUEST_REJECTED", 400)
        try:
            password_bytes(body["password"])
        except ValueError:
            raise AccessRejected("ACCESS_REQUEST_REJECTED", 400) from None
        old_token, _, _ = request.scope["laicai.access_session"]
        decision = await run_access_task(
            context, login_observed, runtime, body["password"], old_token, context
        )
        if decision.error is not None:
            response = rejection(decision.error)
            response.headers.update(decision.registration.headers())
            return response
        response = JSONResponse(decision.payload, headers=NO_STORE)
        response.headers.update(decision.registration.headers())
        response.set_cookie(
            runtime.cookie_name,
            decision.token,
            httponly=True,
            samesite="strict",
            path="/",
            secure=runtime.target[0] == "https",
            max_age=8 * 60 * 60,
        )
        return response
    except AccessRejected as error:
        registration = await run_access_task(
            context, capture_rejection, context, "access.login", error
        )
        response = rejection(error)
        response.headers.update(registration.headers())
        return response


@router.post("/logout")
async def logout(request: Request):
    runtime = request.app.state.access_runtime
    context = context_from_scope(request.scope)
    if not runtime.enabled:
        error = AccessRejected("ACCESS_DISABLED", 409)
        registration = await run_access_task(
            context, capture_rejection, context, "access.logout", error
        )
        response = rejection(error)
        response.headers.update(registration.headers())
        return response
    try:
        if await _body(request) != {}:
            raise AccessRejected("ACCESS_REQUEST_REJECTED", 400)
        token, _, _ = request.scope["laicai.access_session"]
        registration = await run_access_task(context, logout_observed, runtime, token, context)
        response = JSONResponse(session_dto(None, None), headers=NO_STORE)
        response.headers.update(registration.headers())
        response.delete_cookie(
            runtime.cookie_name,
            httponly=True,
            samesite="strict",
            path="/",
            secure=runtime.target[0] == "https",
        )
        return response
    except AccessRejected as error:
        registration = await run_access_task(
            context, capture_rejection, context, "access.logout", error
        )
        response = rejection(error)
        response.headers.update(registration.headers())
        return response
