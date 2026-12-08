"""Actual HTTP/PG statements from TEST accounts, with zero export writes."""

import csv
import io
from copy import deepcopy
from decimal import Decimal

import pytest
from sqlalchemy import event
from test_confirmation_accounts_postgres import api, confirm, mature, path, receipt
from test_execution_accounts_postgres import counts, database, key, submit, workspace

from laicai.execution import account_exports as exports
from laicai.execution import accounts, replay
from laicai.execution.models import SimulationAccount

pytestmark = pytest.mark.integration
__all__ = ["api", "database", "workspace"]


@pytest.mark.parametrize("stage", ["empty", "submitted", "pending", "partial"])
def test_actual_http_download_is_fixed_complete_and_never_writes(api, monkeypatch, stage):
    client, item, session = api
    if stage != "empty":
        accepted = submit(session, item)
        if stage != "submitted":
            opening = mature(item, monkeypatch)
            confirm(
                session,
                item,
                accepted,
                None if stage == "pending" else receipt(session, item, opening, price="100"),
            )
    original = client.get(path(item) + "?scope=fixture").json()
    before = counts(session, item.account_id)
    head = deepcopy(session.get(SimulationAccount, item.account_id).projection)
    statements = []

    def trace(_conn, _cursor, statement, *_args):
        statements.append(statement.lstrip().split()[0].upper())

    event.listen(session.get_bind(), "before_cursor_execute", trace)
    try:
        query = {"scope": "fixture", "expected_revision": original["revision"]}
        json_file = client.get(path(item) + "/export", params={**query, "format": "json"})
        assert json_file.status_code == 200, json_file.text
        output = json_file.json()
        assert output["account"]["revision"] == original["revision"]
        assert output["account"]["state_hash"] == original["state_hash"]
        assert output["account"]["processed_at"] == original["processed_at"]
        assert output["balances"]["positions"] == original["positions"]
        for name in ("cash", "frozen_cash", "available_cash"):
            assert output["balances"][name] == original[name]
        assert output["balances"]["trading_fees"] == original["fees"]
        assert output["orders"] == [
            {name: order[name] for name in exports.ORDER_FIELDS} for order in original["orders"]
        ]
        assert [{k: v for k, v in row.items() if k != "sequence"} for row in output["events"]] == (
            original["events"]
        )
        assert [row["sequence"] for row in output["facts"]] == list(
            range(1, original["revision"] + 1)
        )
        fixed = {k: v for k, v in output.items() if k != "ledger_id"}
        assert output["ledger_id"] == replay.digest(fixed)
        csv_file = client.get(path(item) + "/export", params={**query, "format": "csv"})
        assert csv_file.status_code == 200, csv_file.text
        assert csv_file.content.startswith(b"\xef\xbb\xbf")
        rows = list(csv.DictReader(io.StringIO(csv_file.content.decode("utf-8-sig"))))
        for kind, section in (("event", "events"), ("order", "orders"), ("fact", "facts")):
            selected = [row for row in rows if row["record_type"] == kind]
            assert len(selected) == len(output[section])
            for row, expected in zip(selected, output[section], strict=True):
                for name, value in expected.items():
                    assert row[name] == ("" if value is None else str(value))
        for response, suffix in ((json_file, "json"), (csv_file, "csv")):
            assert response.headers["content-disposition"] == (
                f'attachment; filename="account-ledger.{suffix}"'
            )
            assert response.headers["cache-control"] == "no-store"
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["X-Laicai-Ledger-Id"] == output["ledger_id"]
            for header, name in (
                ("Account-Id", "id"),
                ("Account-Revision", "revision"),
                ("State-Hash", "state_hash"),
                ("Binding-Hash", "binding_hash"),
                ("Data-Mode", "data_mode"),
                ("Currency", "currency"),
            ):
                assert response.headers["X-Laicai-" + header] == str(output["account"][name])
        assert client.get(path(item) + "/export", params={**query, "format": "json"}).content == (
            json_file.content
        )
    finally:
        event.remove(session.get_bind(), "before_cursor_execute", trace)
    assert statements and set(statements) <= {"SELECT", "SAVEPOINT", "RELEASE"}
    assert counts(session, item.account_id) == before
    assert session.get(SimulationAccount, item.account_id).projection == head


def test_revision_changes_require_refresh_instead_of_silently_exporting_new_head(api):
    client, item, session = api
    original = client.get(path(item) + "/export?scope=fixture&expected_revision=0&format=json")
    assert original.status_code == 200
    accounts.set_state(
        session,
        item.account_id,
        state="paused",
        expected_revision=0,
        key=key(),
        test_scope=True,
    )
    before = counts(session, item.account_id)
    stale = client.get(path(item) + "/export?scope=fixture&expected_revision=0")
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "REVISION_CONFLICT"
    current = client.get(path(item) + "/export?scope=fixture&expected_revision=1&format=json")
    assert (
        current.status_code == 200 and current.json()["ledger_id"] != original.json()["ledger_id"]
    )
    assert current.json()["events"][0]["kind"] == "desired_state"
    assert current.json()["events"][0]["cash"] == "0"  # no invented cash movement
    assert current.json()["balances"] == original.json()["balances"]
    assert len(current.json()["facts"]) == 1
    assert counts(session, item.account_id) == before


@pytest.mark.parametrize(
    "query",
    [
        "scope=fixture",
        "scope=fixture&expected_revision=-1",
        "scope=fixture&expected_revision=true",
        "scope=fixture&expected_revision=1.5",
        "scope=fixture&expected_revision=0&format=xlsx",
        "scope=fixture&expected_revision=0&format=json&format=csv",
        "scope=fixture&expected_revision=0&expected_revision=0",
        "scope=fixture&expected_revision=0&scope=fixture",
        "scope=fixture&expected_revision=0&price=1",
        "scope=fixture&expected_revision=0&now=2030-01-01",
        "scope=fixture&expected_revision=0&refresh=true",
    ],
)
def test_export_rejects_injected_controls_missing_or_repeated_parameters(api, query):
    client, item, _ = api
    response = client.get(path(item) + "/export?" + query)
    assert response.status_code == 422, response.text


def test_real_other_account_and_mutations_remain_closed(api):
    client, item, session = api
    before = counts(session, item.account_id)
    assert client.get(path(item) + "/export?expected_revision=0").status_code == 403
    assert (
        client.get(
            "/api/v1/simulations/accounts/missing/export?scope=fixture&expected_revision=0"
        ).status_code
        == 404
    )
    base = path(item) + "/export?scope=fixture&expected_revision=0"
    for method in (client.post, client.put, client.patch, client.delete):
        assert method(base).status_code == 405
    assert counts(session, item.account_id) == before


def test_invalid_projection_never_exports_a_zero_or_repaired_head(api):
    client, item, session = api
    row = session.get(SimulationAccount, item.account_id)
    row.projection = {**row.projection, "cash": "0"}
    session.flush()
    before = counts(session, item.account_id)
    response = client.get(path(item) + "/export?scope=fixture&expected_revision=0")
    assert (
        response.status_code == 409 and response.json()["detail"]["code"] == "PROJECTION_MISMATCH"
    )
    assert counts(session, item.account_id) == before and row.projection["cash"] == "0"


@pytest.mark.parametrize("paid", [False, True])
def test_company_action_claims_cash_and_tax_are_not_lost_or_double_counted(api, monkeypatch, paid):
    from corporate_fixtures import drain, seed

    client, _, session = api
    item = seed(session, monkeypatch, paid=paid, split=True)
    drain(session, item)
    summary = accounts.read_account(session, item.account_id, test_scope=True)
    before = counts(session, item.account_id)
    response = client.get(
        path(item) + "/export",
        params={"scope": "fixture", "expected_revision": summary["revision"], "format": "json"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["balances"]["trading_fees"] == "20"
    assert Decimal(payload["balances"]["cash"]) == Decimal("80160" if paid else "79980")
    assert sum(Decimal(item["amount"]) for item in payload["balances"]["receivables"]) == (
        0 if paid else 200
    )
    assert sum(Decimal(item["amount"]) for item in payload["balances"]["payables"]) == (
        0 if paid else 20
    )
    assert payload["balances"]["positions"] == summary["positions"]
    assert any(row["kind"] == "company_action" for row in payload["source_refs"])
    assert not {"supplied", "provider_payload", "binding", "rules", "action"} & payload.keys()
    assert counts(session, item.account_id) == before
