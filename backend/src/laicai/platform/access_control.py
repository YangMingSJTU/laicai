"""Default-off, single-process access boundary with bounded in-memory sessions.

No database, credential persistence, proxy trust or financial authorization lives
here. A process restart revokes every session. Authentication does not replace
the existing, narrower business write-origin guards.
"""

import hashlib
import hmac
import json
import math
import re
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass
from urllib.parse import urlsplit

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from laicai.platform.access_password import valid_verifier, verify_password

_HEX = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_DOMAIN = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\Z", re.ASCII)
_PUBLIC = frozenset({"/", "/market", "/strategies", "/simulation"})
_AUTH = "/api/v1/auth/"
_SAFE = frozenset({"GET", "HEAD", "OPTIONS"})
_CONTRACT = "single-user-session/v1"
_STATE = "laicai.access_session"
PROBE_HEADER = b"x-laicai-local-probe"
_HEADER_LIMITS = {
    b"host": 255,
    b"origin": 255,
    b"cookie": 4096,
    b"x-laicai-csrf": 64,
    b"x-laicai-request": 32,
    b"sec-fetch-site": 32,
    b"content-length": 20,
    b"content-type": 128,
    PROBE_HEADER: 64,
    b"authorization": 4096,
    b"transfer-encoding": 64,
    b"forwarded": 1024,
    b"x-forwarded-host": 255,
    b"x-forwarded-proto": 32,
    b"x-forwarded-for": 1024,
}
_RESPONSE_HEADERS = (
    (b"cache-control", b"no-store"),
    (b"x-frame-options", b"DENY"),
    (b"content-security-policy", b"frame-ancestors 'none'"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
)
_REPLACED_RESPONSE_HEADERS = frozenset(key for key, _value in _RESPONSE_HEADERS)
ABSOLUTE_SECONDS, IDLE_SECONDS = 8 * 60 * 60, 30 * 60


def canonical_origin(value: str) -> tuple[str, str, int]:
    try:
        if type(value) is not str or len(value) > 255 or not value.isascii():
            raise ValueError
        parsed = urlsplit(value)
        hostname = parsed.hostname
        if (
            parsed.scheme not in {"http", "https"}
            or not hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
            or not (_DOMAIN.fullmatch(hostname) or hostname == "::1")
            or any(
                not label or label.startswith("-") or label.endswith("-")
                for label in hostname.split(".")
            )
        ):
            raise ValueError
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if not 1 <= port <= 65535:
            raise ValueError
        host = f"[{hostname}]" if ":" in hostname else hostname
        suffix = "" if port == (443 if parsed.scheme == "https" else 80) else f":{port}"
        if value != f"{parsed.scheme}://{host}{suffix}":
            raise ValueError
        if parsed.scheme == "http" and hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError
        return parsed.scheme, hostname, port
    except (ValueError, TypeError):
        raise ValueError("ACCESS_CONFIGURATION_INVALID") from None


def validate_configuration(settings) -> None:
    if not settings.auth_enabled:
        return
    if settings.auth_origin is None or settings.auth_password_hash is None:
        raise ValueError("ACCESS_CONFIGURATION_INVALID")
    canonical_origin(settings.auth_origin)
    if not valid_verifier(settings.auth_password_hash.get_secret_value()):
        raise ValueError("ACCESS_CONFIGURATION_INVALID")


def access_policy_fingerprint(settings) -> str:
    validate_configuration(settings)
    policy = {
        "contract": "local-access-policy/v1",
        "mode": "password" if settings.auth_enabled else "disabled",
        "origin": settings.auth_origin if settings.auth_enabled else None,
        "browser_protocol": "single-user-session/v1",
        "control_protocol": "local-api-probe/v1",
    }
    preview_path = getattr(settings, "restore_preview_descriptor", None)
    if preview_path is not None:
        from laicai.platform import local_backup_tools
        from laicai.platform.restore_preview_contract import (
            WORKSPACE,
            PreviewRejected,
            descriptor_digest,
            load_descriptor,
        )

        descriptor = load_descriptor(preview_path)
        release = local_backup_tools.describe_release(WORKSPACE)
        if settings.static_dir != WORKSPACE / "frontend/dist" or any(
            release[key] != getattr(descriptor, key)
            for key in ("backend_fingerprint", "frontend_fingerprint")
        ):
            raise PreviewRejected("RESTORE_PREVIEW_CONFIGURATION_INVALID")
        policy["application_mode"] = "restore_preview"
        policy["restore_preview_policy"] = descriptor_digest(descriptor)
    raw = json.dumps(policy, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return hashlib.sha256(b"laicai-local-access-policy/v1\0" + raw).hexdigest()


def intraday_configuration_summary(settings) -> dict:
    """Configured monitor identity only; no network, source rights or runtime proof."""
    source = getattr(settings, "intraday_source_url", None)
    source_fingerprint = None
    if source is not None:
        source_fingerprint = hashlib.sha256(
            b"laicai-private-intraday-source/v1\0" + source.get_secret_value().encode("utf-8")
        ).hexdigest()
    return {
        "intraday_monitor_enabled": getattr(settings, "intraday_monitor_enabled", False),
        "intraday_source_fingerprint": source_fingerprint,
    }


def access_configuration_fingerprint(settings) -> str:
    policy = access_policy_fingerprint(settings)
    verifier = settings.auth_password_hash.get_secret_value() if settings.auth_enabled else None
    values = [policy, verifier]
    monitor = intraday_configuration_summary(settings)
    if monitor["intraday_monitor_enabled"] or monitor["intraday_source_fingerprint"] is not None:
        values.append({"contract": "local-intraday-configuration/v1", **monitor})
    raw = json.dumps(values, separators=(",", ":"), ensure_ascii=True).encode()
    return hashlib.sha256(b"laicai-private-access-configuration/v1\0" + raw).hexdigest()


class AccessRejected(ValueError):
    def __init__(self, code: str, status: int = 403, retry_after: int | None = None):
        self.code, self.status, self.retry_after = code, status, retry_after
        super().__init__(code)


@dataclass
class Session:
    csrf_token: str
    issued: float
    touched: float


def session_dto(session: Session | None, remaining: int | None, *, enabled=True):
    return {
        "contract": _CONTRACT,
        "mode": "password" if enabled else "disabled",
        "state": "authenticated" if session else "anonymous" if enabled else "disabled",
        "csrf_token": session.csrf_token if session else None,
        "expires_in_seconds": remaining if session else None,
    }


class AccessRuntime:
    def __init__(self, settings, *, clock=None):
        validate_configuration(settings)
        self.enabled = settings.auth_enabled
        self.origin = settings.auth_origin if self.enabled else None
        self.target = canonical_origin(self.origin) if self.enabled else None
        self.cookie_name = (
            "__Host-laicai-session"
            if self.target and self.target[0] == "https"
            else "laicai-local-session"
        )
        preview_path = getattr(settings, "restore_preview_descriptor", None)
        if preview_path is not None:
            from laicai.platform.restore_preview_contract import load_descriptor

            self.cookie_name += "-restore-" + load_descriptor(preview_path).preview_id
        self._verifier = settings.auth_password_hash.get_secret_value() if self.enabled else None
        self.policy_fingerprint = access_policy_fingerprint(settings)
        self.configuration_fingerprint = access_configuration_fingerprint(settings)
        self._probe_key = self._probe_target = None
        self._clock = clock or time.monotonic
        self._sessions: dict[str, Session] = {}
        self._attempts: deque[float] = deque(maxlen=5)
        self._hash_active = False
        self._generation = 0
        self._lock = threading.Lock()

    def clear(self):
        with self._lock:
            self._sessions.clear()
            self._attempts.clear()
            # A late KDF from a previous lifecycle must not resurrect a session.
            self._generation += 1
            self._probe_key = self._probe_target = None

    def bind_probe(self, key, *, host, port, configuration_fingerprint):
        if (
            self._probe_key is not None
            or type(key) is not str
            or not _HEX.fullmatch(key)
            or host != "127.0.0.1"
            or type(port) is not int
            or not 1024 <= port <= 65535
            or not hmac.compare_digest(configuration_fingerprint, self.configuration_fingerprint)
            or self.enabled
            and self.target != ("http", host, port)
        ):
            raise ValueError("ACCESS_CONFIGURATION_INVALID")
        self._probe_key, self._probe_target = key, (host, port)

    def require_probe(self, scope, headers):
        target = self._probe_target
        key = headers.get(PROBE_HEADER, "")
        path = scope.get("path")
        if (
            target is None
            or self._probe_key is None
            or not _HEX.fullmatch(key)
            or not hmac.compare_digest(key, self._probe_key)
            or scope.get("method") != "GET"
            or path not in {"/api/v1/runtime", "/api/v1/ready"}
            or scope.get("raw_path") != path.encode("ascii")
            or scope.get("query_string") != b""
            or scope.get("scheme") != "http"
            or scope.get("client", (None,))[0] != "127.0.0.1"
            or tuple(scope.get("server") or ()) != target
            or headers.get(b"host") != f"{target[0]}:{target[1]}"
            or headers.get(b"origin") != f"http://{target[0]}:{target[1]}"
            or headers.get(b"content-length") not in {None, "0"}
            or headers.get(b"sec-fetch-site", "none") not in {"same-origin", "none"}
            or any(
                name in headers
                for name in (
                    b"cookie",
                    b"authorization",
                    b"x-laicai-csrf",
                    b"x-laicai-request",
                    b"transfer-encoding",
                    b"forwarded",
                    b"x-forwarded-host",
                    b"x-forwarded-proto",
                    b"x-forwarded-for",
                )
            )
        ):
            raise AccessRejected("ACCESS_AUTHENTICATION_REQUIRED", 401)

    def _key(self, token):
        return hashlib.sha256(token.encode("ascii")).hexdigest()

    def _remaining(self, session, now):
        remaining = min(
            session.issued + ABSOLUTE_SECONDS - now, session.touched + IDLE_SECONDS - now
        )
        # Do not advertise a positive integral TTL beyond the actual server deadline.
        return max(0, math.floor(remaining))

    def _prune(self, now):
        self._sessions = {
            key: session
            for key, session in self._sessions.items()
            if self._remaining(session, now) > 0
        }

    def authenticate(self, token, *, touch=True):
        if token is None or not _HEX.fullmatch(token):
            return None, None
        with self._lock:
            now = self._clock()
            self._prune(now)
            session = self._sessions.get(self._key(token))
            if session is None:
                return None, None
            if touch:
                session.touched = now
            return session, self._remaining(session, now)

    def login(self, password, old_token=None):
        # The active flag stays held inside this synchronous function until the
        # actual KDF finishes, even if its awaiting ASGI request is cancelled.
        with self._lock:
            now = self._clock()
            while self._attempts and self._attempts[0] <= now - 60:
                self._attempts.popleft()
            if self._hash_active or len(self._attempts) >= 5:
                retry = 1 if self._hash_active else max(1, math.ceil(60 - now + self._attempts[0]))
                raise AccessRejected("ACCESS_LOGIN_THROTTLED", 429, retry)
            self._attempts.append(now)
            self._hash_active = True
            generation = self._generation
        try:
            if not verify_password(password, self._verifier):
                raise AccessRejected("ACCESS_LOGIN_REJECTED", 401)
            with self._lock:
                if generation != self._generation:
                    raise AccessRejected("ACCESS_LOGIN_UNAVAILABLE", 503)
                now = self._clock()
                self._prune(now)
                token = secrets.token_hex(32)
                key = self._key(token)
                if key in self._sessions:
                    raise AccessRejected("ACCESS_LOGIN_UNAVAILABLE", 503)
                csrf_token = secrets.token_hex(32)
                if old_token is not None and _HEX.fullmatch(old_token):
                    self._sessions.pop(self._key(old_token), None)
                while len(self._sessions) >= 8:
                    oldest = min(self._sessions, key=lambda key: self._sessions[key].issued)
                    del self._sessions[oldest]
                session = Session(csrf_token, now, now)
                self._sessions[key] = session
                return token, session_dto(session, self._remaining(session, now))
        finally:
            with self._lock:
                self._hash_active = False

    def logout(self, token):
        if token is not None and _HEX.fullmatch(token):
            with self._lock:
                self._sessions.pop(self._key(token), None)


def _headers(scope):
    values = {}
    for name, value in scope.get("headers", []):
        key = name.lower()
        if key in _HEADER_LIMITS:
            if key in values or len(value) > _HEADER_LIMITS[key]:
                raise AccessRejected("ACCESS_REQUEST_REJECTED", 400)
            values[key] = value.decode("latin-1")
    return values


def _cookie(headers, name):
    found = None
    for piece in headers.get(b"cookie", "").split(";"):
        item = piece.strip()
        key, separator, value = item.partition("=")
        if key == name:
            if found is not None or not separator or not _HEX.fullmatch(value):
                raise AccessRejected("ACCESS_REQUEST_REJECTED", 400)
            found = value
    return found


def rejection(error):
    headers = {"Cache-Control": "no-store"}
    if error.retry_after is not None:
        headers["Retry-After"] = str(error.retry_after)
    return JSONResponse(
        {"detail": {"code": error.code, "message": "������֤δͨ���������¼���¼״̬��"}},
        status_code=error.status,
        headers=headers,
    )


class AccessMiddleware:
    def __init__(self, app: ASGIApp, runtime: AccessRuntime):
        self.app, self.runtime = app, runtime

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] not in {"http", "websocket"} or (
            not self.runtime.enabled
            and not any(name.lower() == PROBE_HEADER for name, _value in scope.get("headers", []))
        ):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return

        async def no_store(message):
            if message["type"] == "http.response.start":
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() not in _REPLACED_RESPONSE_HEADERS
                ]
                message = {**message, "headers": [*headers, *_RESPONSE_HEADERS]}
            await send(message)

        try:
            headers = _headers(scope)
            if PROBE_HEADER in headers:
                self.runtime.require_probe(scope, headers)
                await self.app(scope, receive, no_store)
                return
            self._check_target(scope, headers)
            method, path = scope.get("method"), scope.get("path", "")
            token = _cookie(headers, self.runtime.cookie_name)
            session, remaining = self.runtime.authenticate(token, touch=False)
            scope[_STATE] = (token, session, remaining)
            if path.startswith(_AUTH):
                if scope.get("query_string"):
                    raise AccessRejected("ACCESS_REQUEST_REJECTED", 400)
                if path == _AUTH + "session" and method == "GET":
                    pass
                elif path == _AUTH + "login" and method == "POST":
                    if (
                        headers.get(b"origin") != self.runtime.origin
                        or headers.get(b"x-laicai-request") != "same-origin"
                    ):
                        raise AccessRejected("ACCESS_ORIGIN_REJECTED")
                else:
                    self._require_session(session)
                    if method not in _SAFE:
                        self._check_csrf(headers, session)
            elif method in {"GET", "HEAD"} and (path in _PUBLIC or path.startswith("/assets/")):
                pass
            else:
                self._require_session(session)
                if method not in _SAFE:
                    self._check_csrf(headers, session)
                # Failed CSRF, public assets and passive session checks do not
                # keep an otherwise idle session alive.
                session, remaining = self.runtime.authenticate(token)
                self._require_session(session)
                scope[_STATE] = (token, session, remaining)
            await self.app(scope, receive, no_store)
        except AccessRejected as error:
            response = rejection(error)
            action = {
                "/api/v1/auth/login": "access.login",
                "/api/v1/auth/logout": "access.logout",
            }.get(scope.get("path"))
            if action is not None:
                from laicai.platform.access_observation_runtime import run_access_task
                from laicai.platform.sensitive_access_capture import context_from_scope
                from laicai.platform.sensitive_access_runtime import capture_rejection

                context = context_from_scope(scope)
                registration = await run_access_task(
                    context, capture_rejection, context, action, error
                )
                response.headers.update(registration.headers())
            await response(scope, receive, no_store)

    def _check_target(self, scope, headers):
        try:
            scheme, _host, _port = self.runtime.target
            authority = headers.get(b"host")
            if scope.get("scheme") != scheme or authority != self.runtime.origin.split("://", 1)[1]:
                raise ValueError
            if headers.get(b"origin", self.runtime.origin) != self.runtime.origin:
                raise ValueError
            if headers.get(b"sec-fetch-site", "same-origin") not in {"same-origin", "none"}:
                raise ValueError
        except (ValueError, TypeError):
            raise AccessRejected("ACCESS_ORIGIN_REJECTED") from None

    def _require_session(self, session):
        if session is None:
            raise AccessRejected("ACCESS_AUTHENTICATION_REQUIRED", 401)

    def _check_csrf(self, headers, session):
        csrf = headers.get(b"x-laicai-csrf", "")
        if (
            headers.get(b"origin") != self.runtime.origin
            or not _HEX.fullmatch(csrf)
            or not hmac.compare_digest(csrf, session.csrf_token)
        ):
            raise AccessRejected("ACCESS_CSRF_REJECTED")
