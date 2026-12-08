"""Single supported API launcher; configure safe output before runtime imports."""

import argparse
import asyncio

from laicai.platform.safe_logging import (
    configure_safe_logging,
    emit_event,
    safe_asyncio_exception_handler,
)


def _event(event: str) -> None:
    try:
        emit_event(event)
    except BaseException:
        raise SystemExit("SERVER_LOGGING_UNAVAILABLE") from None


class _SafeParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        # argparse otherwise echoes untrusted argv, including accidental secrets.
        _event("server_failed")
        raise SystemExit(2)


def _port(value: str) -> int:
    number = int(value)
    if not 1 <= number <= 65535:
        raise ValueError
    return number


def _lifespan_failed(server) -> bool:
    lifecycle = getattr(server, "lifespan", None)
    return lifecycle is not None and any(
        getattr(lifecycle, flag, False)
        for flag in ("startup_failed", "shutdown_failed", "error_occurred")
    )


def _run(host: str, port: int, control_directory: str | None = None) -> bool:
    import uvicorn

    control = application = None
    if control_directory is not None:
        from laicai.platform.local_control import ServerControl

        control = ServerControl(control_directory, host=host, port=port)

    class SafeServer(uvicorn.Server):
        async def serve(self, sockets=None):
            asyncio.get_running_loop().set_exception_handler(safe_asyncio_exception_handler)
            await super().serve(sockets=sockets)

        async def startup(self, sockets=None):
            nonlocal application
            await super().startup(sockets=sockets)
            if self.started:
                if control is not None:
                    # Do not set should_exit in startup: Uvicorn's early-return
                    # branch would skip shutdown after an already-open lifespan.
                    try:
                        from laicai.main import app

                        application = app
                        control.started(application)
                    except BaseException as error:
                        control.failure = error
                _event("server_started")

        async def on_tick(self, counter):
            if self.started and control is not None and control.poll():
                self.should_exit = True
            return await super().on_tick(counter)

    # No reload child, access log, TRACE scope dump, proxy-header trust, or log
    # reconfiguration. In particular, never use Uvicorn's default log_config.
    config = uvicorn.Config(
        "laicai.main:app",
        host=host,
        port=port,
        log_config=None,
        log_level=None,
        access_log=False,
        proxy_headers=False,
        lifespan="on",
        ws="none",
    )
    server = SafeServer(config)
    try:
        server.run()
    except KeyboardInterrupt:
        # Uvicorn re-raises captured SIGINT after shutdown. Do not let that
        # interrupt path hide a real failure of the preceding cleanup.
        if _lifespan_failed(server):
            return False
        raise
    # Uvicorn reports a lifespan shutdown failure by flags, not by raising.
    # A socket having started does not make a failed cleanup a clean exit.
    lifespan = getattr(server, "lifespan", None)
    clean = server.started and lifespan is not None and not _lifespan_failed(server)
    if control is not None:
        if not clean:
            return False
        try:
            control.finish(server, application)
        except BaseException:
            return False
    return clean


def main() -> None:
    try:
        configure_safe_logging()
    except BaseException:
        raise SystemExit("SERVER_LOGGING_UNAVAILABLE") from None
    parser = _SafeParser(prog="laicai.server", allow_abbrev=False)
    parser.add_argument("--host", choices=("127.0.0.1", "::1", "0.0.0.0"), default="127.0.0.1")
    parser.add_argument("--port", type=_port, default=8000)
    parser.add_argument("--control-directory")
    args = parser.parse_args()
    try:
        started = (
            _run(args.host, args.port)
            if args.control_directory is None
            else _run(args.host, args.port, args.control_directory)
        )
    except KeyboardInterrupt:
        _event("server_stopped")
        return
    except (Exception, SystemExit):
        _event("server_failed")
        raise SystemExit(1) from None
    if not started:
        _event("server_failed")
        raise SystemExit(1)
    _event("server_stopped")


if __name__ == "__main__":
    main()
