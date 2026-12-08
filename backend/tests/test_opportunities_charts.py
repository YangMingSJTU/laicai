"""Owned synthetic chart reads; no source, PG, production store or display grant."""

import hashlib
from copy import deepcopy
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_opportunities import DOCUMENT, NOW, review, source

from laicai.market import opportunities_charts as charts
from laicai.market import opportunities_service as service
from laicai.market import opportunities_store as store
from laicai.market.opportunities_contract import InputSnapshot, canonical, digest
from laicai.market.opportunities_routes import router
from laicai.platform.config import Settings


@pytest.fixture
def chart_store(tmp_path):
    root = tmp_path / "owned-TEST-charts"
    store.initialize(root, test=True)
    permission = review(public=True)
    service.register_review(
        root, permission, {"test.txt": DOCUMENT}, operator_approved=True, now=NOW
    )
    raw = source(count=8, permission=permission)
    receipt = service.import_snapshot(
        root, canonical(raw).encode(), request_id=str(uuid4()), now=NOW
    )
    return root, receipt["analysis_id"], raw


def test_complete_five_candidate_history_is_read_only_even_after_expiry(chart_store, monkeypatch):
    root, identity, original = chart_store
    target = store.path(root)
    before = hashlib.sha256(target.read_bytes()).hexdigest()
    connect, connections = store.connect, []

    def readonly(actual, *, write=False):
        assert actual == root and write is False
        connection = connect(actual, write=write)
        assert connection.execute("PRAGMA query_only").fetchone()[0] == 1
        connections.append(actual)
        return connection

    monkeypatch.setattr(store, "connect", readonly)
    for clock in (NOW, NOW + timedelta(days=10)):
        value = charts.read_charts(root, identity, now=clock)
        assert value["analysis_id"] == identity
        assert value["input_hash"] == digest(
            InputSnapshot.model_validate(original).model_dump(mode="json")
        )
        assert value["as_of"] == original["as_of"]
        assert value["input_cutoff"] == original["cutoff"].replace("+00:00", "Z")
        assert value["public_eligible"] is False
        assert len(value["items"]) == 5
        for index, item in enumerate(value["items"]):
            assert item["instrument_id"] == f"TEST:SH.{600001 + index}"
            assert item["ma20"] == "105.05" and item["ma60"] == "103.05"
            assert item["reference_close"] == "106"
            assert len(item["bars"]) == 61
            assert [bar["ma20"] for bar in item["bars"][:19]] == [None] * 19
            assert item["bars"][19]["ma20"] == "100.95"
            assert sum(bar["ma20"] is not None for bar in item["bars"]) == 42
            for projected, raw in zip(
                item["bars"], original["securities"][index]["bars"], strict=True
            ):
                assert all(
                    projected[key] == raw[key] for key in ("trading_date", "close", "amount")
                )
    assert len(connections) == 2
    assert hashlib.sha256(target.read_bytes()).hexdigest() == before


def test_public_switch_is_independent_and_cannot_publish_test_data(chart_store):
    root, identity, _ = chart_store
    with pytest.raises(charts.Unavailable) as caught:
        charts.read_charts(root, identity, public=True, now=NOW)
    assert (caught.value.status, caught.value.code) == (403, "OPPORTUNITIES_CHART_PUBLIC_DISABLED")
    with pytest.raises(charts.Unavailable) as caught:
        charts.read_charts(root, identity, public=True, public_history=True, now=NOW)
    assert (caught.value.status, caught.value.code) == (
        403,
        "OPPORTUNITIES_CHART_SOURCE_RESTRICTED",
    )


@pytest.mark.parametrize("decision", ["denied", "unverified"])
def test_new_effective_source_restriction_withdraws_original_history(chart_store, decision):
    root, identity, _ = chart_store
    later = NOW + timedelta(minutes=1)
    permission = review(decision=decision, at=later)
    service.register_review(root, permission, {"test.txt": DOCUMENT}, now=later)
    with pytest.raises(charts.Unavailable) as caught:
        charts.read_charts(root, identity, now=later)
    assert caught.value.code == "OPPORTUNITIES_CHART_SOURCE_RESTRICTED"


def test_future_or_missing_original_rejected(chart_store):
    root, identity, _ = chart_store
    with pytest.raises(ValueError):
        charts.read_charts(root, identity, now=NOW - timedelta(seconds=1))
    with pytest.raises(charts.Unavailable) as caught:
        charts.read_charts(root, "f" * 64, now=NOW)
    assert caught.value.status == 404
    with pytest.raises(charts.Unavailable) as caught:
        charts.read_charts(None, identity, now=NOW)
    assert caught.value.status == 404


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: value.update(secret="private"),
        lambda value: value.update(input_cutoff="2099-01-01T00:00:00Z"),
        lambda value: value["items"].append(deepcopy(value["items"][0])),
        lambda value: value["items"][0].update(candidate_id="a" * 64),
        lambda value: value["items"][0].update(reference_close="0"),
        lambda value: value["items"][0].update(ma60="105"),
        lambda value: value["items"][0]["bars"].pop(),
        lambda value: value["items"][0]["bars"][0].update(ma20="1"),
        lambda value: value["items"][0]["bars"][19].update(ma20=None),
        lambda value: value["items"][0]["bars"][20].update(ma20="100.1"),
        lambda value: value["items"][0]["bars"][1].update(
            trading_date=value["items"][0]["bars"][0]["trading_date"]
        ),
        lambda value: value["items"][0]["bars"][-1].update(trading_date="2099-01-01"),
        lambda value: value["items"][0]["bars"][0].update(amount="-1"),
    ],
)
def test_chart_contract_rejects_bad_boundaries(chart_store, mutate):
    root, identity, _ = chart_store
    value = charts.read_charts(root, identity, now=NOW)
    mutate(value)
    with pytest.raises(ValueError):
        charts.Charts.model_validate(value)


def test_decimal_mean_retains_half_up_eight_digit_semantics():
    assert charts.moving_average(["1"] * 19 + ["1.0000001"]) == "1.00000001"
    assert charts.moving_average(["1"] * 19 + ["1.00000009"]) == "1"


def test_route_is_fixed_read_only_and_closed_errors(chart_store):
    root, identity, _ = chart_store
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.state.opportunities_root = root
    app.state.opportunities_public = False
    with TestClient(app) as client:
        endpoint = f"/api/v1/opportunities/{identity}/charts"
        response = client.get(endpoint)
        assert response.status_code == 200
        assert response.json()["analysis_id"] == identity
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert client.get(endpoint + "?root=private").status_code == 422
        assert client.post(endpoint).status_code == 405
        invalid = client.get("/api/v1/opportunities/invalid/charts")
        assert invalid.status_code == 422
        assert invalid.json() == {"detail": {"code": "OPPORTUNITIES_CHART_ID_INVALID"}}
        app.state.opportunities_public = True
        response = client.get(endpoint)
        assert response.status_code == 403
        assert response.json() == {"detail": {"code": "OPPORTUNITIES_CHART_PUBLIC_DISABLED"}}
        app.state.opportunities_charts_public = True
        response = client.get(endpoint)
        assert response.status_code == 403
        assert response.json() == {"detail": {"code": "OPPORTUNITIES_CHART_SOURCE_RESTRICTED"}}


def test_startup_freezes_explicit_chart_switch_without_model_or_database(tmp_path, monkeypatch):
    from test_opportunities_app_wiring import app_for, forbid_store_writes

    app, config = app_for(
        monkeypatch,
        opportunities_root=tmp_path / "TEST-unprovisioned-charts",
        opportunities_charts_public=True,
    )
    forbid_store_writes(monkeypatch)
    config.opportunities_charts_public = False
    assert app.state.opportunities_charts_public is True
    assert Settings(database_url=None).opportunities_charts_public is False
    with pytest.raises(ValueError):
        Settings(database_url=None, opportunities_charts_public=True)
    with TestClient(app) as client:
        response = client.get("/api/v1/opportunities/" + "a" * 64 + "/charts")
        assert response.status_code == 503
        assert response.json() == {"detail": {"code": "OPPORTUNITIES_CHART_UNAVAILABLE"}}
        assert "TEST-unprovisioned" not in response.text


def test_controlled_host_enables_charts_only_after_explicit_binding_admission(
    tmp_path, monkeypatch
):
    from laicai.market import monitor_runtime_host as host
    from laicai.market import opportunities_runtime

    checks = []
    bound = {"root": str(tmp_path / "TEST-bound-store"), "config_sha256": "f" * 64}
    document = {
        "static_dir": str(tmp_path / "TEST-static"),
        "public_origin": "https://yangmingsjtu.github.io",
    }
    monkeypatch.setenv("LAICAI_OPPORTUNITIES_CHARTS_PUBLIC", "true")
    monkeypatch.setenv("LAICAI_OPPORTUNITIES_ROOT", str(tmp_path / "TEST-ambient-wrong-store"))
    monkeypatch.setattr(
        opportunities_runtime,
        "load_configuration",
        lambda root, seal: checks.append((root, seal)),
    )
    raw = "postgresql+psycopg://test:test@127.0.0.1:65432/test_charts"
    local, public = host.safe_settings(raw, {}, document)
    assert local.opportunities_charts_public is False and local.opportunities_root is None
    assert checks == []
    local, public = host.safe_settings(raw, {}, {**document, "opportunities": bound})
    assert checks == [(bound["root"], bound["config_sha256"])]
    assert local.opportunities_charts_public is True
    assert str(local.opportunities_root) == bound["root"]
    assert local.opportunities_runtime_sha256 == bound["config_sha256"]
    assert public.database_url is None and public.intraday_source_url is None

    def rejected(*_):
        raise ValueError("TEST binding changed")

    monkeypatch.setattr(opportunities_runtime, "load_configuration", rejected)
    with pytest.raises(ValueError):
        host.safe_settings(raw, {}, {**document, "opportunities": bound})
    with pytest.raises(ValueError):
        host.safe_settings(raw, {}, {**document, "opportunities": {**bound, "unexpected": True}})
