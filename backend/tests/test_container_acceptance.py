"""Pure guard tests; no Docker or database process is launched."""

from copy import deepcopy
from types import SimpleNamespace

import accept_container
import pytest
from accept_container import (
    CHECK_ID,
    DATABASE,
    FLAGS,
    REQUIRED_TABLES,
    AcceptanceError,
    require_context,
    validate_owned_snapshot,
    verify_progress,
)
from pydantic import SecretStr

from laicai.platform.config import Settings
from laicai.platform.health import SCHEMA_REVISION


def context(url=None, **kwargs):
    return require_context(
        Settings(
            database_url=SecretStr(url or f"postgresql+psycopg://laicai:secret@db:5432/{DATABASE}")
        ),
        kwargs.pop("environ", dict.fromkeys(FLAGS, "1")),
        platform=kwargs.pop("platform", "linux"),
        container_marker=kwargs.pop("container_marker", True),
    )


def snapshot(job_count=0):
    counts = dict.fromkeys(REQUIRED_TABLES, 0)
    counts.update(alembic_version=1, platform_metadata=1, instruments=1)
    if job_count:
        counts["worker_checks"] = 1
    return {
        "database": DATABASE,
        "server_port": 5432,
        "schema_revision": SCHEMA_REVISION,
        "metadata": [["queue_schema_version", "3.example"]],
        "queue_package_version": "3.example",
        "application_counts": counts,
        "candidates": [["XSHG:510300", "unverified"]],
        "checks": [{"id": CHECK_ID, "completed_at": "2026-10-02T00:00:00+00:00"}]
        if job_count
        else [],
        "jobs": [
            {
                "id": n + 1,
                "queue": "platform",
                "task": "platform.health_check",
                "status": "succeeded",
                "args": {"check_id": CHECK_ID},
            }
            for n in range(job_count)
        ],
    }


def test_exact_isolated_container_context():
    context()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"platform": "win32"},
        {"container_marker": False},
        {"environ": {}},
        *({"environ": {flag: "1"}} for flag in FLAGS),
    ],
)
def test_context_rejects_missing_guards(kwargs):
    with pytest.raises(AcceptanceError):
        context(**kwargs)


@pytest.mark.parametrize(
    "url",
    [
        f"postgresql+psycopg://laicai:secret@127.0.0.1:15432/{DATABASE}",
        f"postgresql+psycopg://laicai:secret@127.0.0.1:15434/{DATABASE}",
        "postgresql+psycopg://laicai:secret@db:5432/laicai_preview",
        "postgresql+psycopg://laicai:secret@db:5432/laicai_test_comparison_ui20260922",
        f"postgresql+psycopg://laicai:secret@db/{DATABASE}",
        f"postgresql+psycopg://other:secret@db:5432/{DATABASE}",
        f"postgresql+psycopg://laicai@db:5432/{DATABASE}",
        f"postgresql+psycopg://laicai:secret@db:5432/{DATABASE}?host=127.0.0.1",
    ],
)
def test_rejects_nonexact_or_overridden_database(url):
    with pytest.raises(AcceptanceError, match="ISOLATED_CONTAINER_DATABASE_REQUIRED"):
        context(url)


@pytest.mark.parametrize("count", [0, 2, 4, 6, 8])
def test_owned_successful_health_jobs_have_one_receipt(count):
    verify_progress(snapshot(count), count, require_succeeded=True)


@pytest.mark.parametrize(
    "field,value",
    [
        ("database", "laicai_preview"),
        ("server_port", 15434),
        ("schema_revision", "old"),
        ("metadata", []),
        ("candidates", [["XSHG:510300", "verified"]]),
        ("checks", [{"id": "other"}]),
    ],
)
def test_rejects_wrong_identity_schema_or_foreign_receipt(field, value):
    record = snapshot(2)
    record[field] = value
    with pytest.raises(AcceptanceError):
        validate_owned_snapshot(record)


@pytest.mark.parametrize(
    "field,value",
    [
        ("queue", "simulation"),
        ("task", "simulation.confirm"),
        ("args", {"check_id": "other"}),
        ("status", "failed"),
        ("status", "aborted"),
    ],
)
def test_rejects_unowned_or_failed_queue_jobs(field, value):
    record = snapshot(2)
    record["jobs"][0][field] = value
    with pytest.raises(AcceptanceError, match="UNEXPECTED_QUEUE_JOB"):
        validate_owned_snapshot(record)


@pytest.mark.parametrize(
    "table", ["simulation_accounts", "watchlist_items", "unknown_business_table"]
)
def test_nonempty_business_data_blocks_probe(table):
    record = snapshot()
    record["application_counts"][table] = 1
    with pytest.raises(AcceptanceError, match="UNEXPECTED_BUSINESS_DATA"):
        validate_owned_snapshot(record)


def test_missing_table_blocks_probe():
    record = snapshot()
    del record["application_counts"]["simulation_accounts"]
    with pytest.raises(AcceptanceError, match="BUSINESS_SCHEMA_MISSING"):
        validate_owned_snapshot(record)


def test_probe_rejects_receipt_without_enqueued_job_and_wrong_count():
    record = snapshot(2)
    with pytest.raises(AcceptanceError, match="JOB_COUNT_MISMATCH"):
        verify_progress(record, 4, require_succeeded=True)
    record["jobs"] = []
    with pytest.raises(AcceptanceError, match="FRESH_DATABASE_REQUIRED"):
        verify_progress(record, 0, require_succeeded=True)


def test_pending_job_is_observable_but_not_accepted_as_complete():
    record = snapshot(2)
    record["jobs"][0]["status"] = "doing"
    verify_progress(record, 2, require_succeeded=False)
    with pytest.raises(AcceptanceError, match="JOBS_NOT_FINISHED"):
        verify_progress(record, 2, require_succeeded=True)


def test_missing_receipt_cannot_be_hidden_by_completed_jobs():
    record = snapshot(2)
    record["checks"] = []
    record["application_counts"]["worker_checks"] = 0
    with pytest.raises(AcceptanceError, match="IDEMPOTENT_RECEIPT_MISSING"):
        verify_progress(record, 2, require_succeeded=True)


def test_duplicate_receipts_are_rejected():
    record = snapshot(2)
    record["checks"] *= 2
    record["application_counts"]["worker_checks"] = 2
    with pytest.raises(AcceptanceError, match="UNOWNED_WORKER_RECEIPT"):
        validate_owned_snapshot(record)


def test_validation_is_readonly():
    record = snapshot(4)
    original = deepcopy(record)
    verify_progress(record, 4, require_succeeded=True)
    assert record == original


@pytest.mark.parametrize(
    "cursors",
    [
        ["prediction:issuance_cursor"],
        ["prediction:maturity_cursor"],
        ["prediction:issuance_cursor", "prediction:maturity_cursor"],
    ],
)
def test_ordinary_worker_empty_prediction_cursors_are_allowed(cursors):
    record = snapshot()
    record["metadata"] += [[key, "[]"] for key in cursors]
    record["application_counts"]["platform_metadata"] = len(record["metadata"])
    validate_owned_snapshot(record)


@pytest.mark.parametrize(
    "row",
    [
        ["prediction:issuance_cursor", '["TEST:owned-but-not-empty"]'],
        ["prediction:maturity_cursor", '["2026-10-02"]'],
        ["prediction:maturity_cursor", "{}"],
        ["prediction:unknown_cursor", "[]"],
        ["unknown", "[]"],
        ["unknown", None],
        ["queue_schema_version", "3.example"],
    ],
)
def test_nonempty_unknown_or_duplicate_metadata_is_rejected(row):
    record = snapshot()
    record["metadata"].append(row)
    record["application_counts"]["platform_metadata"] = len(record["metadata"])
    with pytest.raises(AcceptanceError, match="SCHEMA_VERSION_MISMATCH"):
        validate_owned_snapshot(record)


def test_metadata_count_must_match_permitted_rows():
    record = snapshot()
    record["metadata"].append(["prediction:issuance_cursor", "[]"])
    with pytest.raises(AcceptanceError, match="UNEXPECTED_BUSINESS_DATA"):
        validate_owned_snapshot(record)


class FakeConnection:
    def __init__(self):
        self.commands = []
        self.committed = False
        self.rolled_back = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        self.committed = exc_type is None
        self.rolled_back = exc_type is not None

    def execute(self, query):
        self.commands.append(query)


def fake_runtime(monkeypatch, record=None):
    connection = FakeConnection()
    monkeypatch.setattr(
        accept_container,
        "Settings",
        lambda: SimpleNamespace(psycopg_conninfo=lambda: "not-a-real-connection"),
    )
    monkeypatch.setattr(accept_container, "require_context", lambda *args, **kwargs: None)
    monkeypatch.setattr(accept_container.psycopg, "connect", lambda *args, **kwargs: connection)
    monkeypatch.setattr(
        accept_container, "read_snapshot", lambda _: snapshot() if record is None else record
    )
    return connection


def test_snapshot_enters_readonly_and_never_initializes_queue(monkeypatch, capsys):
    connection = fake_runtime(monkeypatch)

    def unexpected(*args, **kwargs):
        pytest.fail("snapshot must not initialize a task producer")

    monkeypatch.setattr(accept_container, "create_task_app", unexpected)
    assert accept_container.main(["--stage", "snapshot", "--expected-jobs", "0"]) == 0
    assert any("REPEATABLE READ, READ ONLY" in query for query in connection.commands)
    assert '"verified": true' in capsys.readouterr().out


@pytest.mark.parametrize("fail_second", [False, True])
def test_both_defers_use_one_guarded_connection_and_rollback_together(
    monkeypatch, capsys, fail_second
):
    connection = fake_runtime(monkeypatch)
    received = []

    class Deferrer:
        def defer(self, **kwargs):
            received.append(kwargs)
            if fail_second and len(received) == 2:
                raise RuntimeError("secret-password-must-not-appear")
            return len(received)

    class Task:
        def configure(self, **kwargs):
            assert kwargs == {"connection": connection}
            return Deferrer()

    monkeypatch.setattr(
        accept_container,
        "create_task_app",
        lambda *args, **kwargs: SimpleNamespace(tasks={"platform.health_check": Task()}),
    )
    assert accept_container.main(["--stage", "enqueue", "--expected-jobs", "0"]) == int(fail_second)
    assert received == [{"check_id": CHECK_ID}, {"check_id": CHECK_ID}]
    assert connection.committed is not fail_second
    assert connection.rolled_back is fail_second
    assert "secret-password" not in capsys.readouterr().out


def test_owned_database_failure_happens_before_producer_creation(monkeypatch, capsys):
    record = snapshot()
    record["application_counts"]["simulation_accounts"] = 1
    connection = fake_runtime(monkeypatch, record)

    def unexpected(*args, **kwargs):
        pytest.fail("guard failure must not initialize a task producer")

    monkeypatch.setattr(accept_container, "create_task_app", unexpected)
    assert accept_container.main(["--stage", "enqueue", "--expected-jobs", "0"]) == 1
    assert connection.rolled_back
    assert "UNEXPECTED_BUSINESS_DATA" in capsys.readouterr().out
