"""Bounded batch SQL shape and no per-release query growth, without a database."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql
from test_strategy_overview import NOW, fixture

from laicai.research.strategies import runtime_reads as reads
from laicai.research.strategies.service import StrategyConflict


class BatchSession:
    def __init__(self, pairs):
        self.scalar_queries, self.execute_queries = [], []

        def all_maps(name):
            return {key: value for _, item in pairs for key, value in getattr(item, name).items()}

        self.scalar_rows = [
            list(all_maps(name).values())
            for name in (
                "instances",
                "visibility",
                "versions",
                "instruments",
                "latest",
                "runs",
                "snapshots",
                "calendars",
            )
        ]
        self.execute_rows = [[], [], []]

    def scalars(self, query):
        self.scalar_queries.append(query)
        return self.scalar_rows.pop(0)

    def execute(self, query):
        self.execute_queries.append(query)
        return SimpleNamespace(all=lambda: self.execute_rows.pop(0))


@pytest.mark.parametrize("count", [1, 20, 200])
def test_query_count_is_constant_for_complete_bounded_release_set(count):
    pairs = [fixture(index + 1) for index in range(count)]
    session = BatchSession(pairs)
    result = reads.load_runtime_reads(
        session, [row for row, _ in pairs], scope="fixture", checked_at=NOW
    )
    assert len(result.release_ids) == count
    assert len(session.scalar_queries) == 8
    assert len(session.execute_queries) == 3
    assert not session.scalar_rows and not session.execute_rows
    for query in session.scalar_queries + session.execute_queries:
        sql = str(query.compile(dialect=postgresql.dialect()))
        assert not any(
            word in sql
            for word in (
                "FOR UPDATE",
                "FOR SHARE",
                "INSERT",
                "UPDATE ",
                "ADVISORY",
                "simulation_accounts",
            )
        )


def test_raw_latest_selection_never_filters_away_bad_future_or_wrong_mode_heads():
    pairs = [fixture()]
    session = BatchSession(pairs)
    reads.load_runtime_reads(session, [pairs[0][0]], scope="fixture", checked_at=NOW)
    latest = str(session.scalar_queries[4].compile(dialect=postgresql.dialect()))
    assert "row_number() OVER (PARTITION BY strategy_observations.release_id" in latest
    assert "decision_date DESC, strategy_observations.sequence DESC" in latest
    assert "recorded_at <=" not in latest
    assert "data_mode =" not in latest
    assert "status =" not in latest


def test_next_calendar_retains_exact_original_membership_and_order():
    pairs = [fixture()]
    session = BatchSession(pairs)
    reads.load_runtime_reads(session, [pairs[0][0]], scope="fixture", checked_at=NOW)
    sql = str(session.execute_queries[2].compile(dialect=postgresql.dialect()))
    assert "calendar_snapshots.venue = instruments.venue" in sql
    assert "calendar_snapshots.timezone = instruments.timezone" in sql
    assert "calendar_snapshots.verified IS true" in sql
    assert "observations.decision_date DESC, observations.sequence DESC" in sql
    assert "calendar_snapshots.as_of <=" in sql


def test_empty_collection_does_not_query_anything():
    class NoSession:
        def __getattr__(self, _):
            pytest.fail("EMPTY_BATCH_QUERIED_STORAGE")

    result = reads.load_runtime_reads(NoSession(), [], scope="real", checked_at=NOW)
    assert result.release_ids == frozenset()


def test_duplicate_or_over_capacity_releases_are_rejected_before_sql():
    row, _ = fixture()
    for values in ([row, row], [fixture(index + 1)[0] for index in range(201)]):
        with pytest.raises(StrategyConflict, match="OVERVIEW_EVIDENCE_CAPACITY_EXCEEDED"):
            reads.load_runtime_reads(object(), values, scope="fixture", checked_at=NOW)


@pytest.mark.parametrize("table_index", range(8))
def test_each_indexed_batch_has_a_strict_output_budget(table_index):
    pairs = [fixture()]
    session = BatchSession(pairs)
    cap = 400 if table_index >= 6 else 200
    session.scalar_rows[table_index] = [object()] * (cap + 1)
    with pytest.raises(StrategyConflict, match="OVERVIEW_EVIDENCE_CAPACITY_EXCEEDED"):
        reads.load_runtime_reads(session, [pairs[0][0]], scope="fixture", checked_at=NOW)


@pytest.mark.parametrize("index,cap", [(0, 1001), (1, 100_000), (2, 200)])
def test_metadata_evidence_and_next_calendar_budgets_fail_without_sampling(index, cap):
    pairs = [fixture()]
    session = BatchSession(pairs)
    session.execute_rows[index] = [("key", "value")] * (cap + 1)
    with pytest.raises(StrategyConflict, match="OVERVIEW_EVIDENCE_CAPACITY_EXCEEDED"):
        reads.load_runtime_reads(session, [pairs[0][0]], scope="fixture", checked_at=NOW)


def test_exact_run_pointer_and_both_possible_reference_owners_are_preloaded():
    row, value = fixture()
    current = SimpleNamespace(id="run-pointer", request={"snapshot_id": "a" * 64})
    latest = SimpleNamespace(release_id=row.id, input_refs={"snapshot_id": "b" * 64})
    value = replace(value, latest={row.id: latest}, runs={current.id: current})
    session = BatchSession([(row, value)])
    session.execute_rows[0] = [(f"strategy-observe:{row.id}:run", current.id)]
    result = reads.load_runtime_reads(session, [row], scope="fixture", checked_at=NOW)
    run_sql = session.scalar_queries[5].compile(dialect=postgresql.dialect())
    assert [current.id] in run_sql.params.values()
    snapshot_sql = session.scalar_queries[6].compile(dialect=postgresql.dialect())
    assert set(
        next(value for value in snapshot_sql.params.values() if isinstance(value, list))
    ) == {"a" * 64, "b" * 64}
    assert result.latest[row.id] is latest and result.runs[current.id] is current
