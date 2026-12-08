"""Shared simulation identity admission, deliberately independent of source policy.

This identifies the original account and database. It never grants a provider,
evidence, order or real-data approval, and is safe for historical reads/stopping.
"""

import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select, text

from laicai.market.models import Instrument


class SubjectRejected(ValueError):
    def __init__(self, code="SIMULATION_MODE_IDENTITY_MISMATCH"):
        self.code = code
        super().__init__(code)


def mode_for(instrument_id):
    if type(instrument_id) is not str or not re.fullmatch(
        r"[A-Z][A-Z0-9]{1,15}:[A-Za-z0-9][A-Za-z0-9._-]{0,63}", instrument_id
    ):
        raise SubjectRejected()
    return "fixture" if instrument_id.startswith("TEST:") else "real"


def require_mode(instrument_id, mode):
    if type(mode) is not str or mode not in {"real", "fixture"} or mode_for(instrument_id) != mode:
        raise SubjectRejected()
    return mode


def require_database(session, mode):
    if type(mode) is not str or mode not in {"real", "fixture"}:
        raise SubjectRejected()
    bind = session.get_bind()
    configured = getattr(bind, "engine", bind).url.database
    actual = session.scalar(text("SELECT current_database()"))
    if not isinstance(configured, str) or not configured or actual != configured:
        raise SubjectRejected(
            "FIXTURE_TEST_DATABASE_REQUIRED"
            if mode == "fixture"
            else "SIMULATION_DATABASE_MISMATCH"
        )
    if mode == "fixture" and "test" not in configured.lower().split("_"):
        raise SubjectRejected("FIXTURE_TEST_DATABASE_REQUIRED")
    return actual


def require_subject(session, instrument_id, mode, *, lock=False):
    require_mode(instrument_id, mode)
    require_database(session, mode)
    identity = (
        session.scalar(select(Instrument).where(Instrument.id == instrument_id).with_for_update())
        if lock
        else session.get(Instrument, instrument_id)
    )
    expected = "fixture" if mode == "fixture" else "verified"
    if (
        identity is None
        or getattr(identity, "id", None) != instrument_id
        or getattr(identity, "verification_status", None) != expected
        or getattr(identity, "venue", None) != instrument_id.split(":", 1)[0]
        or type(getattr(identity, "currency", None)) is not str
        or not identity.currency
    ):
        raise SubjectRejected(
            "FIXTURE_IDENTITY_REQUIRED"
            if mode == "fixture"
            else "REAL_SIMULATION_IDENTITY_REQUIRED"
        )
    return identity


def require_account_subject(session, row, *, lock=False):
    try:
        require_mode(row.instrument_id, row.data_mode)
        if (
            type(row.binding) is not dict
            or row.binding.get("data_mode") != row.data_mode
            or row.binding.get("instrument_id") != row.instrument_id
            or row.binding.get("currency") != row.currency
        ):
            raise SubjectRejected("SIMULATION_ACCOUNT_MODE_BINDING_MISMATCH")
        identity = require_subject(session, row.instrument_id, row.data_mode, lock=lock)
        if identity.currency != row.currency:
            raise SubjectRejected(
                "FIXTURE_IDENTITY_REQUIRED"
                if row.data_mode == "fixture"
                else "REAL_SIMULATION_IDENTITY_REQUIRED"
            )
        return identity
    except (AttributeError, TypeError):
        raise SubjectRejected("SIMULATION_ACCOUNT_MODE_BINDING_MISMATCH") from None


def ready_report(report, mode):
    """Select readiness semantics without converting fixture proof into real proof."""
    if mode not in {"real", "fixture"}:
        return False
    return (
        report.data_mode == mode
        and report.status == ("fixture_ready" if mode == "fixture" else "data_ready")
        and report.fixture_data_ready is (mode == "fixture")
        and report.formal_data_ready is (mode == "real")
    )


def require_execution(identity, mode):
    """Current opt-in for new real execution, separate from all source approvals."""
    require_mode(getattr(identity, "id", None), mode)
    if mode == "real":
        capabilities = getattr(identity, "capabilities", None)
        capability = capabilities.get("simulation") if type(capabilities) is dict else None
        if type(capability) is not dict or capability.get("status") != "available":
            raise SubjectRejected("REAL_SIMULATION_DISABLED")
    return identity


def frozen_subject(row):
    """Validate the original v8 identity without consulting today's catalog."""
    try:
        require_mode(row.instrument_id, row.data_mode)
        frozen = row.binding["subject"]
        creation = row.binding.get("creation")
        if (
            type(frozen) is not dict
            or set(frozen) != {"id", "venue", "currency", "timezone", "data_mode"}
            or any(type(value) is not str or not value for value in frozen.values())
            or frozen["id"] != row.instrument_id
            or frozen["currency"] != row.currency
            or frozen["data_mode"] != row.data_mode
            or frozen["venue"] != row.instrument_id.split(":", 1)[0]
            or creation is not None
            and (type(creation) is not dict or creation.get("instrument") != frozen)
        ):
            raise SubjectRejected("SIMULATION_SOURCE_SUBJECT_MISMATCH")
        ZoneInfo(frozen["timezone"])
        return dict(frozen)
    except (KeyError, TypeError, AttributeError, ValueError, ZoneInfoNotFoundError):
        raise SubjectRejected("SIMULATION_SOURCE_SUBJECT_MISMATCH") from None


def source_subject(session, row):
    """New source evidence must retain the account's frozen venue and timezone.

    Pausing and historical reconstruction use require_account_subject instead;
    they do not acquire fresh evidence or borrow a changed catalog timezone.
    """
    identity = require_account_subject(session, row)
    expected = {
        "id": row.instrument_id,
        "venue": getattr(identity, "venue", None),
        "currency": row.currency,
        "timezone": getattr(identity, "timezone", None),
        "data_mode": row.data_mode,
    }
    frozen = frozen_subject(row)
    if frozen != expected:
        raise SubjectRejected("SIMULATION_SOURCE_SUBJECT_MISMATCH")
    return identity


def submission_kind(mode, *, registered=True):
    if mode not in {"real", "fixture"}:
        raise SubjectRejected()
    return ("registered_" if registered else "") + "formal_" + mode + "_submission"


def submission_limitations(mode):
    if mode not in {"real", "fixture"}:
        raise SubjectRejected()
    return [
        "TEST_FIXTURE_ONLY_NOT_APPROVED_REAL_SIMULATION"
        if mode == "fixture"
        else "APPROVED_REAL_DATA_SIMULATION_NOT_LIVE_TRADING",
        "LAST_CLOSE_IS_PLANNING_REFERENCE_NOT_EXECUTION_PRICE",
        "ORIGINAL_NEXT_OPEN_CONFIRMATION_REQUIRES_RECEIPT",
    ]
