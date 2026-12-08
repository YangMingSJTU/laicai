"""Read-only catalog identity for stored financial notices, never fresh approval."""

import re

from sqlalchemy import select

from laicai.execution import subjects
from laicai.market.models import Instrument
from laicai.platform import alerts

MAX_SUBJECTS = 10_000


def require_catalog(session, scope, expected):
    """One bounded detached SELECT for all visible candidate identities.

    The caller already owns the database-target check and read-only snapshot.
    Missing new source evidence must not hide an existing stored diagnostic.
    """
    if type(scope) is not str or scope not in {"fixture", "real"}:
        raise alerts.AlertsInvalid()
    wanted = {}
    for identifier, currency in expected:
        try:
            subjects.require_mode(identifier, scope)
        except subjects.SubjectRejected:
            raise alerts.AlertsInvalid() from None
        if (
            type(currency) is not str
            or re.fullmatch(r"[A-Z]{3,8}", currency) is None
            or identifier in wanted
            and wanted[identifier] != currency
        ):
            raise alerts.AlertsInvalid()
        wanted[identifier] = currency
        if len(wanted) > MAX_SUBJECTS:
            raise alerts.AlertsInvalid()
    rows = read_catalog(session, scope, wanted)
    if any(rows[identifier]["currency"] != currency for identifier, currency in wanted.items()):
        raise alerts.AlertsInvalid()


def read_catalog(session, scope, identifiers):
    """Validate exact metadata when an older public notice omitted currency."""
    if type(scope) is not str or scope not in {"fixture", "real"}:
        raise alerts.AlertsInvalid()
    wanted = set()
    for identifier in identifiers:
        try:
            subjects.require_mode(identifier, scope)
        except subjects.SubjectRejected:
            raise alerts.AlertsInvalid() from None
        wanted.add(identifier)
        if len(wanted) > MAX_SUBJECTS:
            raise alerts.AlertsInvalid()
    if not wanted:
        return {}
    rows = list(
        session.execute(
            select(
                Instrument.id,
                Instrument.venue,
                Instrument.currency,
                Instrument.verification_status,
            )
            .where(Instrument.id.in_(sorted(wanted)))
            .limit(MAX_SUBJECTS + 1)
        ).mappings()
    )
    if len(rows) != len(wanted):
        raise alerts.AlertsInvalid()
    seen = set()
    for row in rows:
        if (
            set(row) != {"id", "venue", "currency", "verification_status"}
            or type(row["id"]) is not str
            or row["id"] not in wanted
            or row["id"] in seen
            or row["venue"] != row["id"].split(":", 1)[0]
            or type(row["currency"]) is not str
            or re.fullmatch(r"[A-Z]{3,8}", row["currency"]) is None
            or row["verification_status"] != ("fixture" if scope == "fixture" else "verified")
        ):
            raise alerts.AlertsInvalid()
        seen.add(row["id"])
    return {row["id"]: dict(row) for row in rows}
