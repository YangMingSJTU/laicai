"""Explicit finite profile collection; HTTP reads never perform external IO."""

import importlib
import json
import logging
import re
import sys

from laicai.platform.safe_logging import configure_safe_logging

# CLI dependencies load only after the safe sink. Named slots keep finite
# orchestration tests injectable and avoid fetching anything during import.
Session = Instrument = INSTRUMENT_ID = ProfileRejected = _identity = publish = None
collect = Settings = create_database_engine = database_health = None
_RUNTIME = {
    "Session": ("sqlalchemy.orm", "Session"),
    "Instrument": ("laicai.market.models", "Instrument"),
    "INSTRUMENT_ID": ("laicai.market.profile_contract", "INSTRUMENT_ID"),
    "ProfileRejected": ("laicai.market.profiles", "ProfileRejected"),
    "_identity": ("laicai.market.profiles", "_identity"),
    "publish": ("laicai.market.profiles", "publish"),
    "collect": ("laicai.market.providers.sse_profiles", "collect_bounded"),
    "Settings": ("laicai.platform.config", "Settings"),
    "create_database_engine": ("laicai.platform.database", "create_database_engine"),
    "database_health": ("laicai.platform.health", "database_health"),
}


def _load_runtime():
    for name, (module, attribute) in _RUNTIME.items():
        if globals()[name] is None:
            globals()[name] = getattr(importlib.import_module(module), attribute)


class _CleanupWitness(logging.Handler):
    """Observe severity only; never render exception/message/connection repr."""

    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.failed = False

    def emit(self, record):
        self.failed = True


def _dispose(engine):
    witness = _CleanupWitness()
    logger = None
    try:
        candidate = getattr(getattr(engine, "pool", None), "logger", None)
        # SQLAlchemy echo pools use InstanceLogger rather than logging.Logger.
        if not isinstance(candidate, logging.Logger):
            candidate = getattr(candidate, "logger", None)
        if isinstance(candidate, logging.Logger):
            logger = candidate
            logger.addHandler(witness)
    except Exception:
        witness.failed = True
    try:
        engine.dispose()
    except (Exception, SystemExit):
        witness.failed = True
    finally:
        if logger is not None:
            try:
                logger.removeHandler(witness)
            except Exception:
                witness.failed = True
        witness.close()
    return not witness.failed


def collect_and_publish(engine):
    _load_runtime()
    if database_health(engine).status != "ready":
        raise ProfileRejected("PROFILE_DATABASE_NOT_READY")
    # Refuse absent/conflicting identities and withdrawn access before networking.
    with Session(engine) as session:
        identity = session.get(Instrument, INSTRUMENT_ID)
        _identity(identity)
        if identity.capabilities.get("profile", {}).get("status") == "disabled":
            raise ProfileRejected("PROFILE_DISABLED")
    batch = collect()
    with Session(engine) as session, session.begin():
        return publish(session, batch)


def main(argv=None):
    try:
        configure_safe_logging()
    except BaseException:
        print('{"status":"failed","reason_code":"PROFILE_LOGGING_UNAVAILABLE"}')
        return 1
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print("Usage: python -m laicai.market.profile_collection --once")
        return 0
    if args != ["--once"]:
        print('{"status":"rejected","reason_code":"PROFILE_COMMAND_REQUIRED"}')
        return 2
    engine = None
    output = {"status": "failed", "reason_code": "PROFILE_COLLECTION_UNAVAILABLE"}
    code = 1
    try:
        _load_runtime()
        settings = Settings()
        if not settings.fund_profiles_enabled:
            print('{"status":"rejected","reason_code":"PROFILE_COLLECTION_DISABLED"}')
            return 2
        engine = create_database_engine(settings)
        result = collect_and_publish(engine)
        # Only locally generated, validated public fields; never a provider repr.
        if (
            type(result) is not dict
            or set(result) != {"snapshot_id", "created"}
            or not isinstance(result["snapshot_id"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", result["snapshot_id"])
            or type(result["created"]) is not bool
        ):
            raise ValueError
        output = {"status": "published", **result}
        code = 0
    except (Exception, SystemExit):
        # Detailed controlled codes remain available to typed in-process callers.
        pass
    finally:
        if engine is not None and not _dispose(engine):
            code = 1
            output = {"status": "failed", "reason_code": "PROFILE_CLEANUP_FAILED"}
    print(json.dumps(output, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
