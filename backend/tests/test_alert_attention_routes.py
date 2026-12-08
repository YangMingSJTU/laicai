"""Current badge, full-batch validation and actual database identity; memory only."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from attention_fixtures import decision_contexts
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from test_alert_routes import NOW, PATH, PRIVATE, alert, fail
from test_alert_routes import api as api_fixture
from test_decision_window_alert_routes import decision

from laicai.platform import alert_attention, alert_pages, alerts

api = api_fixture


def test_limit_one_summary_still_validates_all_rows_and_counts_history_separately(api):
    api.rows[:] = [alert(number) for number in range(1, 26)]
    api.rows[20]["source_status"] = "missed"
    response = api.client.get(PATH, params={"limit": 1})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["counts"] == {"active": 25, "waiting": 0, "recovered": 0, "closed": 0}
    assert body["attention"]["counts"] == {"active": 24, "waiting": 0, "historical_missed": 1}
    assert len(body["items"]) == len(body["attention"]["items"]) == 1
    assert body["attention"]["items"][0]["alert_id"] == body["items"][0]["id"]
    assert len(api.attention_reader.call_args.kwargs["items"]) == 25


def test_twenty_first_invalid_row_cannot_be_filtered_out_of_current_summary(api):
    api.rows[:] = [alert(number) for number in range(1, 26)]
    api.rows[20].update(source_status="missed", raw_exception=PRIVATE)
    fail(api.client.get(PATH, params={"limit": 1}), 503, "ALERTS_STORAGE_UNAVAILABLE")
    api.attention_reader.assert_not_called()


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_empty_scope_still_reads_actual_identity_and_attention_not_a_fake_zero(api, scope):
    api.rows.clear()
    response = api.client.get(PATH, params={"scope": scope})
    assert response.status_code == 200, response.text
    assert response.json()["attention"] == {
        "contract": "platform-alert-attention/v1",
        "counts": {"active": 0, "waiting": 0, "historical_missed": 0},
        "items": [],
    }
    assert any("current_user" in event for event in api.events if isinstance(event, str))
    api.attention_reader.assert_called_once_with(api.session, scope=scope, checked_at=NOW, items=[])


@pytest.mark.parametrize(
    "identity",
    [
        ["other_test_database", "laicai", "127.0.0.1", 15432],
        ["laicai_test_alert_routes", "other_role", "127.0.0.1", 15432],
        ["laicai_test_alert_routes", "", "127.0.0.1", 15432],
        ["laicai_test_alert_routes", "laicai", "private-host", 15432],
        ["laicai_test_alert_routes", "laicai", "127.0.0.1/32", 15432],
        ["laicai_test_alert_routes", "laicai", "127.0.0.1", True],
        ["laicai_test_alert_routes", "laicai", "127.0.0.1", 0],
        ["laicai_test_alert_routes", "laicai", "127.0.0.1", 65536],
        ["laicai_test_alert_routes", "laicai", None, 15432],
        ["laicai_test_alert_routes", "laicai", "127.0.0.1", None],
    ],
)
def test_invalid_actual_identity_fails_before_any_loader_even_for_empty_rows(api, identity):
    api.rows.clear()
    api.identity[:] = identity
    fail(api.client.get(PATH), 503, "ALERTS_STORAGE_UNAVAILABLE")
    api.reader.assert_not_called()
    api.attention_reader.assert_not_called()


def test_fixture_gate_uses_actual_database_even_when_empty_and_configured_name_says_test(api):
    api.rows.clear()
    api.identity[0] = "laicai_preview"
    fail(
        api.client.get(PATH, params={"scope": "fixture"}), 403, "ALERTS_FIXTURE_ISOLATION_REQUIRED"
    )
    api.reader.assert_not_called()
    api.attention_reader.assert_not_called()


@pytest.mark.parametrize(
    "configured_host,configured_port,actual_address,actual_port",
    [
        ("postgres", 5432, "172.18.0.2", 5432),
        ("localhost", 15432, "127.0.0.1", 5432),
        ("127.0.0.1", 15432, "::1", 5432),
        (None, None, None, None),
    ],
)
def test_dns_nat_proxy_and_socket_are_pinned_not_resolved_or_falsely_rejected(
    api, configured_host, configured_port, actual_address, actual_port
):
    api.engine.url = make_url(
        "postgresql+psycopg://laicai@127.0.0.1:15432/laicai_test_alert_routes"
    ).set(host=configured_host, port=configured_port)
    api.identity[2:] = [actual_address, actual_port]
    response = api.client.get(PATH)
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    "field,value", [(0, "laicai_test_other"), (1, "other_role"), (2, "::1"), (3, 5432)]
)
def test_any_actual_identity_change_invalidates_cursor_without_exposing_identity(api, field, value):
    # No configured user means a legitimate role switch can be pinned rather
    # than mismatch; configured database must still match its actual database.
    api.engine.url = make_url("postgresql+psycopg://127.0.0.1:15432/laicai_test_alert_routes")
    api.rows[:] = [alert(number) for number in range(1, 4)]
    first = api.client.get(PATH, params={"limit": 1})
    assert first.status_code == 200, first.text
    api.identity[field] = value
    if field == 0:
        api.engine.url = api.engine.url.set(database=value)
    response = api.client.get(PATH, params={"limit": 1, "cursor": first.json()["next_cursor"]})
    fail(response, 400, "ALERTS_CURSOR_INVALID")
    assert str(value) not in response.text
    assert api.reader.call_count == 1


@pytest.mark.parametrize(
    "failure",
    [
        alerts.AlertsInvalid(),
        ValueError(PRIVATE),
        TypeError(PRIVATE),
        KeyError(PRIVATE),
        OperationalError("SELECT private_control", {}, RuntimeError(PRIVATE)),
    ],
)
def test_attention_source_failure_never_becomes_zero_or_partial_source_success(api, failure):
    api.attention_reader.side_effect = failure
    response = api.client.get(PATH)
    fail(response, 503, "ALERTS_STORAGE_UNAVAILABLE")
    assert "private_control" not in response.text and "counts" not in response.json()


def test_real_decision_attention_is_static_403_not_unverified_current_success(api):
    api.rows.clear()
    api.decision_rows[:] = [decision(scope="real")]
    fail(api.client.get(PATH), 403, "ALERTS_FIXTURE_ISOLATION_REQUIRED")


@pytest.mark.parametrize("changed", ["paused", "archived", "head", "context"])
def test_raw_item_unchanged_but_verified_control_change_rejects_old_cursor(api, changed):
    api.rows.clear()
    api.decision_rows[:] = [decision(20), decision(21)]
    original = api.attention_reader.side_effect
    first = api.client.get(PATH, params={"scope": "fixture", "limit": 1, "status": "all"})
    assert first.status_code == 200, first.text
    raw = deepcopy(api.decision_rows)

    def changed_attention(session, *, scope, checked_at, items):
        contexts = decision_contexts(items)
        owner = items[0].object_id
        current = contexts[owner]
        changes = (
            {"desired_state": "paused"}
            if changed == "paused"
            else {"archived": True}
            if changed == "archived"
            else {"account_revision": 4, "head_fact_id": "f" * 64}
            if changed == "head"
            else {"context_fingerprint": "e" * 64}
        )
        contexts[owner] = replace(current, **changes)
        return alert_attention.build_attention(
            items, scope=scope, checked_at=checked_at, contexts=contexts
        )

    api.attention_reader.side_effect = changed_attention
    fail(
        api.client.get(
            PATH,
            params={
                "scope": "fixture",
                "limit": 1,
                "status": "all",
                "cursor": first.json()["next_cursor"],
            },
        ),
        409,
        "ALERTS_CONTEXT_CHANGED",
    )
    assert api.decision_rows == raw
    api.attention_reader.side_effect = original


def test_paused_current_filter_cannot_erase_raw_historical_item_or_four_state_count(api):
    api.rows.clear()
    api.decision_rows[:] = [decision()]

    def paused(session, *, scope, checked_at, items):
        contexts = {
            owner: replace(context, desired_state="paused")
            for owner, context in decision_contexts(items).items()
        }
        return alert_attention.build_attention(
            items, scope=scope, checked_at=checked_at, contexts=contexts
        )

    api.attention_reader.side_effect = paused
    current = api.client.get(PATH, params={"scope": "fixture"}).json()
    assert (
        current["counts"]["active"] == 1
        and current["filtered_count"] == 0
        and current["items"] == []
    )
    assert current["attention"]["counts"] == {"active": 0, "waiting": 0, "historical_missed": 0}
    history = api.client.get(PATH, params={"scope": "fixture", "status": "all"}).json()
    assert history["counts"]["active"] == 1 and history["filtered_count"] == 1
    assert (
        history["items"][0]["state"] == "active"
        and history["items"][0]["source_status"] == "blocked"
    )
    assert history["attention"]["items"][0]["state"] is None
    assert history["attention"]["items"][0]["reason_code"] == "ACCOUNT_INACTIVE"


def test_tampered_cursor_cannot_backdate_private_head_clock_while_raw_items_are_older(api):
    api.rows[:] = [alert(number) for number in range(1, 4)]
    original = api.attention_reader.side_effect

    def recent_head(*args, **kwargs):
        return replace(original(*args, **kwargs), observed_at=(NOW - timedelta(seconds=1),))

    api.attention_reader.side_effect = recent_head
    first = api.client.get(PATH, params={"limit": 1})
    assert first.status_code == 200, first.text
    context = alert_pages.decode_cursor(
        first.json()["next_cursor"], scope="real", status="active", limit=1, now=NOW
    )
    value = alert_pages.encode_cursor(
        context.model_copy(update={"checked_at": NOW - timedelta(seconds=2)})
    )
    fail(api.client.get(PATH, params={"limit": 1, "cursor": value}), 400, "ALERTS_CURSOR_INVALID")


def test_expiring_cursor_at_snapshot_clock_is_rejected_before_readers_even_with_identity(
    api, monkeypatch
):
    from laicai.platform import alert_routes

    api.rows[:] = [alert(number) for number in range(1, 4)]
    first = api.client.get(PATH, params={"limit": 1})
    times = iter([NOW, NOW + timedelta(minutes=16)])
    monkeypatch.setattr(alert_routes, "datetime", SimpleNamespace(now=lambda tz: next(times)))
    fail(
        api.client.get(PATH, params={"limit": 1, "cursor": first.json()["next_cursor"]}),
        400,
        "ALERTS_CURSOR_INVALID",
    )
    assert api.reader.call_count == 1
