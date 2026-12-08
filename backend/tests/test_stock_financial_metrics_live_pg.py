"""Opt-in live chain plus resource-free admission regressions."""

import json
import os
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
import stock_financial_metrics_live_pg as support
from process_database_support import isolated_process_database
from test_stock_profiles_pg import FLAGS, _admin_settings
from test_task_source_capture_pg import _safe_pg

from laicai.platform.database import create_database_engine


@pytest.mark.integration
@pytest.mark.skipif(
    any(os.environ.get(flag) != "1" for flag in (*FLAGS, support.FLAG)),
    reason="Explicit new-owned stock financial source/API isolation opt-ins required",
)
def test_normal_stock_financial_metrics_v3_api_and_four_width_ui(record_property):
    output = support.ROOT / "artifacts" / ("stock-financial-metrics-normal-" + uuid4().hex)
    support.api.control._private(output, create=True)
    record_property("artifact_directory", str(output))
    receipt = {"contract": support.CONTRACT, "status": "unknown", "started_at": support.now()}
    primary = None
    with_browser = os.environ.get(support.BROWSER_FLAG) == "1"
    try:
        with (
            _safe_pg(),
            isolated_process_database(
                _admin_settings(), preserve_on_error_codes=frozenset({support.UNKNOWN})
            ) as lease,
        ):
            engine = None
            try:
                engine = create_database_engine(lease.settings)
                identity = support.api.identity(engine)
                support.validate_identity(identity)
                assert identity["database"] == lease.name and identity["owner"] == "laicai"
                record_property("owned_test_identity", json.dumps(identity, sort_keys=True))
                owned = SimpleNamespace(engine=engine, settings=lease.settings, identity=identity)
                deadline = time.monotonic() + 200
                if support.DEADLINE_ENV in os.environ:
                    shared = datetime.fromisoformat(os.environ[support.DEADLINE_ENV])
                    assert shared.utcoffset() == timedelta(0)
                    remaining = (shared - datetime.now(UTC)).total_seconds()
                    assert remaining >= 150
                    deadline = min(deadline, time.monotonic() + remaining - 5)
                support.exercise(owned, output, receipt, deadline, with_browser=with_browser)
                receipt.update(
                    status="passed" if with_browser else "backend_verified",
                    finished_at=support.now(),
                )
                support.save(output, "receipt-before-cleanup.json", receipt)
                support.revalidate(output, receipt_name="receipt-before-cleanup.json")
            except BaseException as error:
                primary = error
            try:
                if engine is not None:
                    support.api.control.dispose_checked(engine)
            except BaseException as error:
                primary = (
                    BaseExceptionGroup("Case and engine cleanup", [primary, error])
                    if primary
                    else error
                )
            if primary is not None:
                receipt.update(
                    status="unknown", reason_code=support.UNKNOWN, finished_at=support.now()
                )
                frames, cursor = [], primary.__traceback__
                while cursor is not None and len(frames) < 64:
                    path = support.Path(cursor.tb_frame.f_code.co_filename).resolve()
                    frames.append(
                        {
                            "file": path.relative_to(support.ROOT).as_posix()
                            if path.is_relative_to(support.ROOT)
                            else "external",
                            "line": cursor.tb_lineno,
                        }
                    )
                    cursor = cursor.tb_next
                receipt["failure_frames"] = frames
                support.save(output, "receipt.json", receipt)
                raise support.Unconfirmed() from primary
    except BaseException as error:
        if not (output / "receipt.json").exists():
            receipt.update(status="unknown", reason_code=support.UNKNOWN, finished_at=support.now())
            support.save(output, "receipt.json", receipt)
        if isinstance(error, support.Unconfirmed):
            raise
        raise support.Unconfirmed() from error
    receipt.update(cleanup_confirmed=True, finished_at=support.now())
    support.save(output, "receipt.json", receipt)
    support.revalidate(output)
    record_property("owned_database_cleanup_confirmed", True)
    for claim in (*support.CLAIMS, *((support.BROWSER_CLAIM,) if with_browser else ())):
        record_property(claim, True)


def test_predecessor_is_explicitly_synthetic_v2_with_future_old_schedule():
    clock = datetime(2026, 10, 25, 9, tzinfo=UTC)
    batch, metadata = support.predecessor_input(clock)
    record = support.old_refresh.decode_record(metadata)
    assert batch.contract == "stock-profile/v2"
    assert batch.received_at == clock - timedelta(minutes=5)
    assert record.next_attempt == record.success + timedelta(hours=12) > clock
    assert record.receipt_id == support.previous.receipt_id(batch)
    assert all(
        record.attempt <= getattr(getattr(batch, section), name).received_at <= record.success
        for section, name in support.EVIDENCE_PATHS
    )


@pytest.mark.parametrize("status", ["busy", "not_due", "failed", "unconfirmed"])
def test_exit_zero_is_not_source_collection_success(status):
    with pytest.raises(AssertionError):
        support.validate_cli({"status": status})


def test_json_native_fingerprint_preserves_exact_uint64_in_nested_tuples():
    value = {"sequence": (("max", 9_223_372_036_854_775_807, False),)}
    assert support.json_native(value) == {"sequence": [["max", 9_223_372_036_854_775_807, False]]}


@pytest.mark.parametrize("value", [0.1, float("nan"), datetime(2026, 10, 25, tzinfo=UTC)])
def test_fingerprint_boundary_never_coerces_float_or_clock_values(value):
    with pytest.raises(AssertionError):
        support.json_native({"nested": (value,)})


def saved_rows(batch, ordinal):
    module = support.previous if batch.contract == "stock-profile/v2" else support.current
    common = {
        "instrument_id": "XSHG:600519",
        "received_at": batch.received_at.isoformat(),
        "payload": batch.model_dump(mode="json"),
    }
    snapshot_id = module.semantic_digest(batch)
    return {
        "stock_profile_snapshots": [json.dumps({**common, "id": snapshot_id})],
        "stock_profile_receipts": [
            json.dumps(
                {
                    **common,
                    "id": module.receipt_id(batch),
                    "snapshot_id": snapshot_id,
                    "ordinal": ordinal,
                }
            )
        ],
    }


def test_saved_sql_text_binds_full_current_metrics_and_ordinal():
    from stock_profile_v3_test_support import batch

    value = batch()
    support.stored_batch(saved_rows(value, 2), value, ordinal=2)


@pytest.mark.parametrize("wrong", ["ordinal", "unit", "metric", "extra"])
def test_saved_sql_row_cannot_disagree_with_cli_batch(wrong):
    from stock_profile_v3_test_support import batch

    value = batch()
    rows_value = saved_rows(value, 2)
    row = json.loads(rows_value["stock_profile_receipts"][0])
    if wrong == "ordinal":
        row["ordinal"] = 1
    elif wrong == "unit":
        row["payload"]["financials"]["roe_average_unit"] = "percent"
    elif wrong == "metric":
        row["payload"]["financials"]["eps_ttm"]["value"] = "0"
    else:
        row["permission"] = True
    rows_value["stock_profile_receipts"] = [json.dumps(row)]
    with pytest.raises(AssertionError):
        support.stored_batch(rows_value, value, ordinal=2)


def test_second_native_handle_failure_closes_first_without_stop_or_kill(monkeypatch, tmp_path):
    ready = {"server": {"pid": 11}, "launcher": {"pid": 12, "parent_pid": 10}}
    started = {"pid": 10}
    events = []
    monkeypatch.setattr(support, "ROOT", tmp_path)
    monkeypatch.setattr(support, "save", lambda *_args: None)
    monkeypatch.setattr(support, "child_check", lambda *_args: None)
    monkeypatch.setattr(support.api, "command", lambda *_args, **_kwargs: started)
    monkeypatch.setattr(support.api, "ps", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(support.api.control, "_listeners", lambda _port: [])
    monkeypatch.setattr(support.api.control, "_index", lambda _port: tmp_path / "index")
    monkeypatch.setattr(
        support.api.control, "_read", lambda _path: ({"control_directory": "private"}, "hash")
    )
    monkeypatch.setattr(
        support.api.control, "_launch", lambda *_args, **_kwargs: (tmp_path, {"port": 8057}, "hash")
    )
    monkeypatch.setattr(support.api.control, "_ready", lambda *_args: (ready, "hash"))

    class Native:
        def __init__(self, pid):
            events.append(("open", pid))
            if pid == 12:
                raise RuntimeError("SYNTHETIC_SECOND_HANDLE_FAILURE")
            self.identity = ready["server"]

        def exit_code(self):
            return 259

        def close(self):
            events.append(("close", 11))

    monkeypatch.setattr(support.api.control, "NativeProcess", Native)
    with pytest.raises(RuntimeError, match="SYNTHETIC_SECOND_HANDLE_FAILURE"):
        support.start_api(None, tmp_path, {}, time.monotonic() + 1, {})
    assert events == [("open", 11), ("open", 12), ("close", 11)]


def fake_case(monkeypatch, tmp_path, failure):
    """Control-flow seam only; fake lease/engine never represent a PG pass."""
    state = {"events": [], "dropped": False, "preserved": False}

    @contextmanager
    def lease(_settings, *, preserve_on_error_codes):
        try:
            yield SimpleNamespace(name="laicai_test_process_" + "a" * 32, settings=object())
        except BaseException as error:
            state["preserved"] = vars(error).get("code") in preserve_on_error_codes
            raise
        else:
            state["events"].append("drop")
            state["dropped"] = True

    class Engine:
        def dispose(self):
            state["events"].append("dispose")
            if failure == "dispose":
                raise RuntimeError("SYNTHETIC_DISPOSE_UNKNOWN")

    def exercise(_owned, _output, receipt, _deadline, *, with_browser):
        receipt.update(with_browser=with_browser, cleanup_confirmed=False)
        state["events"].append("exercise")
        if failure == "exercise":
            raise RuntimeError("SYNTHETIC_CHAIN_UNKNOWN")

    def revalidate(output, *, receipt_name="receipt.json"):
        state["events"].append(receipt_name)
        saved = support.read(output / receipt_name)
        if receipt_name == "receipt-before-cleanup.json":
            assert state["dropped"] is False and saved["cleanup_confirmed"] is False
            if failure == "candidate":
                raise RuntimeError("SYNTHETIC_SAVED_PROOF_REJECTED")
        else:
            assert state["dropped"] is True and saved["cleanup_confirmed"] is True
        return saved

    monkeypatch.setattr(support, "ROOT", tmp_path)
    monkeypatch.setattr(support.api.control, "_private", lambda p, **_kw: p.mkdir(parents=True))
    monkeypatch.setattr(support.api.control, "dispose_checked", lambda e: e.dispose())
    monkeypatch.setattr(
        support.api,
        "identity",
        lambda _e: {
            "database": "laicai_test_process_" + "a" * 32,
            "oid": 123,
            "owner": "laicai",
            "owner_oid": 10,
            "marker": "laicai-process-smoke-owner:" + "b" * 32,
            "system_identifier": "7700496648866530768",
        },
    )
    monkeypatch.setattr(support, "exercise", exercise)
    monkeypatch.setattr(support, "revalidate", revalidate)
    monkeypatch.setitem(globals(), "isolated_process_database", lease)
    monkeypatch.setitem(globals(), "_admin_settings", lambda: object())
    monkeypatch.setitem(globals(), "create_database_engine", lambda _s: Engine())
    monkeypatch.delenv(support.DEADLINE_ENV, raising=False)
    monkeypatch.delenv(support.BROWSER_FLAG, raising=False)
    return state


@pytest.mark.parametrize("failure", ["exercise", "candidate", "dispose"])
def test_case_unknown_is_bridged_before_owned_lease_cleanup(monkeypatch, tmp_path, failure):
    state = fake_case(monkeypatch, tmp_path, failure)
    with pytest.raises(support.Unconfirmed):
        test_normal_stock_financial_metrics_v3_api_and_four_width_ui(lambda *_args: None)
    assert state["preserved"] is True and state["dropped"] is False
    receipt = support.read(next(tmp_path.glob("artifacts/*/receipt.json")))
    assert receipt["status"] == "unknown" and receipt["cleanup_confirmed"] is False


def test_saved_candidate_is_reopened_before_drop_then_final_cleanup_is_recorded(
    monkeypatch, tmp_path
):
    state = fake_case(monkeypatch, tmp_path, None)
    properties = {}
    test_normal_stock_financial_metrics_v3_api_and_four_width_ui(properties.__setitem__)
    assert state["events"] == [
        "exercise",
        "receipt-before-cleanup.json",
        "dispose",
        "drop",
        "receipt.json",
    ]
    assert properties["owned_database_cleanup_confirmed"] is True
    assert support.BROWSER_CLAIM not in properties
