"""Real API/PG export reads against UUID-owned TEST reports; no production source."""

import csv
import io
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import event
from sqlalchemy.orm import Session
from test_comparison_service_postgres import detail, prepare, refresh
from test_execution_accounts_postgres import counts
from test_execution_accounts_postgres import database as database  # noqa: F401
from valuation_fixtures import change_input

from laicai.execution import (
    comparison_service,
    comparison_sources,
    replay,
    valuation_service,
    valuation_sources,
)
from laicai.main import create_app
from laicai.platform.config import Settings

pytestmark = pytest.mark.integration


def client_app(database):
    return create_app(
        Settings(database_url=SecretStr(database.url.render_as_string(hide_password=False)))
    )


def url(item, report_id):
    return f"/api/v1/simulations/accounts/{item.strategy_account_id}/comparison-reports/{report_id}"


@pytest.mark.parametrize("mode", ["complete", "missing", "pending"])
def test_actual_get_json_csv_and_detail_share_points_and_never_write(database, monkeypatch, mode):
    with Session(database) as session, session.begin():
        item = prepare(session, monkeypatch, mode=mode)
        identifier = refresh(session, item)["report_id"]
        original = detail(session, item, identifier)
        before = {
            identifier: counts(session, identifier)
            for identifier in (item.strategy_account_id, item.benchmark_account_id)
        }

    def forbidden(*_args, **_kwargs):
        pytest.fail("fixed export must not refresh or contact any source")

    monkeypatch.setattr(comparison_service, "refresh", forbidden)
    monkeypatch.setattr(valuation_service, "refresh", forbidden)
    monkeypatch.setattr(comparison_sources, "load", forbidden)
    monkeypatch.setattr(valuation_sources, "load", forbidden)
    statements = []

    def trace(_conn, _cursor, statement, *_args):
        statements.append(statement.lstrip().split()[0].upper())

    app = client_app(database)
    with TestClient(app) as client:
        event.listen(app.state.engine, "before_cursor_execute", trace)
        try:
            base = url(item, identifier)
            for selected in ({}, {"start_at": original["end_at"], "end_at": original["end_at"]}):
                query = {"scope": "fixture", **selected}
                fixed = client.get(base, params=query)
                assert fixed.status_code == 200, fixed.text
                expected = fixed.json()
                exported = client.get(base + "/export", params={**query, "format": "json"})
                assert exported.status_code == 200, exported.text
                body = exported.json()
                for key in (
                    "report_id",
                    "pair_id",
                    "summary",
                    "points",
                    "start_at",
                    "end_at",
                    "known_at",
                    "published_at",
                    "status",
                ):
                    assert body[key] == expected[key]
                csv_response = client.get(base + "/export", params=query)
                assert csv_response.status_code == 200, csv_response.text
                assert csv_response.content.startswith(b"\xef\xbb\xbf")
                rows = list(csv.DictReader(io.StringIO(csv_response.content.decode("utf-8-sig"))))
                assert len(rows) == len(expected["points"])
                for row, point in zip(rows, expected["points"], strict=True):
                    assert row["report_id"] == identifier
                    assert row["start_at"] == expected["start_at"]
                    assert row["end_at"] == expected["end_at"]
                    assert row["point_as_of"] == point["as_of"]
                    assert row["point_benchmark_nav"] == (point["benchmark"]["nav"] or "")
                    assert row["summary_excess_return"] == (
                        expected["summary"]["excess_return"] or ""
                    )
                for response, suffix in ((exported, "json"), (csv_response, "csv")):
                    assert response.headers["content-disposition"] == (
                        f'attachment; filename="comparison-report.{suffix}"'
                    )
                    assert response.headers["cache-control"] == "no-store"
                    assert response.headers["x-content-type-options"] == "nosniff"
                    for header, name in (
                        ("Report-Id", "report_id"),
                        ("Pair-Id", "pair_id"),
                        ("Range-Start", "start_at"),
                        ("Range-End", "end_at"),
                        ("Known-At", "known_at"),
                        ("Published-At", "published_at"),
                    ):
                        assert response.headers["X-Laicai-" + header] == expected[name]
                assert "text/csv" in csv_response.headers["content-type"]
                assert "application/json" in exported.headers["content-type"]
        finally:
            event.remove(app.state.engine, "before_cursor_execute", trace)
    assert statements and set(statements) <= {"SELECT", "SHOW", "SET"}
    with Session(database) as session:
        assert {identifier: counts(session, identifier) for identifier in before} == before


def test_query_range_scope_missing_and_account_boundaries(database, monkeypatch):
    with Session(database) as session, session.begin():
        item = prepare(session, monkeypatch)
        identifier = refresh(session, item)["report_id"]
        original = detail(session, item, identifier)
        other = prepare(session, monkeypatch)
    with TestClient(client_app(database)) as client:
        base = url(item, identifier) + "/export"
        assert client.get(base).status_code == 403
        assert client.get(base, params={"scope": "real", "format": "json"}).status_code == 403
        queries = [
            "scope=fixture&format=xlsx",
            "scope=fixture&format=CSV",
            "scope=fixture&format=json&format=csv",
            "scope=fixture&start_at=bad&start_at=bad",
            "scope=fixture&scope=fixture",
            "scope=fixture&clock=2030-01-01",
            "scope=fixture&now=2030-01-01",
            "scope=fixture&price=1",
            "scope=fixture&limit=10",
            "scope=fixture&refresh=true",
            "scope=fixture&start_at=bad",
            "scope=fixture&end_at=bad",
            "scope=fixture&start_at=2026-09-01",
            "scope=fixture&end_at=",
        ]
        for query in queries:
            response = client.get(base + "?" + query)
            assert response.status_code == 422, (query, response.text)
        for query in (
            {"start_at": original["end_at"], "end_at": original["start_at"]},
            {"start_at": "1900-01-01T00:00:00Z"},
            {"end_at": "2099-01-01T00:00:00Z"},
            {
                "start_at": replay.encode(
                    replay._timestamp(original["start_at"]) + timedelta(seconds=1)
                )
            },
            {
                "start_at": original["start_at"][:-1]
                if original["start_at"].endswith("Z")
                else "bad"
            },
        ):
            assert client.get(base, params={"scope": "fixture", **query}).status_code == 422
        for method in (client.post, client.put, client.patch, client.delete):
            assert method(base + "?scope=fixture").status_code == 405
        assert client.get(url(item, "f" * 64) + "/export?scope=fixture").status_code == 404
        assert client.get(url(other, identifier) + "/export?scope=fixture").status_code == 404
        benchmark = base.replace(item.strategy_account_id, item.benchmark_account_id)
        assert client.get(benchmark + "?scope=fixture").status_code in (403, 404)


def test_export_keeps_requested_old_report_when_newer_report_is_incomplete(database, monkeypatch):
    with Session(database) as session, session.begin():
        item = prepare(session, monkeypatch)
        first = refresh(session, item)["report_id"]
        old = detail(session, item, first)
        item.clock.now += timedelta(seconds=3)
        change_input(item, monkeypatch, prices=())
        valuation_service.refresh(session, item.benchmark_account_id, test_scope=True)
        newer = refresh(session, item)["report_id"]
        assert newer != first
    with TestClient(client_app(database)) as client:
        response = client.get(url(item, first) + "/export?scope=fixture&format=json")
        assert response.status_code == 200, response.text
        assert response.json()["report_id"] == first
        assert response.json()["points"] == old["points"]
        latest = client.get(url(item, newer) + "/export?scope=fixture&format=json")
        assert latest.status_code == 200 and latest.json()["status"] == "incomplete"
        assert latest.json()["points"][-1]["benchmark"]["nav"] is None
