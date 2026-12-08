"""Safe, loopback-only launcher for the independently enabled public reader.

python -m laicai.market.intraday_public_server --port 8060
Never exposes laicai.main and never starts a collector. Stop with Ctrl+C.
"""

import argparse
import asyncio

from laicai.platform.safe_logging import (
    configure_safe_logging,
    emit_event,
    safe_asyncio_exception_handler,
)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("PUBLIC_MONITOR_ARGUMENTS_INVALID")


def _port(value):
    try:
        number = int(value)
        if not 1 <= number <= 65535:
            raise ValueError
        return number
    except Exception:
        raise argparse.ArgumentTypeError("Invalid port") from None


def _run(settings, port):
    import uvicorn

    from laicai.market.intraday_public import create_public_app

    class SafeServer(uvicorn.Server):
        async def serve(self, sockets=None):
            asyncio.get_running_loop().set_exception_handler(safe_asyncio_exception_handler)
            await super().serve(sockets=sockets)

    application = create_public_app(settings)
    server = SafeServer(
        uvicorn.Config(
            application,
            host="127.0.0.1",
            port=port,
            access_log=False,
            log_config=None,
            log_level=None,
            proxy_headers=False,
            server_header=False,
            lifespan="on",
            ws="none",
        )
    )
    try:
        server.run()
    except KeyboardInterrupt:
        # Uvicorn may re-raise the signal only after cooperative shutdown.
        pass
    lifecycle = getattr(server, "lifespan", None)
    return (
        server.started
        and lifecycle is not None
        and not any(
            getattr(lifecycle, flag, False)
            for flag in ("startup_failed", "shutdown_failed", "error_occurred")
        )
        and getattr(application.state, "public_engine_cleanup_confirmed", False) is True
    )


def main(argv=None):
    try:
        configure_safe_logging()
    except BaseException:
        return 3
    parser = _Parser(prog="laicai.market.intraday_public_server", allow_abbrev=False)
    parser.add_argument("--port", type=_port, default=8060)
    try:
        args = parser.parse_args(argv)
    except ValueError:
        emit_event("server_failed")
        return 2
    try:
        from laicai.market.intraday_public import PublicMonitorSettings

        settings = PublicMonitorSettings()
        if not settings.enabled:
            emit_event("server_failed")
            return 2
        successful = _run(settings, args.port)
    except BaseException:
        emit_event("server_failed")
        return 3
    emit_event("server_stopped" if successful else "server_failed")
    return 0 if successful else 3


if __name__ == "__main__":
    raise SystemExit(main())
