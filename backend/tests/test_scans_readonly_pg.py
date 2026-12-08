"""Opt-in retained current-chain scan reads; never seed, migrate or run a Worker.

Reuses the existing exact-target, original-fingerprint and export acceptance.
The third explicit flag ensures an alerts-only opt-in cannot run new coverage.
"""

import os
from datetime import datetime

import pytest
from sqlalchemy import event
from test_alerts_readonly_pg import (
    retained_api,  # noqa: F401 - pytest fixture registered by import
)
from test_alerts_readonly_pg import (
    test_actual_api_alerts_and_fixed_financial_exports_preserve_retained_database as verify_exports,
)

from laicai.platform.scan_records import COMPONENT_SCOPES, COVERAGE, PROFILE_KEY, metadata_key

PATH = "/api/v1/system/scans"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(
            os.environ.get(flag) != "1"
            for flag in (
                "LAICAI_SCANS_READONLY_ACCEPTANCE",
                "LAICAI_ALERTS_READONLY_ACCEPTANCE",
                "LAICAI_E2E_DATABASE_ISOLATED",
            )
        ),
        reason="Explicit scans/alerts read-only acceptance and isolated database flags required",
    ),
]


def test_scan_reads_and_original_exports_preserve_the_retained_database(request):
    retained = request.getfixturevalue("retained_api")
    client, _, calls, _, _ = retained
    engine = client.app.state.engine
    snapshots = []
    active_scope = ["real"]

    def guard(connection, _cursor, statement, parameters, *_args):
        normalized = " ".join(statement.upper().split())
        if normalized.startswith("SELECT PLATFORM_METADATA.KEY, PLATFORM_METADATA.VALUE "):
            assert "FOR UPDATE" not in normalized and "FOR SHARE" not in normalized
            assert set(parameters.values()) == {
                PROFILE_KEY,
                *(
                    metadata_key(key)
                    for key in COVERAGE
                    if COMPONENT_SCOPES[key] in {active_scope[0], "shared"}
                ),
            }
            snapshots.append(
                (
                    connection.get_isolation_level(),
                    connection.exec_driver_sql("SHOW transaction_read_only").scalar_one(),
                )
            )

    event.listen(engine, "before_cursor_execute", guard)
    try:
        for enabled in (False, True):
            # Change only this in-process app's read configuration; no persistent
            # source approval, provider, database row or daily service changes.
            client.app.state.settings = client.app.state.settings.model_copy(
                update={"market_collection_enabled": enabled}
            )
            for scope in ("real", "fixture"):
                active_scope[0] = scope
                before_reads = len(snapshots)
                response = client.get(PATH, params={"scope": scope})
                assert response.status_code == 200
                assert response.headers["cache-control"] == "no-store"
                body = response.json()
                assert body["scope"] == scope and body["threshold_seconds"] == 180
                assert body["coverage"] == list(COVERAGE)
                assert [item["key"] for item in body["items"]] == body["coverage"]
                checked = datetime.fromisoformat(body["checked_at"])
                expires = datetime.fromisoformat(body["expires_at"])
                assert 0 <= (expires - checked).total_seconds() <= 60
                assert len(snapshots) == before_reads + 1
                assert body["worker_mode"] is None
                assert body["configuration_match"] == "unrecorded"
                assert body["cycle_started_at"] is None
                for item in body["items"]:
                    applicable = COMPONENT_SCOPES[item["key"]] in {scope, "shared"}
                    assert item["state"] == ("missing" if applicable else "not_scheduled")
                    assert item["last_scan"] is None and item["started_at"] is None
                    assert item["outcome"] is None
                # No unified-profile producer has touched this retained database.
                # Old collection/registered timestamps cannot become new evidence.
                assert len(body["items"]) == 15
        assert len(snapshots) == 4
        assert set(snapshots) == {("REPEATABLE READ", "on")}
        before_invalid = len(calls)
        for query, status in (
            ("scope=real&scope=real", 400),
            ("now=DO_NOT_ECHO_THIS_TOKEN", 400),
            ("scope=DO_NOT_ECHO_THIS_TOKEN", 422),
            ("scope=", 422),
        ):
            response = client.get(PATH + "?" + query)
            assert response.status_code == status
            assert response.headers["cache-control"] == "no-store"
            assert "DO_NOT_ECHO_THIS_TOKEN" not in response.text
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            assert client.request(method, PATH, json={"enabled": True}).status_code == 405
        assert len(calls) == before_invalid
    finally:
        event.remove(engine, "before_cursor_execute", guard)
    verify_exports(retained)
