"""Acceptance tooling cannot seed a reused database or run without explicit gates."""

from importlib.metadata import version
from types import SimpleNamespace

import pytest
from accept_comparison import (
    ARTIFACT_ROOT,
    DATABASE,
    FLAGS,
    assert_empty,
    check_flags,
    checked_engine,
    financial,
    output_path,
    validate_bootstrap,
    write_json,
)

from laicai.market.catalog import candidate_instrument


@pytest.mark.parametrize("enabled", [(), (FLAGS[0],), (FLAGS[1],)])
def test_acceptance_needs_both_flags_before_any_database_access(monkeypatch, enabled):
    import accept_comparison

    for name in FLAGS:
        monkeypatch.delenv(name, raising=False)
    for name in enabled:
        monkeypatch.setenv(name, "1")

    def forbidden(*_):
        pytest.fail("missing isolation flags must fail before constructing an engine")

    monkeypatch.setattr(accept_comparison, "create_database_engine", forbidden)
    with pytest.raises(RuntimeError, match="both explicit"):
        checked_engine(None)


def test_double_flags_are_exact_not_truthy(monkeypatch):
    monkeypatch.setenv(FLAGS[0], "true")
    monkeypatch.setenv(FLAGS[1], "1")
    with pytest.raises(RuntimeError):
        check_flags()


@pytest.mark.parametrize(
    "database",
    [
        "laicai",
        "laicai_test_comparison_work20260921",
        "laicai_test_benchmark_accepted_restore20260921",
        DATABASE + "_copy",
    ],
)
def test_acceptance_refuses_every_other_database_before_connect(monkeypatch, database):
    import accept_comparison

    for name in FLAGS:
        monkeypatch.setenv(name, "1")
    disposed = []

    def forbidden():
        pytest.fail("wrong database must never be contacted")

    engine = SimpleNamespace(
        url=SimpleNamespace(database=database),
        dispose=lambda: disposed.append(True),
        connect=forbidden,
    )
    monkeypatch.setattr(accept_comparison, "create_database_engine", lambda _: engine)
    with pytest.raises(RuntimeError, match="exact dedicated"):
        checked_engine(None)
    assert disposed == [True]


def test_only_alembic_metadata_may_preexist_a_fresh_seed():
    assert_empty(
        {"schema": {}, "alembic_version": {"count": 1}, "simulation_accounts": {"count": 0}}
    )


@pytest.mark.parametrize(
    "table",
    [
        "simulation_accounts",
        "instruments",
        "observations",
        "account_comparisons",
        "comparison_jobs",
    ],
)
def test_any_existing_application_data_prevents_reseed(table):
    with pytest.raises(RuntimeError, match="empty migrated"):
        assert_empty({"schema": {}, "alembic_version": {"count": 1}, table: {"count": 1}})


def test_worker_financial_comparison_omits_only_report_and_job_tables():
    value = {
        name: {"count": 1}
        for name in [
            "schema",
            "account_comparisons",
            "comparison_jobs",
            "simulation_accounts",
            "account_valuations",
            "instruments",
        ]
    }
    assert set(financial(value)) == {"simulation_accounts", "account_valuations", "instruments"}


def test_output_must_be_a_child_of_the_artifact_directory():
    assert (
        output_path(ARTIFACT_ROOT / "comparison-acceptance")
        == ARTIFACT_ROOT / "comparison-acceptance"
    )
    for path in (
        ARTIFACT_ROOT,
        ARTIFACT_ROOT.parent / "elsewhere",
        ARTIFACT_ROOT / ".." / "outside",
    ):
        with pytest.raises(RuntimeError):
            output_path(path)


def test_evidence_artifacts_are_never_overwritten(tmp_path):
    path = tmp_path / "test.json"
    write_json(path, {"original": True})
    with pytest.raises(RuntimeError, match="overwrite"):
        write_json(path, {"changed": True})
    assert "original" in path.read_text(encoding="utf-8")


def test_only_exact_migration_directory_and_queue_version_bootstrap_is_accepted():
    instruments = [candidate_instrument().model_dump(mode="json")]
    metadata = [{"key": "queue_schema_version", "value": version("procrastinate")}]
    validate_bootstrap(instruments, metadata)
    with pytest.raises(RuntimeError):
        validate_bootstrap(instruments * 2, metadata)
    with pytest.raises(RuntimeError):
        validate_bootstrap(instruments, [*metadata, {"key": "custom", "value": "data"}])
    instruments[0]["name"] = "Existing user's changed data"
    with pytest.raises(RuntimeError):
        validate_bootstrap(instruments, metadata)
