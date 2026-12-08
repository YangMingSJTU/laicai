"""Exact report-target admission and HTTP framing, with no resources."""

from copy import deepcopy
from datetime import timedelta

import pytest
import test_release_result_routes as http_tests
from sqlalchemy.dialects import postgresql
from test_release_result_views import INSTRUMENT, NOW, OTHER_RELEASE, RELEASE, Store, identifier

from laicai.execution import accounts
from laicai.research.strategies import release_result_routes as routes
from laicai.research.strategies import release_result_views as views

REPORT = "e" * 64
RUN = identifier(1001)
PATH = f"/api/v1/strategies/releases/{RELEASE}/backtests/{RUN}"
QUERY = {"scope": "fixture", "instrument_id": INSTRUMENT, "report_id": REPORT}
client = http_tests.client


class TargetResult(list):
    def mappings(self):
        return self

    def one_or_none(self):
        assert len(self) <= 1
        return self[0] if self else None


class TargetStore(Store):
    def __init__(self):
        super().__init__()
        self.runs[0].update(status="succeeded", report_id=REPORT, attempt=1)
        self.frozen_config = deepcopy(self.release.config)
        self.config_bytes = None
        self.returned = []

    def execute(self, query):
        sql = str(query.compile(dialect=postgresql.dialect()))
        params = query.compile().params
        self.sql.append(sql)
        assert "WHERE backtest_runs.release_id = " in sql and "backtest_runs.id = " in sql
        assert "CASE WHEN" in sql and "octet_length" in sql
        assert "backtest_runs.request," not in sql and "backtest_runs.environment" not in sql
        assert "FOR UPDATE" not in sql and "FROM backtest_reports" not in sql
        assert "ORDER BY" not in sql and "LIMIT" not in sql
        rows = []
        for row in self.runs:
            if row["id"] == params["id_1"] and row["release_id"] == params["release_id_1"]:
                size = (
                    len(views._json(self.frozen_config).encode())
                    if self.config_bytes is None
                    else self.config_bytes
                )
                rows.append(
                    {
                        **deepcopy(row),
                        "frozen_config_bytes": size,
                        "frozen_config": (
                            deepcopy(self.frozen_config)
                            if type(size) is int and size <= views.MAX_METADATA_BYTES
                            else None
                        ),
                    }
                )
        self.returned.extend(row["id"] for row in rows)
        return TargetResult(rows)


@pytest.fixture
def target(monkeypatch):
    monkeypatch.setattr(views, "utc_now", lambda: NOW)
    for name in ("_run_rows", "_page", "_bounded_members", "backtest_directory"):
        monkeypatch.setattr(views, name, lambda *_a, **_k: pytest.fail("directory enumeration"))
    for name in ("read_account", "_reconstruct"):
        monkeypatch.setattr(accounts, name, lambda *_a, **_k: pytest.fail("financial replay"))
    return TargetStore()


def read(target, **changes):
    return views.backtest_target(target, RELEASE, RUN, **{**QUERY, **changes})


def test_explicit_oldest_target_uses_one_thin_row_not_any_directory_prefix(target):
    for row in target.runs[1:]:
        row["initial_cash"] = "malformed unrelated metadata"
    target.visibility.archived = True
    result = read(target)
    assert set(result) == {
        "contract",
        "release_id",
        "instrument_id",
        "scope",
        "config_hash",
        "code_hash",
        "checked_at",
        "item",
    }
    assert result["contract"] == "strategy-release-backtest/v1"
    assert result["config_hash"] == target.release.config_hash
    assert result["code_hash"] == target.release.code_hash
    assert result["checked_at"] == NOW.isoformat()
    assert len(result["item"]) == 16 and result["item"]["id"] == RUN
    assert result["item"]["report_id"] == REPORT
    assert target.returned == [RUN]
    assert len([sql for sql in target.sql if "FROM backtest_runs" in sql]) == 1
    assert not {"request", "environment", "strategy_config", "request_hash"} & set(result["item"])


@pytest.mark.parametrize("status", ["queued", "running", "retry_wait", "failed", "cancelled"])
def test_known_task_without_the_requested_report_is_conflict_not_fallback(target, status):
    target.runs[0].update(status=status, report_id=None)
    with pytest.raises(views.ResultsRejected) as error:
        read(target)
    assert (error.value.code, error.value.status) == ("RELEASE_RESULTS_REPORT_CHANGED", 409)


def test_another_report_pointer_is_never_substituted(target):
    target.runs[0]["report_id"] = "f" * 64
    with pytest.raises(views.ResultsRejected, match="RELEASE_RESULTS_REPORT_CHANGED"):
        read(target)


@pytest.mark.parametrize("kind", ["missing", "foreign-release"])
def test_missing_and_foreign_release_runs_have_the_same_not_found_response(target, kind):
    if kind == "missing":
        target.runs.pop(0)
    else:
        target.runs[0]["release_id"] = OTHER_RELEASE
    with pytest.raises(views.ResultsRejected) as error:
        read(target)
    assert (error.value.code, error.value.status) == ("BACKTEST_RUN_NOT_FOUND", 404)


@pytest.mark.parametrize(
    "field,value",
    [
        ("frozen_release_id", OTHER_RELEASE),
        ("frozen_code_hash", "f" * 64),
        ("instrument_id", "TEST:OTHER"),
        ("data_mode", "real"),
        ("attempt", True),
        ("initial_cash", "1e5"),
        ("request_hash", "not-a-hash"),
    ],
)
def test_selected_thin_row_must_match_all_original_anchors(target, field, value):
    target.runs[0][field] = value
    with pytest.raises(views.ResultsRejected, match="RELEASE_RESULTS_STORAGE_INVALID"):
        read(target)


@pytest.mark.parametrize("kind", ["changed", "unknown-key", "list", "noncanonical"])
def test_selected_frozen_config_is_revalidated_and_exact_not_only_a_hash_label(target, kind):
    if kind == "changed":
        target.frozen_config["name"] = "A different frozen configuration"
    elif kind == "unknown-key":
        target.frozen_config["unexpected"] = True
    elif kind == "list":
        target.frozen_config = []
    else:
        target.frozen_config["instrument_ids"] = (INSTRUMENT,)
    with pytest.raises(ValueError):
        read(target)


@pytest.mark.parametrize("size", [None, False, 0, -1, views.MAX_METADATA_BYTES + 1])
def test_config_size_is_bounded_and_malformed_sizes_fail_closed(target, size):
    # None here represents a real SQL NULL, rather than the fake's automatic size.
    if size is None:
        target.frozen_config = None
    else:
        target.config_bytes = size
    with pytest.raises(views.ResultsRejected):
        read(target)


@pytest.mark.parametrize("field", ["created_at", "updated_at"])
def test_selected_run_clocks_remain_between_release_and_this_check(target, field):
    target.runs[0][field] = (
        target.release.published_at - timedelta(seconds=1)
        if field == "created_at"
        else NOW + timedelta(seconds=1)
    )
    with pytest.raises(views.ResultsRejected, match="RELEASE_RESULTS_STORAGE_INVALID"):
        read(target)


def test_single_target_route_retains_the_original_rr_ro_session_boundary(monkeypatch, client):
    events, _ = http_tests.install(monkeypatch, client)
    reader = MockTarget(events)
    monkeypatch.setattr(routes.views, "backtest_target", reader)
    response = client.get(PATH, params=QUERY)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert reader.calls == [(RELEASE, RUN, QUERY)]
    assert events == [
        "RR",
        "begin",
        "RO",
        "session",
        "read",
        "session-exit",
        "transaction-exit",
        "connection-exit",
    ]


class MockTarget:
    def __init__(self, events):
        self.events, self.calls = events, []

    def __call__(self, _session, release, run, **query):
        self.events.append("read")
        self.calls.append((release, run, query))
        return {"selected": True}


@pytest.mark.parametrize(
    "query",
    [
        {},
        {"scope": "fixture", "instrument_id": INSTRUMENT},
        {**QUERY, "report_id": ""},
        {**QUERY, "report_id": "E" * 64},
        {**QUERY, "report_id": "f" * 63},
        {**QUERY, "limit": "20"},
        {**QUERY, "context": "opaque"},
        {**QUERY, "scope": "formal"},
        [*QUERY.items(), ("report_id", REPORT)],
    ],
)
def test_single_target_queries_are_exact_three_fields_before_database(client, query):
    response = client.get(PATH, params=query)
    assert response.status_code == 422 and response.headers["cache-control"] == "no-store"
    assert response.json()["detail"]["code"] == "RELEASE_RESULTS_INVALID_QUERY"


@pytest.mark.parametrize("run_id", ["not-a-uuid", "11111111111141118111111111111111"])
def test_single_target_path_rejects_noncanonical_identity(client, run_id):
    response = client.get(PATH.rsplit("/", 1)[0] + "/" + run_id, params=QUERY)
    assert response.status_code == 422 and response.headers["cache-control"] == "no-store"


def test_single_target_cannot_relabel_fixture_as_real_before_database(client):
    response = client.get(PATH, params={**QUERY, "scope": "real"})
    assert response.status_code == 403 and response.headers["cache-control"] == "no-store"
    assert response.json()["detail"]["code"] == "RELEASE_RESULTS_SCOPE_MISMATCH"


def test_normal_app_registers_the_exact_target_without_initializing_database():
    from laicai.main import create_app
    from laicai.platform.config import Settings

    app = create_app(Settings(database_url=None, static_dir=None))
    assert "/api/v1/strategies/releases/{release_id}/backtests/{run_id}" in app.openapi()["paths"]


@pytest.mark.parametrize(
    "code,status,expected",
    [
        ("BACKTEST_RUN_NOT_FOUND", 404, 404),
        ("RELEASE_RESULTS_REPORT_CHANGED", 409, 409),
        ("RELEASE_RESULTS_STORAGE_INVALID", 503, 503),
        ("private-code", 403, 503),
        ("RELEASE_RESULTS_REPORT_CHANGED", 200, 503),
    ],
)
def test_target_errors_are_closed_no_store_and_exit_the_session(
    monkeypatch, client, code, status, expected
):
    events, _ = http_tests.install(monkeypatch, client)

    def reject(*_args, **_kwargs):
        raise views.ResultsRejected(code, status)

    monkeypatch.setattr(routes.views, "backtest_target", reject)
    response = client.get(PATH, params=QUERY)
    assert response.status_code == expected and response.headers["cache-control"] == "no-store"
    assert response.json()["detail"]["code"] == (
        code if expected == status else "RELEASE_RESULTS_STORAGE_UNAVAILABLE"
    )
    assert events[-3:] == ["session-exit", "transaction-exit", "connection-exit"]
