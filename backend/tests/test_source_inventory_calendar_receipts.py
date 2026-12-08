"""Public inventory receipt projections using synthetic SDK frames; no source/PG IO."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError
from test_calendar_receipt_store import calendar_row, capture, receipt_row
from test_source_inventory import NOW, projection_receipts, read
from test_source_inventory import endpoint as endpoint
from test_source_inventory import rows as rows

from laicai.execution import source_inventory as inventory
from laicai.market.collection import calendar_for_capture


class Result:
    def __init__(self, value):
        self.value = value

    def mappings(self):
        return self

    def one_or_none(self):
        return self.value


@pytest.fixture
def paired(endpoint, monkeypatch):
    value = capture(received_at=NOW - timedelta(days=1))
    calendar = calendar_for_capture(value)
    raw_calendar = calendar_row(calendar)
    receipt = receipt_row(value, registered_at=NOW - timedelta(hours=1))
    endpoint.calendar = calendar
    endpoint.stored = SimpleNamespace(**deepcopy(raw_calendar))
    endpoint.snapshot.calendar_id = raw_calendar["id"]
    endpoint.receipt_rows = [deepcopy(receipt)]
    endpoint.raw_calendar = deepcopy(raw_calendar)
    endpoint.capture = value
    endpoint.original_receipt = receipt
    endpoint.receipt_queries = []
    original = endpoint.session

    class ReceiptSession:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            if getattr(endpoint, "session_exit_failure", None) is not None:
                raise endpoint.session_exit_failure
            return False

        def begin(self):
            return nullcontext(self)

        @property
        def no_autoflush(self):
            return nullcontext(self)

        def get(self, *args):
            return original.get(*args)

        def scalar(self, *args):
            return original.scalar(*args)

        def execute(self, query):
            sql = str(query.compile(dialect=postgresql.dialect()))
            if sql.startswith("SELECT market_calendar_collection_receipts."):
                endpoint.statements.append(sql)
                endpoint.receipt_queries.append(query)
                if getattr(endpoint, "receipt_query_failure", None) is not None:
                    raise endpoint.receipt_query_failure
                parameters = query.compile().params
                identity = parameters["calendar_snapshot_id_1"]
                rows = [
                    row for row in endpoint.receipt_rows if row["calendar_snapshot_id"] == identity
                ]
                rows.sort(key=lambda row: (row["registered_at"], row["id"]), reverse=True)
                if hasattr(endpoint, "forced_receipt_row"):
                    return Result(deepcopy(endpoint.forced_receipt_row))
                return Result(deepcopy(rows[0]) if rows else None)
            if sql.startswith("SELECT calendar_snapshots."):
                endpoint.statements.append(sql)
                assert query.compile().params["id_1"] == endpoint.snapshot.calendar_id
                return Result(deepcopy(endpoint.raw_calendar))
            return original.execute(query)

    endpoint.session = ReceiptSession()
    projection_receipts(endpoint, monkeypatch)
    return endpoint


def calendar_item(response):
    assert response.status_code == 200, response.text
    return next(row for row in response.json()["items"] if row["category"] == "calendar")


def test_valid_actual_stored_capture_projects_summary_and_late_registration(paired):
    response = read(paired)
    item = calendar_item(response)
    assert response.json()["contract"] == "simulation-source-inventory/v2"
    assert item["record_status"] == "present" and item["record_count"] == 242
    assert item["received_at"] == item["as_of"] == inventory.stamp(paired.capture.received_at)
    summary = item["collection_receipt"]
    assert summary["id"] == paired.original_receipt["id"]
    assert summary["calendar_snapshot_id"] == item["evidence_id"] == paired.snapshot.calendar_id
    assert summary["registered_at"] == inventory.stamp(paired.original_receipt["registered_at"])
    assert paired.original_receipt["registered_at"] > paired.snapshot.cutoff
    assert summary["stdout_bytes"] == len(paired.capture.stdout)
    assert summary["stdout_sha256"] == paired.original_receipt["payload"]["stdout_sha256"]
    assert summary["metadata_sha256"] == paired.original_receipt["payload"]["metadata_sha256"]
    assert summary["evidence_level"] == "sdk_decoded_stdout_json"
    assert {"OPEN_TIMES_NOT_CAPTURED", "SIMULATION_USE_NOT_APPROVED"} <= set(item["blockers"])
    assert response.json()["simulation_enabled"] is response.json()["formal_data_ready"] is False
    assert "stdout_base64" not in response.text and "TEST: calendar capture" not in response.text


def test_checked_at_is_sampled_once_after_health_and_first_snapshot_read(endpoint, monkeypatch):
    order = []
    monkeypatch.setattr(inventory, "utc_now", lambda: order.append("clock") or NOW)
    endpoint.health.side_effect = lambda *_: (
        order.append("health") or SimpleNamespace(status="ready")
    )
    endpoint.load_view.side_effect = lambda *_: order.append("view") or None
    assert read(endpoint).status_code == 200
    assert order == ["health", "view", "clock"]


def test_absent_receipt_retains_valid_calendar_and_independent_market(paired):
    paired.receipt_rows = []
    body = read(paired).json()
    market, calendar = body["items"][:2]
    assert market["record_status"] == calendar["record_status"] == "present"
    assert calendar["record_count"] == 242 and calendar["as_of"] is not None
    assert calendar["collection_receipt"] is calendar["received_at"] is None
    assert "CALENDAR_COLLECTION_RECEIPT_MISSING" in calendar["blockers"]
    assert "CALENDAR_COLLECTION_RECEIPT_INVALID" not in calendar["blockers"]


def test_other_calendar_same_year_cannot_supply_missing_exact_receipt(paired):
    paired.receipt_rows[0]["calendar_snapshot_id"] = "f" * 64
    item = calendar_item(read(paired))
    assert item["record_status"] == "present" and item["collection_receipt"] is None
    assert "CALENDAR_COLLECTION_RECEIPT_MISSING" in item["blockers"]


def test_receipt_query_is_exact_pair_latest_order_with_no_clock_filter_or_lock(paired):
    calendar_item(read(paired))
    assert len(paired.receipt_queries) == 1
    query = paired.receipt_queries[0]
    sql = str(query.compile(dialect=postgresql.dialect()))
    parameters = query.compile().params
    assert parameters["calendar_snapshot_id_1"] == paired.snapshot.calendar_id
    assert query._limit_clause.value == 1
    assert "ORDER BY market_calendar_collection_receipts.registered_at DESC, " in sql
    assert "market_calendar_collection_receipts.id DESC" in sql
    where = sql.split("WHERE", 1)[1].split("ORDER BY", 1)[0]
    assert "registered_at" not in where and "received_at" not in where
    assert "FOR UPDATE" not in sql and all(
        not statement.startswith(("INSERT", "UPDATE", "DELETE", "ALTER", "TRUNCATE"))
        for statement in paired.statements
    )
    assert paired.statements[0] == ("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")


@pytest.mark.parametrize("tie", [False, True])
def test_bad_newest_does_not_revive_older_valid_receipt_or_erase_market(paired, tie):
    newest = deepcopy(paired.original_receipt)
    newest["id"] = "f" * 64
    if not tie:
        newest["registered_at"] += timedelta(microseconds=1)
    newest["payload"]["stdout_sha256"] = "e" * 64
    paired.receipt_rows.append(newest)
    response = read(paired)
    market, calendar = response.json()["items"][:2]
    assert market["record_status"] == calendar["record_status"] == "present"
    assert calendar["record_count"] == 242
    assert calendar["collection_receipt"] is calendar["received_at"] is None
    assert "CALENDAR_COLLECTION_RECEIPT_INVALID" in calendar["blockers"]
    assert "CALENDAR_COLLECTION_RECEIPT_MISSING" not in calendar["blockers"]
    assert response.json()["formal_data_ready"] is response.json()["simulation_enabled"] is False


def test_future_latest_registration_is_invalid_not_filtered_back_to_older(paired):
    newest = deepcopy(paired.original_receipt)
    newest["registered_at"] = NOW + timedelta(microseconds=1)
    paired.receipt_rows.append(newest)
    item = calendar_item(read(paired))
    assert item["collection_receipt"] is item["received_at"] is None
    assert "CALENDAR_COLLECTION_RECEIPT_INVALID" in item["blockers"]


@pytest.mark.parametrize(
    "change",
    [
        "receipt_id",
        "stdout_hash",
        "stdout_base64",
        "stdout_size",
        "metadata_hash",
        "payload_extra",
        "naive_registration",
        "registration_before_receipt",
        "raw_calendar",
        "missing_raw_calendar",
        "foreign_detached_receipt",
    ],
)
def test_complete_original_admission_rejects_corrupt_auxiliary_receipt(paired, change):
    row = paired.receipt_rows[0]
    if change == "receipt_id":
        row["id"] = "e" * 64
    elif change == "stdout_hash":
        row["payload"]["stdout_sha256"] = "e" * 64
    elif change == "stdout_base64":
        row["payload"]["stdout_base64"] = "PRIVATE_UNTRUSTED_CAPTURE"
    elif change == "stdout_size":
        row["payload"]["stdout_bytes"] = True
    elif change == "metadata_hash":
        row["payload"]["metadata_sha256"] = "e" * 64
    elif change == "payload_extra":
        row["payload"]["private_secret"] = "PRIVATE_UNTRUSTED_CAPTURE"
    elif change == "naive_registration":
        row["registered_at"] = row["registered_at"].replace(tzinfo=None)
    elif change == "registration_before_receipt":
        row["registered_at"] = paired.capture.received_at - timedelta(microseconds=1)
    elif change == "raw_calendar":
        paired.raw_calendar["sessions"][0]["close_at"] = "2026-01-05T08:00:00Z"
    elif change == "missing_raw_calendar":
        paired.raw_calendar = None
    else:
        paired.forced_receipt_row = deepcopy(row)
        paired.forced_receipt_row["calendar_snapshot_id"] = "f" * 64
    response = read(paired)
    item = calendar_item(response)
    assert item["record_status"] == "present" and item["record_count"] == 242
    assert item["collection_receipt"] is item["received_at"] is None
    assert "CALENDAR_COLLECTION_RECEIPT_INVALID" in item["blockers"]
    assert "PRIVATE_UNTRUSTED_CAPTURE" not in response.text
    assert response.json()["items"][0]["record_status"] == "present"


def test_summary_closed_fields_and_other_categories_never_inherit_calendar_receipt(paired):
    response = read(paired)
    calendar = calendar_item(response)
    assert set(calendar["collection_receipt"]) == {
        "id",
        "calendar_snapshot_id",
        "request_start",
        "request_end",
        "request_started_at",
        "received_at",
        "registered_at",
        "stdout_bytes",
        "stdout_sha256",
        "metadata_sha256",
        "evidence_level",
    }
    assert all(
        item["collection_receipt"] is None
        for item in response.json()["items"]
        if item["category"] != "calendar"
    )
    for private in ["stdout_base64", '"payload"', "code_name", "database_identity", "approvals"]:
        assert private not in response.text


def test_visible_registration_after_old_health_clock_passes_new_single_snapshot_clock(
    paired, monkeypatch
):
    times = [NOW - timedelta(seconds=1)]
    calls = []
    paired.receipt_rows[0]["registered_at"] = NOW - timedelta(microseconds=1)

    def clock():
        calls.append(times[0])
        return times[0]

    def view(*_):
        times[0] = NOW
        return paired.view

    monkeypatch.setattr(inventory, "utc_now", clock)
    paired.load_view.side_effect = view
    response = read(paired)
    assert response.json()["checked_at"] == inventory.stamp(NOW)
    assert calls == [NOW]
    assert calendar_item(response)["collection_receipt"] is not None


@pytest.mark.parametrize("stage", ["query", "session_exit"])
def test_storage_or_cleanup_failure_cannot_return_successful_receipt(paired, stage):
    error = OperationalError("SELECT PRIVATE_UNTRUSTED_CAPTURE", {}, Exception("private"))
    if stage == "query":
        paired.receipt_query_failure = error
    else:
        paired.session_exit_failure = error
    response = read(paired)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "SOURCE_INVENTORY_STORAGE_UNAVAILABLE"
    assert "PRIVATE_UNTRUSTED_CAPTURE" not in response.text
