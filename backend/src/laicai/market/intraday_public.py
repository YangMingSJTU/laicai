"""Explicitly enabled, public READ-ONLY monitor; never mount the private API.

LAICAI_PUBLIC_MONITOR_ENABLED=1 and LAICAI_PUBLIC_MONITOR_ALLOWED_ORIGIN must
be explicitly set. The original LAICAI_DATABASE_URL / LAICAI_INTRADAY_* read
settings are reused; LAICAI_PUBLIC_MONITOR_DATABASE_URL can select a separate
reader connection. This app does not authenticate, collect, migrate or write.
"""

import os
import re
from contextlib import asynccontextmanager
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import event
from sqlalchemy.engine import Engine, make_url
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.cors import CORSMiddleware

from laicai.market import intraday_service
from laicai.market.intraday_contract import configured_source
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.http_safety import HttpSafetyMiddleware
from laicai.platform.local_control import dispose_checked

_PATHS = {"/health", "/api/v1/monitor"}
_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Vary": "Origin",
}


def pages_origin(value):
    if type(value) is not str or len(value) > 300 or not value.isascii():
        raise ValueError("A single exact HTTPS Pages origin is required")
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    if (
        parsed.scheme != "https"
        or not host
        or "." not in host
        or len(host) > 253
        or parsed.netloc != host
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or any(ord(c) <= 32 or ord(c) == 127 for c in value)
        or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in host.split(".")
        )
    ):
        raise ValueError("A single exact HTTPS Pages origin is required")
    return value


def reject_pg_environment():
    # Even a complete URL does not bind every libpq parameter (e.g. hostaddr,
    # service and TLS defaults). Never inherit ambient connection overrides.
    if any(key.upper().startswith("PG") for key in os.environ):
        raise ValueError("PUBLIC_MONITOR_DATABASE_ENVIRONMENT_REJECTED")


def _engine(settings):
    reject_pg_environment()
    engine = create_database_engine(settings)
    if isinstance(engine, Engine):

        def before_native_connect(_dialect, _record, _arguments, _keywords):
            reject_pg_environment()

        # Recheck at the actual native connection, including replacement pool
        # connections long after application construction.
        event.listen(engine, "do_connect", before_native_connect)
    return engine


class PublicMonitorSettings(BaseSettings):
    """Independent public configuration; importing it never initializes the main app."""

    model_config = SettingsConfigDict(
        env_prefix="LAICAI_PUBLIC_MONITOR_",
        extra="ignore",
        hide_input_in_errors=True,
        populate_by_name=True,
    )

    enabled: bool = False
    allowed_origin: str | None = None
    database_url: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("LAICAI_PUBLIC_MONITOR_DATABASE_URL", "LAICAI_DATABASE_URL"),
        repr=False,
    )
    db_connect_timeout: Annotated[int, Field(ge=1, le=10)] = 3
    intraday_monitor_enabled: bool = Field(
        default=False, validation_alias="LAICAI_INTRADAY_MONITOR_ENABLED"
    )
    intraday_source_url: SecretStr | None = Field(
        default=None, validation_alias="LAICAI_INTRADAY_SOURCE_URL", repr=False
    )

    @field_validator("allowed_origin")
    @classmethod
    def origin(cls, value):
        return None if value is None else pages_origin(value)

    @field_validator("database_url")
    @classmethod
    def database(cls, value):
        if value is None:
            return None
        try:
            url = make_url(value.get_secret_value())
            if (
                url.drivername != "postgresql+psycopg"
                or url.host not in {"127.0.0.1", "::1"}
                or type(url.port) is not int
                or not 1 <= url.port <= 65535
                or not url.database
                or not url.username
                or not url.password
                or url.query
            ):
                raise ValueError
        except Exception:
            raise ValueError("An explicit local PostgreSQL reader URL is required") from None
        return value

    @field_validator("intraday_source_url")
    @classmethod
    def source(cls, value):
        return Settings.validate_intraday_source(value)

    @model_validator(mode="after")
    def explicit_origin(self):
        if self.enabled and self.allowed_origin is None:
            raise ValueError("An exact Pages origin is required before enabling public reads")
        if self.enabled:
            reject_pg_environment()
        return self

    def require_database_url(self):
        if self.database_url is None:
            raise RuntimeError("PUBLIC_MONITOR_DATABASE_NOT_CONFIGURED")
        return self.database_url.get_secret_value()


def _failure(status, code):
    return JSONResponse(
        status_code=status,
        content={"detail": {"code": code, "message": "公开监控暂不可读取。"}},
        headers=_HEADERS,
    )


class PublicReadBoundary:
    """A fixed ASGI allowlist outside CORS: private paths never reach routing."""

    def __init__(self, app, *, origin):
        self.app, self.origin = app, origin

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path, method = scope.get("path"), scope.get("method")
        raw = scope.get("raw_path", b"").split(b"?", 1)[0]
        if path not in _PATHS or raw and raw != path.encode("ascii"):
            return await _failure(404, "PUBLIC_MONITOR_NOT_FOUND")(scope, receive, send)
        if method not in {"GET", "OPTIONS"}:
            response = _failure(405, "PUBLIC_MONITOR_READ_ONLY")
            response.headers["Allow"] = "GET"
            return await response(scope, receive, send)
        if scope.get("query_string"):
            return await _failure(422, "PUBLIC_MONITOR_QUERY_INVALID")(scope, receive, send)
        origins = [value for key, value in scope.get("headers", []) if key.lower() == b"origin"]
        if len(origins) > 1 or origins and origins[0].decode("latin-1") != self.origin:
            return await _failure(403, "PUBLIC_MONITOR_ORIGIN_REJECTED")(scope, receive, send)
        if method == "OPTIONS" and not origins:
            return await _failure(405, "PUBLIC_MONITOR_READ_ONLY")(scope, receive, send)

        async def secured(message):
            if message["type"] == "http.response.start":
                message = dict(message)
                extra = [(key.lower().encode(), value.encode()) for key, value in _HEADERS.items()]
                message["headers"] = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() not in {name for name, _ in extra}
                ] + extra
            await send(message)

        return await self.app(scope, receive, secured)


def create_public_app(settings: PublicMonitorSettings | None = None):
    config = PublicMonitorSettings() if settings is None else settings
    # model_copy must not bypass the independent enable/origin/URL validation.
    config = PublicMonitorSettings.model_validate(vars(config))

    @asynccontextmanager
    async def lifespan(application):
        application.state.engine = None
        application.state.public_engine_cleanup_confirmed = False
        try:
            if config.enabled and config.database_url is not None:
                application.state.engine = _engine(config)
            yield
        finally:
            engine = application.state.engine
            if engine is not None:
                if dispose_checked(engine) is not True:
                    raise RuntimeError("PUBLIC_MONITOR_SHUTDOWN_UNCONFIRMED")
            application.state.public_engine_cleanup_confirmed = True
            application.state.engine = None

    app = FastAPI(
        title="Public read-only monitor",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
        redirect_slashes=False,
    )
    app.state.settings = config
    app.state.engine = None

    @app.get("/health")
    def health():
        # Static process configuration, never a DB or collector health claim.
        return JSONResponse(
            {
                "contract": "public-monitor-health/v1",
                "status": "disabled"
                if not config.enabled
                else ("unconfigured" if config.database_url is None else "alive"),
                "read_only": True,
            },
            headers=_HEADERS,
        )

    @app.get("/api/v1/monitor")
    def monitor(request: Request):
        if not config.enabled:
            return _failure(403, "PUBLIC_MONITOR_DISABLED")
        try:
            reject_pg_environment()
            if request.app.state.engine is None and configured_source(config) is not None:
                return _failure(503, "PUBLIC_MONITOR_DATABASE_NOT_CONFIGURED")
            # A deliberately unconfigured first publication uses the same empty,
            # truthful contract as the local reader. No DB/source is invented.
            result = intraday_service.read_monitor(request.app.state.engine, config)
            return JSONResponse(result, headers=_HEADERS)
        except Exception:
            return _failure(503, "PUBLIC_MONITOR_UNAVAILABLE")

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _error):
        return _failure(422, "PUBLIC_MONITOR_QUERY_INVALID")

    @app.exception_handler(StarletteHTTPException)
    async def rejected_request(_request, error):
        return _failure(405 if error.status_code == 405 else 404, "PUBLIC_MONITOR_NOT_FOUND")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[config.allowed_origin] if config.enabled else [],
        allow_methods=["GET"],
        allow_headers=[],
        allow_credentials=False,
        max_age=600,
    )
    app.add_middleware(PublicReadBoundary, origin=config.allowed_origin if config.enabled else None)
    app.add_middleware(HttpSafetyMiddleware)
    return app
