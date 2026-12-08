"""TEST-only source rows and bounded transport; no network or business data."""

import json
import subprocess
import zlib
from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta

import pytest

from laicai.market import opportunities_baostock as adapter
from laicai.market import opportunities_baostock_child as child
from laicai.market import opportunities_baostock_cli as cli
from laicai.market.opportunities_contract import canonical

NOW = datetime(2026, 12, 8, 2, tzinfo=UTC)
REVIEW = "a" * 64


def raw_fixture():
    """Invented source-shaped rows are exclusively TEST test cases, never product data."""
    start, end = date(2026, 4, 12), date(2026, 12, 22)
    dates = [start + timedelta(days=n) for n in range((end - start).days + 1)]
    calendar = [[str(d), "1" if d.weekday() < 5 else "0"] for d in dates]
    trading = [d for d in dates if d.weekday() < 5]
    past = [d for d in trading if adapter.close_at(d) <= NOW]
    as_of, first = str(past[-1]), str(past[-61])
    queries = []

    def add(operation, params, fields, rows):
        queries.append(
            {
                "operation": operation,
                "parameters": params,
                "fields": list(fields),
                "rows": rows,
                "started_at": NOW.isoformat(),
                "received_at": NOW.isoformat(),
                "error_code": "0",
            }
        )

    add("calendar", {"start_date": str(start), "end_date": str(end)}, adapter.CALENDAR, calendar)
    pool = [[as_of, f"sh.{600001 + i}", f"TEST synthetic {i}"] for i in range(50)]
    add("pool", {"date": as_of}, adapter.POOL, pool)
    add(
        "basic:" + pool[0][1],
        {"code": pool[0][1], "code_name": ""},
        adapter.BASIC,
        [[pool[0][1], pool[0][2], "2000-01-01", "", "1", "1"]],
    )
    add("status", {"day": as_of}, adapter.STATUS, [[code, "1", name] for _, code, name in pool])
    for i, (_, code, name) in enumerate(pool):
        if i > 0:
            add(
                "basic:" + code,
                {"code": code, "code_name": ""},
                adapter.BASIC,
                [[code, name, "2000-01-01", "", "1", "1"]],
            )
        params = {
            "code": code,
            "fields": ",".join(adapter.BARS),
            "start_date": first,
            "end_date": as_of,
            "frequency": "d",
            "adjustflag": "3",
        }
        rows = [
            [str(d), code, f"{100 + i / 10:.4f}", "30000000.0000", "3", "1", "0"]
            for i, d in enumerate(past[-61:])
        ]
        add("daily:" + code, params, adapter.BARS, rows)
    return {
        "contract": adapter.RAW,
        "source_id": adapter.SOURCE_ID,
        "started_at": NOW.isoformat(),
        "finished_at": NOW.isoformat(),
        "sdk_version": "0.9.4",
        "queries": queries,
    }


def test_full_pool_normalizes_original_risk_ipo_clocks_and_amount():
    raw = raw_fixture()
    value = adapter.normalize(raw, REVIEW, now=NOW)
    assert len(value["securities"]) == 50
    item = value["securities"][0]
    assert item["instrument_id"] == "STOCK:SH.600001"
    assert item["listed_at"] == "2000-01-01" and item["risk_warning"] is False
    assert item["suspended"] is False and item["status_as_of"] == "2026-12-07"
    assert item["bars"][-1]["amount"] == "30000000.0000"
    assert item["bars"][-1]["received_at"] == item["bars"][-1]["completed_at"]
    assert item["bars"][-1]["completed_at"] == "2026-12-08T02:00:00Z"
    assert value["calendar_source_ref"].startswith("baostock-collection:")
    assert value["universe_version"] == "members-2026-12-07"


@pytest.mark.parametrize(
    "days,allowed", [(0, True), (7, True), (14, True), (15, False), (-1, False)]
)
def test_actual_weekly_membership_date_bounded_without_relabelling(days, allowed):
    raw = raw_fixture()
    original = date(2026, 12, 7) - timedelta(days=days)
    for row in raw["queries"][1]["rows"]:
        row[0] = original.isoformat()
    if allowed:
        result = adapter.normalize(raw, REVIEW, now=NOW)
        assert result["universe_version"] == "members-" + original.isoformat()
        assert result["as_of"] == "2026-12-07"
    else:
        with pytest.raises(ValueError, match="POOL_INVALID"):
            adapter.normalize(raw, REVIEW, now=NOW)


def test_mixed_membership_dates_rejected():
    raw = raw_fixture()
    raw["queries"][1]["rows"][0][0] = "2026-11-30"
    with pytest.raises(ValueError, match="POOL_INVALID"):
        adapter.normalize(raw, REVIEW, now=NOW)


@pytest.mark.parametrize(
    "mode",
    [
        "ipo",
        "calendar-gap",
        "calendar-flag",
        "pool-date",
        "pool-size",
        "type",
        "name",
        "future",
        "duplicate",
        "symbol",
        "adjust",
        "float",
    ],
)
def test_invalid_or_missing_source_identity_never_fabricated(mode):
    raw = raw_fixture()
    queries = raw["queries"]
    if mode == "ipo":
        queries[2]["rows"][0][2] = ""
    elif mode == "calendar-gap":
        queries[0]["rows"].pop(0)
    elif mode == "calendar-flag":
        queries[0]["rows"][0][1] = "2"
    elif mode == "pool-date":
        queries[1]["rows"][0][0] = "2020-01-01"
    elif mode == "pool-size":
        queries[1]["rows"].pop()
    elif mode == "type":
        queries[2]["rows"][0][4] = "5"
    elif mode == "name":
        queries[2]["rows"][0][1] = "different source identity"
    elif mode == "future":
        queries[-1]["received_at"] = (NOW + timedelta(microseconds=1)).isoformat()
    elif mode == "duplicate":
        queries[2]["rows"].append(queries[2]["rows"][0])
    elif mode == "symbol":
        queries[4]["rows"][0][1] = "sh.600999"
    elif mode == "adjust":
        queries[4]["rows"][0][4] = "2"
    else:
        queries[4]["rows"][0][2] = 100.0
    with pytest.raises(ValueError):
        adapter.normalize(raw, REVIEW, now=NOW)


@pytest.mark.parametrize(
    "mode", ["missing-st", "missing-daily", "risk-conflict", "suspension-conflict"]
)
def test_missing_risk_is_unknown_instead_of_false(mode):
    raw = raw_fixture()
    if mode == "missing-st":
        raw["queries"][4]["rows"][-1][-1] = ""
    elif mode == "missing-daily":
        raw["queries"][4]["rows"].pop()
    elif mode == "risk-conflict":
        for query, index in ((1, 2), (2, 1), (3, 2)):
            raw["queries"][query]["rows"][0][index] = "ST TEST synthetic"
    else:
        raw["queries"][3]["rows"][0][1] = "0"
    item = adapter.normalize(raw, REVIEW, now=NOW)["securities"][0]
    assert (
        item["risk_warning"] is None if mode != "suspension-conflict" else item["suspended"] is None
    )


def test_suspension_st_and_zero_amount_preserved():
    raw = raw_fixture()
    raw["queries"][3]["rows"][0][1] = "0"
    raw["queries"][4]["rows"][-1][-2:] = ["0", "1"]
    raw["queries"][4]["rows"][-1][3] = "0.0000"
    item = adapter.normalize(raw, REVIEW, now=NOW)["securities"][0]
    assert item["risk_warning"] is True and item["suspended"] is True
    assert item["bars"][-1]["amount"] == "0.0000"


def test_afternoon_publication_gap_fails_closed():
    raw = raw_fixture()
    at = datetime(2026, 12, 8, 8, tzinfo=UTC)  # Actual 16:00 Shanghai, not yet documented17:30.
    raw["started_at"] = raw["finished_at"] = at.isoformat()
    for query in raw["queries"]:
        query["started_at"] = query["received_at"] = at.isoformat()
    with pytest.raises(ValueError, match="PUBLICATION_PENDING"):
        adapter.normalize(raw, REVIEW, now=at)


def test_clock_cutoff_never_renewed_by_offline_normalize():
    raw = raw_fixture()
    value = adapter.normalize(raw, REVIEW, now=NOW + timedelta(days=1))
    assert value["cutoff"] == "2026-12-08T02:00:00Z"
    later = deepcopy(raw)
    later["finished_at"] = datetime(2026, 12, 8, 7, tzinfo=UTC).isoformat()
    with pytest.raises(ValueError, match="PUBLICATION_PENDING"):
        adapter.normalize(later, REVIEW, now=datetime(2026, 12, 8, 7, tzinfo=UTC))


def test_bounded_decompression_and_eof():
    assert child.bounded_decompress(zlib.compress(b"valid")) == b"valid"
    with pytest.raises(ValueError):
        child.bounded_decompress(zlib.compress(b"x" * (child.FRAME_CAP + 1)))
    with pytest.raises(ValueError):
        child.bounded_decompress(zlib.compress(b"valid") + b"extra")


def test_collect_real_child_shape_but_fake_process_no_network(tmp_path, monkeypatch):
    output = tmp_path / "new-owned-output"

    class Process:
        returncode = 0

        def __init__(self, command, **kwargs):
            assert "-I" in command and "-S" in command
            assert kwargs["stdin"] == subprocess.DEVNULL
            assert not any(k.upper().startswith(("PG", "HTTP_PROXY")) for k in kwargs["env"])
            (output / "raw.json").write_text(canonical(raw_fixture()), encoding="utf-8")

        def wait(self, timeout=None):
            return self.returncode

        def poll(self):
            return self.returncode

    monkeypatch.setattr(adapter.subprocess, "Popen", Process)
    monkeypatch.setattr(adapter, "_network_lock", nullcontext)
    monkeypatch.setattr(adapter, "utc_now", lambda: NOW)
    result = adapter.collect(output, REVIEW)
    assert result["status"] == "collected"
    assert (
        json.loads((output / "manifest.json").read_bytes())["source_permission_verified"] is False
    )
    with pytest.raises(FileExistsError):
        adapter.collect(output, REVIEW)


def test_child_failure_has_no_snapshot_or_store_mutation(tmp_path, monkeypatch):
    class Failed:
        returncode = 2

        def __init__(self, *args, **kwargs):
            pass

        def wait(self, timeout=None):
            return 2

        def poll(self):
            return 2

    monkeypatch.setattr(adapter.subprocess, "Popen", Failed)
    monkeypatch.setattr(adapter, "_network_lock", nullcontext)
    output = tmp_path / "new-failure"
    result = adapter.collect(output, REVIEW, now=NOW)
    assert result["status"] == "unavailable" and result["snapshot_path"] is None
    assert not (output / "snapshot.json").exists()
    assert not (output / "opportunities.sqlite3").exists()


def test_collect_cli_default_inert_and_no_api(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        cli, "collect", lambda *args, **kwargs: pytest.fail("default must not collect")
    )
    output = tmp_path / "never-created"
    assert cli.main(["--output", str(output), "--review-id", REVIEW]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "inert"
    assert not output.exists()


def test_child_requests_only_fifty_real_identity_shapes_with_original_rate(tmp_path, monkeypatch):
    from baostock.common import context

    raw = raw_fixture()
    originals = {x["operation"]: x for x in raw["queries"]}
    operations, sleeps = [], []

    class Result:
        error_code = "0"

        def __init__(self, name):
            operations.append(name)
            self.value, self.index = originals[name], -1
            self.fields = self.value["fields"]

        def next(self):
            self.index += 1
            return self.index < len(self.value["rows"])

        def get_row_data(self):
            return self.value["rows"][self.index]

    class SDK:
        def login(self, **kwargs):
            assert kwargs == {"user_id": "anonymous", "password": "123456"}
            return type("Login", (), {"error_code": "0"})()

        def query_trade_dates(self, **kwargs):
            return Result("calendar")

        def query_sz50_stocks(self, **kwargs):
            return Result("pool")

        def query_all_stock(self, **kwargs):
            return Result("status")

        def query_stock_basic(self, **kwargs):
            assert kwargs["code"].startswith("sh.")
            return Result("basic:" + kwargs["code"])

        def query_history_k_data_plus(self, **kwargs):
            assert kwargs["adjustflag"] == "3" and kwargs["frequency"] == "d"
            return Result("daily:" + kwargs["code"])

    monkeypatch.setattr(child, "install_transport", lambda *args: None)
    monkeypatch.setattr(child.time, "sleep", sleeps.append)
    monkeypatch.setattr(child.importlib.metadata, "version", lambda _: "0.9.4")
    monkeypatch.setattr(context, "default_socket", None, raising=False)
    child.collect(SDK(), tmp_path, {"requested_at": NOW.isoformat()})
    assert len(operations) == 103 and sleeps == [1] * 103
    assert len([x for x in operations if x.startswith("basic:")]) == 50
    assert len([x for x in operations if x.startswith("daily:")]) == 50
    assert (tmp_path / "raw.json").is_file()
