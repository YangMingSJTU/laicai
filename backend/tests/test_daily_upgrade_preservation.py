"""Pure simulated catalog/row checks; no PostgreSQL, migration or process."""

import json
import re
from copy import deepcopy

import daily_upgrade_preservation as audit
import pytest
from sqlalchemy.engine import make_url

DATABASE = "laicai_test_daily_upgrade_preflight20261011"


def column(name, kind="text"):
    return [name, kind, False, "", "", None, "pg_catalog.default"]


def foreign_key_triggers(table, name="original_fk"):
    return [
        [
            name,
            "f",
            "public.bar_revisions",
            "public." + attached,
            event,
            "pg_catalog.RI_FKey_" + function + "()",
            False,
            False,
            "",
            None,
            0,
            "",
            "O",
        ]
        for attached, event, function in [
            ("bar_revisions", 9, "noaction_del"),
            ("bar_revisions", 17, "noaction_upd"),
            (table, 5, "check_ins"),
            (table, 17, "check_upd"),
        ]
    ]


def schemas():
    before = {
        "columns": {
            "alembic_version": [column("version_num")],
            "decision_windows": [column("id"), column("status")],
            "watchlist_items": [column("instrument_id"), column("created_at")],
            "bar_revisions": [column("id"), column("close")],
        },
        "constraints": {
            "decision_windows": {"original": ["c", "CHECK (original)", True]},
            "watchlist_items": {"original_fk": ["f", "FOREIGN KEY (reviewed)", True]},
        },
        "indexes": {"watchlist_items": {"original": ["CREATE INDEX original", True, True, True]}},
        "triggers": {"bar_revisions": {"immutable_history": ["original trigger", "O"]}},
        "constraint_triggers": {"watchlist_items": foreign_key_triggers("watchlist_items")},
        "enums": {"procrastinate_job_status": [["todo"], ["doing"], ["succeeded"]]},
        "composites": {
            "procrastinate_job_to_defer_v1": [
                [1, "queue_name", "character varying(128)", 0, False, "pg_catalog.default"]
            ]
        },
        "functions": {audit.CHANGED_FUNCTION: ["original binding"], "unchanged()": ["original"]},
        "sequences": {"original_seq": ["bigint", 1, 1, 9223372036854775807, 1, False, 1, 7, True]},
    }
    after = deepcopy(before)
    for table in audit.NEW_TABLES:
        after["columns"][table] = [column("id")]
        after["constraints"][table] = {
            "new": ["c", "CHECK (reviewed)", True],
            "new_fk": ["f", "FOREIGN KEY (reviewed)", True],
        }
        after["indexes"][table] = {"new": ["CREATE INDEX reviewed", True, True, True]}
        after["triggers"][table] = {"immutable_history": ["reviewed trigger", "O"]}
        after["constraint_triggers"][table] = foreign_key_triggers(table, "new_fk")
    after["columns"]["decision_windows"].append(column(audit.DIAGNOSTIC, "character varying(64)"))
    after["constraints"]["decision_windows"][audit.DIAGNOSTIC_CHECK] = [
        "c",
        "CHECK (reviewed)",
        True,
    ]
    after["functions"][audit.CHANGED_FUNCTION] = ["reviewed binding with diagnostic"]
    after["functions"][audit.NEW_FUNCTION] = ["reviewed registered binding"]
    for name in audit.NEW_SEQUENCES:
        after["sequences"][name] = ["bigint", 1, 1, 9223372036854775807, 1, False, 1, 1, False]
    return before, after


class Result(list):
    def all(self):
        return list(self)

    def one(self):
        assert len(self) == 1
        return self[0]

    def close(self):
        pass


class Engine:
    def __init__(self, catalog, revision=audit.FROM_REVISION, database=DATABASE):
        self.url = make_url(f"postgresql+psycopg://laicai@127.0.0.1:15432/{database}")
        self.catalog, self.revision, self.calls, self.opens = catalog, revision, [], 0
        self.identity = (database, "laicai", "127.0.0.1", 15432)
        self.queue = audit.version("procrastinate")
        self.queue_exists = True
        self.rows = {
            "bar_revisions": [{"id": "bar", "close": "3.141592653589793238462643383279"}],
            "watchlist_items": [{"instrument_id": "XSHG:510300", "created_at": "original"}],
            "decision_windows": [{"id": "window", "status": "waiting", audit.DIAGNOSTIC: None}],
            **{table: [] for table in audit.NEW_TABLES},
        }

    def connect(self):
        self.opens += 1
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def execute(self, statement, **_kwargs):
        query = " ".join(str(statement).split())
        self.calls.append(query)
        if query.startswith("SET "):
            return Result()
        if "current_database()" in query:
            # A CIDR-rendering SQL regression must fail the canonical host gate.
            identity = self.identity
            if "host(inet_server_addr())" not in query:
                identity = (*identity[:2], "127.0.0.1/32", identity[3])
            return Result([identity])
        if "SELECT version_num" in query:
            return Result([(self.revision,)])
        if "queue_schema_version" in query:
            return Result([(self.queue,)])
        if "to_jsonb(old_row)" in query:
            fields, table = re.search(
                r"FROM \(SELECT (.+) FROM public\.\"([^\"]+)\"\)", query
            ).groups()
            names = re.findall(r'"([^\"]+)"', fields)
            return Result(
                [
                    (value,)
                    for value in sorted(
                        json.dumps({name: row[name] for name in names}, sort_keys=True)
                        for row in self.rows[table]
                    )
                ]
            )
        pytest.fail("unexpected query")

    def scalar(self, statement):
        query = str(statement)
        self.calls.append(query)
        if "to_regclass" in query:
            return "procrastinate_jobs" if self.queue_exists else None
        if "successor_reason_code IS NOT NULL" in query:
            return sum(row[audit.DIAGNOSTIC] is not None for row in self.rows["decision_windows"])
        table = re.search(r'public\."([^\"]+)"', query).group(1)
        return len(self.rows[table])


@pytest.fixture
def pair(monkeypatch):
    monkeypatch.setenv("LAICAI_DAILY_UPGRADE_AUDIT", "1")
    before, after = schemas()
    # The simulated catalog has its own explicit test golden, not production DDL.
    monkeypatch.setattr(audit, "APPROVED_DELTA_SHA256", audit._digest(audit._delta(after)))
    monkeypatch.setattr(audit, "_catalog", lambda connection: deepcopy(connection.catalog))
    old, new = Engine(before), Engine(after, audit.TO_REVISION)
    return old, new


def test_same_old_column_projection_passes_without_mutation_and_read_only_transactions(pair):
    old, new = pair
    baseline = audit.capture(old)
    saved = deepcopy(baseline)
    result = audit.verify(new, baseline)
    assert result["verified"] is True and result["preserved_tables"] == 3
    assert baseline == saved
    assert json.loads(json.dumps(baseline)) == baseline
    assert all(
        engine.calls[:3]
        == [
            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
            "SET LOCAL TIME ZONE 'UTC'",
            "SET LOCAL search_path TO pg_catalog,public",
        ]
        for engine in pair
    )
    assert all(query.startswith(("SELECT", "SET")) for engine in pair for query in engine.calls)
    projected = next(
        query for query in new.calls if 'public."decision_windows"' in query and "old_row" in query
    )
    assert '"successor_reason_code"' not in projected
    assert "host(inet_server_addr())" in old.calls[3]


@pytest.mark.parametrize(
    "table,field,value",
    [
        ("bar_revisions", "close", "3.141592653589793238462643383280"),
        ("watchlist_items", "created_at", "rewritten"),
        ("decision_windows", "status", "submitted"),
    ],
)
def test_any_old_data_change_refused_including_high_precision_values(pair, table, field, value):
    old, new = pair
    baseline = audit.capture(old)
    new.rows[table][0][field] = value
    with pytest.raises(audit.PreservationRejected, match="ORIGINAL_ROWS_CHANGED"):
        audit.verify(new, baseline)


@pytest.mark.parametrize(
    "change,code",
    [
        (lambda c: c["columns"]["watchlist_items"].pop(), "ORIGINAL_COLUMNS_CHANGED"),
        (
            lambda c: c["columns"]["watchlist_items"].append(column("extra")),
            "ORIGINAL_COLUMNS_CHANGED",
        ),
        (
            lambda c: c["columns"]["decision_windows"].append(column("extra")),
            "ORIGINAL_COLUMNS_CHANGED",
        ),
        (
            lambda c: c["columns"]["decision_receipts"].append(column("extra")),
            "DDL_DELTA_NOT_APPROVED",
        ),
        (
            lambda c: c["constraints"]["decision_windows"].update(extra=["c", "true", True]),
            "ORIGINAL_SCHEMA_CHANGED",
        ),
        (
            lambda c: c["indexes"]["watchlist_items"]["original"].__setitem__(1, False),
            "ORIGINAL_SCHEMA_CHANGED",
        ),
        (
            lambda c: c["functions"].update({"unchanged()": ["rewritten"]}),
            "ORIGINAL_FUNCTION_CHANGED",
        ),
        (
            lambda c: c["functions"].update({audit.CHANGED_FUNCTION: ["unapproved"]}),
            "DDL_DELTA_NOT_APPROVED",
        ),
        (lambda c: c["sequences"]["original_seq"].__setitem__(-2, 8), "ORIGINAL_SEQUENCE_CHANGED"),
        (
            lambda c: c["sequences"]["decision_receipts_sequence_seq"].__setitem__(-1, True),
            "NEW_SEQUENCE_ALREADY_USED",
        ),
        (
            lambda c: c["triggers"]["bar_revisions"]["immutable_history"].__setitem__(1, "D"),
            "TRIGGER_NOT_ENABLED",
        ),
        (
            lambda c: c["constraint_triggers"]["watchlist_items"][0].__setitem__(-1, "D"),
            "CONSTRAINT_TRIGGER_NOT_ENABLED",
        ),
        (
            lambda c: c["constraint_triggers"]["watchlist_items"].pop(),
            "FOREIGN_KEY_TRIGGER_SET_INCOMPLETE",
        ),
        (
            lambda c: c["constraint_triggers"].pop("watchlist_items"),
            "FOREIGN_KEY_TRIGGER_SET_INCOMPLETE",
        ),
        (
            lambda c: c["constraint_triggers"]["decision_receipts"].pop(),
            "FOREIGN_KEY_TRIGGER_SET_INCOMPLETE",
        ),
        (
            lambda c: c["constraint_triggers"]["watchlist_items"][0].__setitem__(4, 17),
            "FOREIGN_KEY_TRIGGER_SET_INCOMPLETE",
        ),
        (
            lambda c: c["constraint_triggers"]["watchlist_items"][0].__setitem__(6, True),
            "ORIGINAL_CONSTRAINT_TRIGGER_CHANGED",
        ),
        (
            lambda c: c["constraint_triggers"]["decision_receipts"][0].__setitem__(6, True),
            "DDL_DELTA_NOT_APPROVED",
        ),
        (
            lambda c: c["enums"]["procrastinate_job_status"].append(["unreviewed"]),
            "QUEUE_TYPE_CHANGED",
        ),
        (
            lambda c: c["enums"]["procrastinate_job_status"].reverse(),
            "QUEUE_TYPE_CHANGED",
        ),
        (
            lambda c: c["composites"]["procrastinate_job_to_defer_v1"][0].__setitem__(2, "text"),
            "QUEUE_TYPE_CHANGED",
        ),
        (
            lambda c: c["composites"]["procrastinate_job_to_defer_v1"].append(
                [2, "extra", "text", 0, False, "pg_catalog.default"]
            ),
            "QUEUE_TYPE_CHANGED",
        ),
        (lambda c: c["columns"].update(unexpected=[column("id")]), "TABLE_SET_CHANGED"),
    ],
)
def test_schema_changes_outside_exact_reviewed_delta_refused(pair, change, code):
    old, new = pair
    baseline = audit.capture(old)
    change(new.catalog)
    with pytest.raises(audit.PreservationRejected, match=code):
        audit.verify(new, baseline)


@pytest.mark.parametrize("table", sorted(audit.NEW_TABLES))
def test_new_tables_must_still_be_empty_before_workers(pair, table):
    old, new = pair
    baseline = audit.capture(old)
    new.rows[table].append({"id": "new"})
    with pytest.raises(audit.PreservationRejected, match="NEW_TABLE_NOT_EMPTY"):
        audit.verify(new, baseline)


def test_new_diagnostic_must_be_null_on_every_original_row(pair):
    old, new = pair
    baseline = audit.capture(old)
    new.rows["decision_windows"][0][audit.DIAGNOSTIC] = "NEXT_COVERAGE_MISSING"
    with pytest.raises(audit.PreservationRejected, match="DIAGNOSTIC_NOT_NULL"):
        audit.verify(new, baseline)


@pytest.mark.parametrize("change", ["disabled", "one_missing", "all_missing"])
def test_capture_also_requires_original_complete_enabled_foreign_key_protection(pair, change):
    old, _ = pair
    triggers = old.catalog["constraint_triggers"]["watchlist_items"]
    if change == "disabled":
        triggers[0][-1] = "D"
    elif change == "one_missing":
        triggers.pop()
    else:
        triggers.clear()
    with pytest.raises(
        audit.PreservationRejected,
        match="CONSTRAINT_TRIGGER_NOT_ENABLED|FOREIGN_KEY_TRIGGER_SET_INCOMPLETE",
    ):
        audit.capture(old)


def test_catalog_uses_stable_constraint_identity_and_ordered_public_queue_type_definitions():
    query = audit.CATALOG_SQL["constraint_triggers"]
    assert "t.tgname" not in query  # RI_ConstraintTrigger_* names contain database-local OIDs.
    assert all(
        required in query
        for required in (
            "owner.relname,c.conname,c.contype",
            "t.tgtype",
            "pg_get_function_identity_arguments",
            "t.tgdeferrable,t.tginitdeferred",
            "t.tgenabled",
        )
    )
    assert "ORDER BY t.typname,e.enumsortorder" in audit.CATALOG_SQL["enums"]
    assert "ORDER BY t.typname,a.attnum" in audit.CATALOG_SQL["composites"]
    assert "format_type(a.atttypid,a.atttypmod)" in audit.CATALOG_SQL["composites"]


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://laicai@localhost:15432/" + DATABASE,
        "postgresql+psycopg://postgres@127.0.0.1:15432/" + DATABASE,
        "postgresql+psycopg://laicai@127.0.0.1:5432/" + DATABASE,
        "postgresql+psycopg://laicai@127.0.0.1:15432/laicai_test_current_chain_accepted20261011",
        "postgresql+psycopg://laicai@127.0.0.1:15432/" + DATABASE + "?hostaddr=other",
        "postgresql://laicai@127.0.0.1:15432/" + DATABASE,
    ],
)
def test_target_guard_rejects_before_connection(pair, url):
    old, _ = pair
    old.url = make_url(url)
    with pytest.raises(audit.PreservationRejected, match="EXACT_TARGET_REQUIRED"):
        audit.capture(old)
    assert old.opens == 0


def test_opt_in_required_before_engine_access(monkeypatch):
    monkeypatch.delenv("LAICAI_DAILY_UPGRADE_AUDIT", raising=False)
    with pytest.raises(audit.PreservationRejected, match="EXPLICIT_AUDIT_REQUIRED"):
        audit.capture(object())


@pytest.mark.parametrize(
    "identity",
    [
        ("other", "laicai", "127.0.0.1", 15432),
        (DATABASE, "postgres", "127.0.0.1", 15432),
        (DATABASE, "laicai", "127.0.0.2", 15432),
        (DATABASE, "laicai", "127.0.0.1", 5432),
    ],
)
def test_server_database_role_canonical_host_and_port_are_all_required(pair, identity):
    old, _ = pair
    old.identity = identity
    with pytest.raises(audit.PreservationRejected, match="CONNECTED_IDENTITY_MISMATCH"):
        audit.capture(old)


@pytest.mark.parametrize(
    "change,code",
    [
        (lambda e: setattr(e, "revision", audit.TO_REVISION), "SCHEMA_REVISION_MISMATCH"),
        (lambda e: setattr(e, "queue", "old-version"), "QUEUE_SCHEMA_NOT_READY"),
        (lambda e: setattr(e, "queue_exists", False), "QUEUE_SCHEMA_NOT_READY"),
        (
            lambda e: e.catalog["columns"].update(runtime_database_identity=[column("id")]),
            "RETIRED_DATABASE_REFUSED",
        ),
    ],
)
def test_capture_rejects_wrong_head_queue_and_retired_experiment(pair, change, code):
    old, _ = pair
    change(old)
    with pytest.raises(audit.PreservationRejected, match=code):
        audit.capture(old)


def test_baseline_cannot_be_reused_for_a_different_allowed_database(pair):
    old, new = pair
    baseline = audit.capture(old)
    new.url = new.url.set(database="laicai_preview")
    with pytest.raises(audit.PreservationRejected, match="BASELINE_INVALID"):
        audit.verify(new, baseline)
    assert new.opens == 0


def test_raw_connection_exception_never_escapes(pair, monkeypatch):
    old, _ = pair
    monkeypatch.setattr(
        old, "connect", lambda: (_ for _ in ()).throw(RuntimeError("private conninfo"))
    )
    with pytest.raises(audit.PreservationRejected, match="DAILY_UPGRADE_READ_UNAVAILABLE") as error:
        audit.capture(old)
    assert "private" not in str(error.value) and error.value.__suppress_context__
