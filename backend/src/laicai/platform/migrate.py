"""Run business migrations and initialize the pinned queue schema, repeatably."""

import importlib
import io
import sys
from contextlib import redirect_stderr, redirect_stdout
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING

from laicai.platform.safe_logging import configure_safe_logging

if TYPE_CHECKING:
    from laicai.platform.config import Settings
else:
    Settings = None

psycopg = command = Config = SchemaManager = None
_RUNTIME = {
    "psycopg": ("psycopg", None),
    "command": ("alembic.command", None),
    "Config": ("alembic.config", "Config"),
    "SchemaManager": ("procrastinate.schema", "SchemaManager"),
    "Settings": ("laicai.platform.config", "Settings"),
}
_SUCCESS = "Business and queue schemas are ready; source collection is configured separately."
_DIAGNOSTICS = {
    "arguments": '{"status":"rejected","reason_code":"MIGRATION_ARGUMENTS_REJECTED"}',
    "runtime": '{"status":"unconfirmed","reason_code":"MIGRATION_UNCONFIRMED"}',
    "logging": '{"status":"unconfirmed","reason_code":"MIGRATION_LOGGING_UNAVAILABLE"}',
}


def _load_runtime():
    for name, (package, attribute) in _RUNTIME.items():
        if globals()[name] is None:
            module = importlib.import_module(package)
            globals()[name] = module if attribute is None else getattr(module, attribute)


class _RuntimeOutput(io.TextIOBase):
    """Discard direct Python output without retaining provider or driver text."""

    @property
    def encoding(self):
        return "utf-8"

    def writable(self):
        return True

    def write(self, text):
        return len(text)


def _diagnostic(kind):
    try:
        print(_DIAGNOSTICS[kind], file=sys.stderr)
    except BaseException:
        # A broken destination must not invoke an unsafe exception fallback.
        pass


def initialize_queue(settings: "Settings") -> None:
    _load_runtime()
    # Queue DDL and its version receipt commit together. An existing unknown schema is
    # not guessed to be compatible and is never automatically dropped/re-created.
    with psycopg.connect(settings.psycopg_conninfo(), connect_timeout=3) as connection:
        connection.execute("SELECT pg_advisory_xact_lock(193712348)")
        exists = connection.execute("SELECT to_regclass('public.procrastinate_jobs')").fetchone()[0]
        installed = connection.execute(
            "SELECT value FROM platform_metadata WHERE key = 'queue_schema_version'"
        ).fetchone()
        current_version = version("procrastinate")
        if exists is not None:
            if installed is None or installed[0] != current_version:
                raise RuntimeError("Queue schema version differs; apply a reviewed queue migration")
            return
        if installed is not None:
            raise RuntimeError("Queue schema is missing but its version receipt exists")
        connection.execute(SchemaManager.get_schema(), prepare=False)
        connection.execute(
            "INSERT INTO platform_metadata (key, value) VALUES ('queue_schema_version', %s)",
            (current_version,),
        )


def main() -> None:
    # This callable remains usable by in-process migration callers. Only _cli
    # owns argument parsing, logging configuration and process exit semantics.
    _load_runtime()
    settings = Settings()
    settings.require_database_url()
    backend_root = Path(__file__).resolve().parents[3]
    config = Config(str(backend_root / "alembic.ini"))
    command.upgrade(config, "head")
    initialize_queue(settings)
    print(_SUCCESS)


def _cli(argv=None):
    try:
        configure_safe_logging()
    except BaseException:
        _diagnostic("logging")
        return 1
    try:
        args = list(sys.argv[1:] if argv is None else argv)
    except BaseException:
        _diagnostic("arguments")
        return 2
    if args and args != ["--help"]:
        _diagnostic("arguments")
        return 2
    try:
        if args == ["--help"]:
            print("Usage: python -m laicai.platform.migrate [--help]")
            return 0
        # The safe handler already owns the original stderr. Suppress arbitrary
        # direct runtime prints without mixing them into the public result.
        with redirect_stdout(_RuntimeOutput()), redirect_stderr(_RuntimeOutput()):
            main()
        print(_SUCCESS)
    except BaseException as error:
        # Alembic and queue setup are separate stages: neither an exception nor
        # an interrupt proves that previously committed migrations rolled back.
        _diagnostic("runtime")
        return 130 if isinstance(error, KeyboardInterrupt) else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
