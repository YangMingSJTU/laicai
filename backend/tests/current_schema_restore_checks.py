"""Strict current-head restore catalog using the common Worker catalog readers.

The caller owns and quiesces its isolated target. Sequence values are not MVCC
snapshots. No ownership, service control, mutation or cleanup authority follows.
"""

from current_worker_restore_checks import (
    CONTRACT,
    REVISION_SQL,
    SEQUENCES_SQL,
    TRANSACTION_SQL,
    TRIGGERS_SQL,
    RestoreChecksRejected,
    _digest,
    _reject,
    _sequences,
    _triggers,
)
from restore_test_support import fingerprint

from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.local_backup_database import PROTECTION_COUNT, SEQUENCE_COUNT, TABLE_COUNT


def _snapshot(connection):
    # The complete logical/sequence-state recipe establishes RR/read-only first.
    logical = fingerprint(connection)
    if tuple(connection.execute(TRANSACTION_SQL).fetchone()) != ("on", "repeatable read"):
        _reject("READ_ONLY_SNAPSHOT_REQUIRED")
    if connection.execute(REVISION_SQL).fetchall() != [(SCHEMA_REVISION,)]:
        _reject("SCHEMA_REVISION_MISMATCH")
    if type(logical) is not dict or "schema" not in logical or "alembic_version" not in logical:
        _reject("LOGICAL_FINGERPRINT_INVALID")
    tables = set(logical) - {"schema"}
    if len(tables) != TABLE_COUNT:
        _reject("TABLE_COUNT_MISMATCH")
    triggers = _triggers(connection.execute(TRIGGERS_SQL).fetchall())
    sequences = _sequences(connection.execute(SEQUENCES_SQL).fetchall())
    if len(triggers) != PROTECTION_COUNT:
        _reject("TRIGGER_COUNT_MISMATCH")
    if len(sequences) != SEQUENCE_COUNT:
        _reject("SEQUENCE_COUNT_MISMATCH")
    return {
        "logical": logical,
        "protection_and_sequences": {
            "contract": CONTRACT,
            "schema_revision": SCHEMA_REVISION,
            "table_count": len(tables),
            "triggers": {"count": len(triggers), "sha256": _digest(triggers), "items": triggers},
            "sequences": {
                "count": len(sequences),
                "sha256": _digest(sequences),
                "items": sequences,
            },
        },
    }


def snapshot(engine):
    """Borrow one read-only transaction for complete current-schema fingerprints."""
    try:
        with engine.connect() as connection, connection.begin():
            return _snapshot(connection.connection.driver_connection)
    except RestoreChecksRejected:
        raise
    except Exception:
        raise RestoreChecksRejected("CURRENT_RESTORE_READ_FAILED") from None
