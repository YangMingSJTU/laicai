"""Offline catalog doubles; no engine, database, source or Worker is started."""

import hashlib
import json
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace

import current_worker_restore_checks as checks
import pytest


def _logical():
    result = {
        "alembic_version": {"count": 1, "sha256": "a" * 64},
        "schema": {"sha256": "b" * 64, "trigger_count": 2, "components": {}},
    }
    result.update(
        {f"current_table_{number}": {"count": number, "sha256": "c" * 64} for number in range(60)}
    )
    result.update(
        {
            name: {"count": 0, "sha256": hashlib.sha256(b"").hexdigest()}
            for name in (
                "stock_daily_snapshots",
                "stock_daily_receipts",
                "fund_cash_source_snapshots",
                "fund_cash_source_receipts",
                "fund_cash_recovery_events",
                "platform_security_audit_events",
                "stock_cash_evidence_snapshots",
                "stock_cash_evidence_receipts",
                "stock_share_evidence_snapshots",
                "stock_share_evidence_receipts",
                "market_calendar_collection_receipts",
            )
        }
    )
    return result


def _trigger(table="facts", name="immutable_history", enabled="O"):
    return ("public", table, name, enabled, f"CREATE TRIGGER {name} ON public.{table}")


def _sequence(name="facts_sequence_seq"):
    return (
        "public",
        name,
        "bigint",
        1,
        1,
        9223372036854775807,
        1,
        1,
        False,
        "laicai",
        "p",
        None,
        [{"schema": "public", "table": "facts", "column": "sequence", "dependency": "a"}],
    )


class _Rows:
    def __init__(self, values):
        self.values = values

    def fetchall(self):
        return deepcopy(self.values)

    def fetchone(self):
        return deepcopy(self.values[0])


class _Harness:
    def __init__(self, monkeypatch):
        self.events = []
        self.logical = _logical()
        self.transaction = ("on", "repeatable read")
        self.revisions = [(checks.SCHEMA_REVISION,)]
        self.triggers = [_trigger(), _trigger("receipts")]
        self.sequences = [_sequence()]
        self.failure = None
        self.raw = SimpleNamespace(execute=self.execute)
        self.connection = SimpleNamespace(
            connection=SimpleNamespace(driver_connection=self.raw), begin=self.begin
        )
        self.engine = SimpleNamespace(connect=self.connect)
        monkeypatch.setattr(checks, "fingerprint", self.fingerprint)

    @contextmanager
    def connect(self):
        self.events.append("connect")
        try:
            yield self.connection
        finally:
            self.events.append("disconnect")

    @contextmanager
    def begin(self):
        self.events.append("begin")
        try:
            yield
        finally:
            self.events.append("end")

    def fingerprint(self, connection):
        assert connection is self.raw
        self.events.append("fingerprint RR/RO")
        return deepcopy(self.logical)

    def execute(self, query):
        assert self.events[:3] == ["connect", "begin", "fingerprint RR/RO"]
        self.events.append(query)
        if self.failure:
            raise self.failure
        return _Rows(
            {
                checks.TRANSACTION_SQL: [self.transaction],
                checks.REVISION_SQL: self.revisions,
                checks.TRIGGERS_SQL: self.triggers,
                checks.SEQUENCES_SQL: self.sequences,
            }[query]
        )


@pytest.fixture
def harness(monkeypatch):
    return _Harness(monkeypatch)


def test_one_rr_readonly_transaction_first_fingerprint_then_all_catalog(harness):
    result = checks.snapshot(harness.engine)
    assert result["logical"] == harness.logical
    assert harness.events == [
        "connect",
        "begin",
        "fingerprint RR/RO",
        checks.TRANSACTION_SQL,
        checks.REVISION_SQL,
        checks.TRIGGERS_SQL,
        checks.SEQUENCES_SQL,
        "end",
        "disconnect",
    ]
    extra = result["protection_and_sequences"]
    assert extra["schema_revision"] == checks.SCHEMA_REVISION
    assert extra["table_count"] == 72
    assert extra["triggers"]["count"] == 2  # No obsolete 44/67/71 assumption.
    assert extra["sequences"]["count"] == 1
    assert json.loads(json.dumps(result)) == result
    assert "rows" not in result["logical"]


def test_actual_fingerprint_still_dynamically_reads_every_table_and_sequence():
    from restore_test_support import fingerprint

    assert checks.fingerprint is fingerprint
    assert "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY" in (
        fingerprint.__code__.co_consts
    )
    assert "SELECT last_value,is_called FROM public.{}" in fingerprint.__code__.co_consts


@pytest.mark.parametrize("transaction", [("off", "repeatable read"), ("on", "read committed")])
def test_wrong_transaction_rejected_without_more_reads(harness, transaction):
    harness.transaction = transaction
    with pytest.raises(checks.RestoreChecksRejected, match="READ_ONLY_SNAPSHOT_REQUIRED"):
        checks.snapshot(harness.engine)
    assert checks.REVISION_SQL not in harness.events
    assert harness.events[-2:] == ["end", "disconnect"]


@pytest.mark.parametrize(
    "revisions",
    [[], [("0033_stock_profiles",)], [(checks.SCHEMA_REVISION,), ("other",)]],
)
def test_current_head_only(harness, revisions):
    harness.revisions = revisions
    with pytest.raises(checks.RestoreChecksRejected, match="SCHEMA_REVISION_MISMATCH"):
        checks.snapshot(harness.engine)


@pytest.mark.parametrize("delta", [-1, 1])
def test_exact_current_table_count_not_legacy_fixed_subset(harness, delta):
    if delta == -1:
        harness.logical.pop("current_table_0")
    else:
        harness.logical["unexpected"] = {"count": 0, "sha256": "d" * 64}
    with pytest.raises(checks.RestoreChecksRejected, match="TABLE_COUNT_MISMATCH"):
        checks.snapshot(harness.engine)


@pytest.mark.parametrize("missing", ["schema", "alembic_version"])
def test_missing_required_fingerprint_components_rejected(harness, missing):
    harness.logical.pop(missing)
    with pytest.raises(checks.RestoreChecksRejected, match="LOGICAL_FINGERPRINT_INVALID"):
        checks.snapshot(harness.engine)


@pytest.mark.parametrize("enabled", ["D", "R", "A", "", True, None])
def test_every_public_noninternal_trigger_must_be_normally_enabled(harness, enabled):
    harness.triggers[1] = _trigger("receipts", enabled=enabled)
    with pytest.raises(checks.RestoreChecksRejected, match="TRIGGER_"):
        checks.snapshot(harness.engine)


@pytest.mark.parametrize(
    "triggers",
    [[], [_trigger(), _trigger()], [("private",) + _trigger()[1:]], [("too-short",)]],
)
def test_empty_duplicate_foreign_or_malformed_triggers_rejected(harness, triggers):
    harness.triggers = triggers
    with pytest.raises(checks.RestoreChecksRejected, match="TRIGGER_CATALOG_INVALID"):
        checks.snapshot(harness.engine)


def test_trigger_definition_and_enabled_state_are_fingerprinted(harness):
    before = checks.snapshot(harness.engine)["protection_and_sequences"]["triggers"]
    row = list(harness.triggers[0])
    row[-1] += " FOR EACH ROW"
    harness.triggers[0] = tuple(row)
    assert checks.snapshot(harness.engine)["protection_and_sequences"]["triggers"] != before


@pytest.mark.parametrize(
    "index,value",
    [
        (2, "integer"),
        (3, 2),
        (4, 0),
        (5, 2147483647),
        (6, 2),
        (7, 32),
        (8, True),
        (9, "different_owner"),
        (10, "u"),
        (11, "{laicai=rwU/laicai}"),
        (12, []),
        (12, [{"schema": "public", "table": "facts", "column": "id", "dependency": "i"}]),
    ],
)
def test_all_sequence_definition_and_ownership_fields_change_hash(harness, index, value):
    before = checks.snapshot(harness.engine)["protection_and_sequences"]["sequences"]
    row = list(harness.sequences[0])
    row[index] = value
    harness.sequences[0] = tuple(row)
    after = checks.snapshot(harness.engine)["protection_and_sequences"]["sequences"]
    assert before["sha256"] != after["sha256"]
    assert before["items"] != after["items"]


@pytest.mark.parametrize(
    "index,value",
    [
        (0, "private"),
        (1, ""),
        (2, "text"),
        (3, True),
        (3, 0),
        (4, "1"),
        (5, 0),
        (6, 0),
        (7, 0),
        (8, 1),
        (9, None),
        (10, "t"),
        (11, []),
        (12, None),
        (12, [{"schema": "public", "table": "facts", "column": "id", "dependency": "n"}]),
        (12, [{"schema": "public", "table": "facts", "column": "id"}]),
    ],
)
def test_malformed_sequence_catalog_rejected(harness, index, value):
    row = list(harness.sequences[0])
    row[index] = value
    harness.sequences[0] = tuple(row)
    with pytest.raises(checks.RestoreChecksRejected, match="SEQUENCE_CATALOG_INVALID"):
        checks.snapshot(harness.engine)


def test_duplicate_sequence_and_duplicate_owned_by_are_rejected(harness):
    harness.sequences.append(_sequence())
    with pytest.raises(checks.RestoreChecksRejected, match="SEQUENCE_CATALOG_INVALID"):
        checks.snapshot(harness.engine)
    row = list(_sequence())
    row[-1] *= 2
    harness.sequences = [tuple(row)]
    with pytest.raises(checks.RestoreChecksRejected, match="SEQUENCE_CATALOG_INVALID"):
        checks.snapshot(harness.engine)


def test_empty_sequence_set_is_explicit_not_a_hardcoded_count(harness):
    harness.sequences = []
    sequence = checks.snapshot(harness.engine)["protection_and_sequences"]["sequences"]
    assert sequence["count"] == 0 and sequence["items"] == []
    assert len(sequence["sha256"]) == 64


def test_catalog_order_is_canonical_and_input_not_mutated(harness):
    harness.sequences.append(_sequence("another_seq"))
    expected = deepcopy(harness.sequences)
    first = checks.snapshot(harness.engine)
    harness.sequences.reverse()
    harness.triggers.reverse()
    assert checks.snapshot(harness.engine) == first
    assert harness.sequences == expected[::-1]
    for section in ("triggers", "sequences"):
        value = first["protection_and_sequences"][section]
        expected_hash = hashlib.sha256(
            json.dumps(value["items"], sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        assert value["sha256"] == expected_hash


def test_sql_scope_includes_all_public_triggers_and_full_sequence_metadata():
    triggers = " ".join(checks.TRIGGERS_SQL.split())
    assert "n.nspname='public' AND NOT t.tgisinternal" in triggers
    assert "t.tgenabled::text" in triggers
    sequence = " ".join(checks.SEQUENCES_SQL.split())
    for field in (
        "seqtypid",
        "seqstart",
        "seqmin",
        "seqmax",
        "seqincrement",
        "seqcache",
        "seqcycle",
        "relowner",
        "relpersistence",
        "relacl",
        "pg_depend",
        "d.refobjsubid",
        "d.deptype IN ('a','i')",
    ):
        assert field in sequence
    assert "n.nspname='public' AND c.relkind='S'" in sequence
    assert "oid" not in checks._sequences([_sequence()])[0]


def test_raw_database_failure_is_static_and_closes_transaction(harness, capsys):
    harness.failure = RuntimeError(
        "postgresql://private-password@secret-host/db SELECT private_row"
    )
    with pytest.raises(checks.RestoreChecksRejected) as caught:
        checks.snapshot(harness.engine)
    assert str(caught.value) == "CURRENT_RESTORE_READ_FAILED"
    assert caught.value.code == "CURRENT_RESTORE_READ_FAILED"
    assert caught.value.__cause__ is None
    assert harness.events[-2:] == ["end", "disconnect"]
    assert capsys.readouterr() == ("", "")


def test_fingerprint_failure_cannot_print_rows_or_fall_back(monkeypatch, harness, capsys):
    def fail(_connection):
        raise RuntimeError("private-row-value")

    monkeypatch.setattr(checks, "fingerprint", fail)
    with pytest.raises(checks.RestoreChecksRejected, match="^CURRENT_RESTORE_READ_FAILED$"):
        checks.snapshot(harness.engine)
    assert harness.events == ["connect", "begin", "end", "disconnect"]
    assert capsys.readouterr() == ("", "")


def test_cancellation_preserved_and_connection_closed(harness):
    harness.failure = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        checks.snapshot(harness.engine)
    assert harness.events[-2:] == ["end", "disconnect"]


def test_reused_generic_fingerprint_reads_all_72_tables_and_sequence_state(monkeypatch, harness):
    from restore_test_support import fingerprint

    monkeypatch.setattr(checks, "fingerprint", fingerprint)
    tables = sorted(set(_logical()) - {"schema"})
    rows = {name: [json.dumps({"name": name})] for name in tables}
    sequence_state = [7, True]
    events, queries = [], []

    class Cursor:
        @contextmanager
        def opened(self):
            yield self

        def execute(self, query):
            rendered = query.as_string()
            assert rendered.startswith("SELECT to_jsonb(t)::text FROM public.")
            name = rendered.split('"')[1]
            events.append(("table", name))
            self.values = rows[name]

        def __iter__(self):
            return iter((value,) for value in self.values)

    def execute(query):
        rendered = query if isinstance(query, str) else query.as_string()
        queries.append(rendered)
        if rendered == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY":
            events.append("RR/RO")
            return _Rows([])
        if rendered == "SET LOCAL TIME ZONE 'UTC'":
            return _Rows([])
        if "SELECT tablename FROM pg_tables" in rendered:
            return _Rows([(name,) for name in tables])
        if rendered.startswith("SELECT pg_get_triggerdef(oid)"):
            return _Rows([(row[-1],) for row in harness.triggers])
        if rendered.startswith("SELECT table_name,column_name,data_type"):
            return _Rows([("facts", "sequence", "bigint")])
        if rendered.startswith("SELECT sequencename FROM pg_sequences"):
            return _Rows([("facts_sequence_seq",)])
        if rendered.startswith("SELECT last_value,is_called FROM public."):
            return _Rows([tuple(sequence_state)])
        if rendered.startswith(
            ("SELECT conrelid::regclass::text", "SELECT tablename,indexname", "SELECT p.proname")
        ):
            return _Rows([])
        return _Rows(
            {
                checks.TRANSACTION_SQL: [harness.transaction],
                checks.REVISION_SQL: harness.revisions,
                checks.TRIGGERS_SQL: harness.triggers,
                checks.SEQUENCES_SQL: harness.sequences,
            }[rendered]
        )

    harness.raw.execute = execute
    harness.raw.cursor = lambda *, name: Cursor().opened()
    before = checks.snapshot(harness.engine)
    assert events[0] == "RR/RO"
    assert [name for kind, name in events[1:]] == tables
    assert before["logical"]["current_table_53"]["count"] == 1
    rows["current_table_53"].append('{"new":"finite-private-row"}')
    changed = checks.snapshot(harness.engine)
    assert (
        changed["logical"]["current_table_53"]["sha256"]
        != (before["logical"]["current_table_53"]["sha256"])
    )
    sequence_state[0] += 1
    later = checks.snapshot(harness.engine)
    assert (
        later["logical"]["schema"]["components"]["sequences"]
        != (changed["logical"]["schema"]["components"]["sequences"])
    )
    assert later["protection_and_sequences"] == before["protection_and_sequences"]
    assert "finite-private-row" not in json.dumps(later)
    assert queries.count("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY") == 3
