"""This receipt module's exact local database identity boundary; no IO on import."""

import os
import re

from sqlalchemy import text
from sqlalchemy.engine import make_url

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}\Z", re.ASCII)
_SYSTEM = re.compile(r"[1-9][0-9]{0,19}\Z", re.ASCII)
_FIELDS = ("database", "oid", "owner", "owner_oid", "marker", "system_identifier")
_IDENTITY = text(
    "SELECT current_database(),d.oid::bigint,pg_get_userbyid(d.datdba),d.datdba::bigint,"
    "shobj_description(d.oid,'pg_database'),(pg_control_system()).system_identifier::text,"
    "current_user,r.oid::bigint FROM pg_database d,pg_roles r "
    "WHERE d.datname=current_database() AND r.rolname=current_user"
)


class TargetRejected(ValueError):
    def __init__(self):
        self.code = "CALENDAR_RECEIPT_TARGET_INVALID"
        super().__init__(self.code)


def _require(value):
    if not value:
        raise TargetRejected()


def admit_identity(value):
    try:
        _require(type(value) is dict and set(value) == set(_FIELDS))
        for name in ("database", "owner"):
            _require(type(value[name]) is str and _NAME.fullmatch(value[name]))
        for name in ("oid", "owner_oid"):
            _require(type(value[name]) is int and 0 < value[name] < 2**32)
        _require(
            value["marker"] is None or type(value["marker"]) is str and len(value["marker"]) <= 4096
        )
        _require(
            type(value["system_identifier"]) is str
            and _SYSTEM.fullmatch(value["system_identifier"])
        )
        _require(int(value["system_identifier"]) <= 2**64 - 1)
        return {name: value[name] for name in _FIELDS}
    except TargetRejected:
        raise
    except Exception:
        raise TargetRejected() from None


def validate_target(settings):
    try:
        url = make_url(settings.require_database_url())
        _require(
            url.drivername == "postgresql+psycopg"
            and url.host == "127.0.0.1"
            and type(url.port) is int
            and 1 <= url.port <= 65535
            and type(url.database) is str
            and _NAME.fullmatch(url.database)
            and type(url.username) is str
            and _NAME.fullmatch(url.username)
            and url.password
            and not url.query
            and type(settings.db_connect_timeout) is int
            and 1 <= settings.db_connect_timeout <= 10
            and not any(name.upper().startswith("PG") for name in os.environ)
        )
        return url.database, url.username
    except (Exception, SystemExit):
        raise TargetRejected() from None


def connection_identity(connection_or_session, target):
    try:
        _require(type(target) is tuple and len(target) == 2)
        _require(all(type(value) is str and _NAME.fullmatch(value) for value in target))
        row = tuple(connection_or_session.execute(_IDENTITY).one())
        _require(len(row) == 8 and row[0] == target[0] and row[2] == row[6] == target[1])
        _require(type(row[7]) is int and row[3] == row[7])
        return admit_identity(dict(zip(_FIELDS, row[:6], strict=True)))
    except TargetRejected:
        raise
    except Exception:
        raise TargetRejected() from None
