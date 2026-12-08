"""Opt-in, read-only browser acceptance against the existing isolated database.

This harness never seeds data, migrates a schema, registers an evidence provider,
or approves a source. Port 8016 is reserved before opening a database connection.
The normal API and built frontend are served without overriding route semantics.
"""

import argparse
import json
import os
import socket
import sys
from pathlib import Path

import uvicorn
from sqlalchemy import text

from laicai.main import create_app
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health

DATABASE = "laicai_test_pipeline20260916"
PORT = 8016
ISOLATION_FLAGS = ("LAICAI_READINESS_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")


def checked_engine(settings: Settings):
    engine = create_database_engine(settings)
    try:
        if engine.url.database != DATABASE:
            raise RuntimeError("the exact dedicated readiness acceptance database is required")
        with engine.connect() as connection, connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            if connection.scalar(text("SELECT current_database()")) != DATABASE:
                raise RuntimeError("connected database did not match the isolation declaration")
        if database_health(engine).status != "ready":
            raise RuntimeError("migrate the isolated test database before readiness acceptance")
        return engine
    except Exception:
        engine.dispose()
        raise


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, choices=[PORT], default=PORT)
    args = parser.parse_args(argv)
    if any(os.environ.get(name) != "1" for name in ISOLATION_FLAGS):
        raise RuntimeError("both readiness acceptance isolation flags are required")
    static_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if not (static_dir / "index.html").is_file():
        raise RuntimeError("build frontend/dist before readiness acceptance")
    settings = Settings(static_dir=static_dir)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", args.port))
        listener.listen(128)
        listener.setblocking(False)
        # The reserved socket and double database identity checks precede app startup.
        engine = checked_engine(settings)
        engine.dispose()
        application = create_app(settings)
        print(
            "LAICAI_READINESS_READY="
            + json.dumps({"port": PORT, "read_only": True, "fixture_seeded": False}),
            flush=True,
        )
        uvicorn.Server(
            uvicorn.Config(
                application,
                host="127.0.0.1",
                port=args.port,
                access_log=False,
            )
        ).run(sockets=[listener])


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Avoid echoing exception details that can include connection credentials.
        print(f"Readiness fixture failed ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
