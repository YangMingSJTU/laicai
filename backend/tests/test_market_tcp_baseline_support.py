"""Independent offline safety/oracle tests; no source, socket, process or database."""

import base64
import hashlib
import json
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import market_tcp_baseline_support as subject
import pytest
import test_stock_daily_live_pg as source_checks
from process_database_support import ProcessDatabaseLease, RedactedEnvironment
from pydantic import SecretStr
from stock_daily_test_support import STARTED, collection

from laicai.market.catalog import configured_instruments
from laicai.market.stock_daily_contract import (
    admit,
    evidence_digest,
    fact_digest,
    fact_payload,
    receipt_digest,
)
from laicai.market.stock_daily_refresh_contract import (
    RefreshRecord,
    decode_record,
    encode_record,
    next_check_at,
)
from laicai.platform.config import Settings

ADMIN_URL = (
    "postgresql+psycopg://laicai:TEST_ONLY_PASSWORD@127.0.0.1:15432/"
    "laicai_test_market_tcp_baseline_admin"
)
NOW = STARTED + timedelta(seconds=4)


def forbidden(*_args, **_kwargs):
    raise AssertionError("REAL_RESOURCE_FORBIDDEN")


@pytest.fixture(autouse=True)
def no_resources(monkeypatch):
    monkeypatch.setattr(subject.http.client, "HTTPConnection", forbidden)
    monkeypatch.setattr(subject.browser, "_execute", forbidden)
    monkeypatch.setattr(subject.browser, "_spawn_suspended", forbidden)
    monkeypatch.setattr(subject.browser, "_Job", forbidden)
    monkeypatch.setattr(subject, "Session", forbidden)
    monkeypatch.setattr(subject.resources, "quiesce", forbidden)


def enabled_environment(monkeypatch):
    values = {flag: "1" for flag in subject.FLAGS}
    values[subject.ADMIN] = ADMIN_URL
    monkeypatch.setattr(subject.os, "environ", values)
    return values


def test_no_optin_rejects_before_dsn_parse_or_credentials(monkeypatch):
    class Environment(dict):
        def get(self, key, default=None):
            assert key != subject.ADMIN, "CREDENTIAL_READ_BEFORE_OPT_IN"
            return super().get(key, default)

    monkeypatch.setattr(subject.os, "environ", Environment())
    monkeypatch.setattr(subject, "make_url", forbidden)
    with pytest.raises(subject.Rejected, match="OPT_IN_REQUIRED"):
        subject.settings()


@pytest.mark.parametrize("missing", subject.FLAGS)
def test_each_explicit_optin_is_required(monkeypatch, missing):
    values = enabled_environment(monkeypatch)
    values[missing] = "0"
    with pytest.raises(subject.Rejected, match="OPT_IN_REQUIRED"):
        subject.settings()


@pytest.mark.parametrize(
    "url",
    [
        ADMIN_URL.replace("postgresql+psycopg", "postgresql"),
        ADMIN_URL.replace("127.0.0.1", "localhost"),
        ADMIN_URL.replace("127.0.0.1", "192.0.2.1"),
        ADMIN_URL.replace(":15432/", ":5432/"),
        ADMIN_URL.replace("laicai:TEST_ONLY_PASSWORD", "other:TEST_ONLY_PASSWORD"),
        ADMIN_URL.replace("laicai_test_market_tcp_baseline_admin", "laicai_local_20261020"),
        ADMIN_URL.replace(":TEST_ONLY_PASSWORD", ""),
        ADMIN_URL + "?sslmode=disable",
        "not-a-dsn",
    ],
)
def test_admin_dsn_is_exact_local_placeholder_not_daily_or_override(monkeypatch, url):
    enabled_environment(monkeypatch)[subject.ADMIN] = url
    with pytest.raises(subject.Rejected, match="ADMIN_INVALID"):
        subject.settings()


@pytest.mark.parametrize("key", ["PGPASSWORD", "PGSERVICEFILE", "pgoptions"])
def test_pg_overrides_are_rejected_not_silently_stripped(monkeypatch, key):
    enabled_environment(monkeypatch)[key] = "TEST_ONLY_CANARY"
    with pytest.raises(subject.Rejected, match="ADMIN_INVALID"):
        subject.settings()


def test_valid_admin_has_all_runtime_gates_disabled(monkeypatch):
    enabled_environment(monkeypatch)
    settings = subject.settings()
    assert settings.require_database_url() == ADMIN_URL
    assert settings.static_dir is None
    assert settings.db_connect_timeout == 3
    assert all(
        getattr(settings, name) is False
        for name in (
            "market_collection_enabled",
            "fund_distributions_enabled",
            "fund_profiles_enabled",
            "fund_cash_sources_enabled",
            "stock_profiles_enabled",
            "stock_daily_display_enabled",
            "incident_monitor_enabled",
        )
    )
    assert "TEST_ONLY_PASSWORD" not in repr(settings)


def test_source_environment_only_opens_daily_and_browser_has_no_db_or_proxy(monkeypatch, tmp_path):
    name = "laicai_test_process_" + "a" * 32
    url = ADMIN_URL.rsplit("/", 1)[0] + "/" + name
    environment = RedactedEnvironment(
        {
            "SYSTEMROOT": "C:/Windows",
            "PATH": "UNTRUSTED_PATH",
            "HTTP_PROXY": "TEST_ONLY_SECRET",
            "NODE_OPTIONS": "TEST_ONLY_SECRET",
            "LAICAI_PRIVATE": "TEST_ONLY_SECRET",
        }
    )
    lease = ProcessDatabaseLease(name, Settings(database_url=SecretStr(url)), environment)
    cli = subject.cli_environment(lease)
    assert cli["LAICAI_STOCK_DAILY_DISPLAY_ENABLED"] == "1"
    assert all(
        cli[key] == "0" for key in subject.GATES if key != "LAICAI_STOCK_DAILY_DISPLAY_ENABLED"
    )
    assert "LAICAI_STATIC_DIR" not in cli
    assert cli["LAICAI_DATABASE_URL"] == url
    assert "TEST_ONLY_SECRET" not in " ".join(cli.values())
    monkeypatch.setattr(subject.os, "environ", {**environment, "PGPASSWORD": "TEST_ONLY_SECRET"})
    child = subject.browser_environment(tmp_path, tmp_path / "manifest.json", "a" * 64)
    assert child["LAICAI_MARKET_TCP_BASELINE_E2E"] == "1"
    assert child["LAICAI_E2E_DATABASE_ISOLATED"] == "1"
    assert child["PATH"] != "UNTRUSTED_PATH"
    assert all(not key.upper().startswith("PG") for key in child)
    assert all(
        key not in child
        for key in (subject.ADMIN, "LAICAI_DATABASE_URL", "HTTP_PROXY", "NODE_OPTIONS")
    )
    assert "TEST_ONLY_SECRET" not in " ".join(child.values())
    assert "TEST_ONLY_PASSWORD" not in repr(child)


def published():
    return {
        "status": "published",
        "snapshot_id": "a" * 64,
        "receipt_id": "b" * 64,
        "snapshot_created": True,
        "receipt_created": True,
    }


def test_output_discards_private_text_and_noncanonical_json_without_retention():
    sink = subject.SafeOutput().open("xb")
    payload = b"PRIVATE_EXCEPTION_AND_DSN\n" + b"x" * 40000 + b"\n"
    sink.write(payload + b'{"status":"published","private":"SECRET"}\n')
    good = json.dumps(published()).encode()
    sink.write(good[:17])
    sink.write(good[17:])
    sink.close()
    assert sink.results == [published()]
    assert sink.bytes_seen > 40000
    assert not sink.pending
    assert "PRIVATE_EXCEPTION" not in repr(vars(sink))


@pytest.mark.parametrize(
    "value",
    [
        {"status": "unconfirmed", "reason_code": "STOCK_DAILY_COLLECTION_UNCONFIRMED"},
        {"status": "unconfirmed", "reason_code": "STOCK_DAILY_CLEANUP_UNCONFIRMED"},
        {
            "status": "cleanup_unconfirmed",
            "reason_code": "STOCK_DAILY_CLEANUP_UNCONFIRMED",
            "child_exit_confirmed": False,
        },
        {
            "status": "cleanup_unconfirmed",
            "reason_code": "STOCK_DAILY_CLEANUP_UNCONFIRMED",
            "child_exit_confirmed": False,
            "database_cleanup_confirmed": False,
        },
    ],
)
def test_cleanup_cli_output_is_unknown_even_if_safe_sink_discards_it(
    value, fake_owned_execute, tmp_path
):
    fake_owned_execute.output = json.dumps(value).encode()
    fake_owned_execute.code = 3 if value["status"] == "cleanup_unconfirmed" else 1
    with pytest.raises(subject.OutcomeUnconfirmed) as caught:
        subject.run_owned(["TEST"], {}, tmp_path, "source-cli", 60, {})
    assert caught.value.code == subject.UNKNOWN
    assert subject.unknown(caught.value)


@pytest.fixture
def fake_owned_execute(monkeypatch):
    """Exercise run_owned's actual wrappers with fake original handles only."""
    state = SimpleNamespace(
        code=0, output=json.dumps(published()).encode(), error=None, active=0, forced=False
    )

    class Process:
        pid = 424242

        def poll(self):
            return state.code

        def wait(self, _timeout):
            return state.code

        def terminate(self):
            state.forced = True

    class Job:
        def __init__(self):
            self.handle = object()

        def active(self):
            return state.active

        def terminate(self):
            state.forced = True

        def close(self):
            self.handle = None

    def execute(_command, _environment, log, _seconds):
        job = subject.browser._Job()
        process = subject.browser._spawn_suspended()
        log.open("xb").write(state.output + b"\n")
        log.close()
        process.poll()
        process.wait(0)
        if state.forced:
            process.terminate()
        job.close()
        if state.error is not None:
            raise state.error
        return state.code

    monkeypatch.setattr(subject.browser, "_Process", Process)
    monkeypatch.setattr(subject.browser, "_Job", Job)
    monkeypatch.setattr(subject.browser, "_spawn_suspended", lambda: Process())
    monkeypatch.setattr(subject.browser, "_execute", execute)
    return state


def test_clean_source_has_original_handle_and_closed_publication(fake_owned_execute, tmp_path):
    receipt = {}
    evidence = subject.run_owned(["TEST_ONLY_COMMAND"], {}, tmp_path, "source-cli", 60, receipt)
    assert evidence is receipt["source-cli"]
    assert evidence["public_cli_results"] == [published()]
    assert evidence["cleanup_confirmed"] is True
    assert evidence["direct_pids"] == [424242]
    assert evidence["poll_exits"] == [{"pid": 424242, "exit_code": 0, "after_termination": False}]
    assert evidence["wait_exits"] == [{"pid": 424242, "exit_code": 0}]
    assert evidence["job_active_at_close"] == [0]
    assert evidence["termination_requested"] is False


@pytest.mark.parametrize(
    "code,output",
    [
        (1, b'{"status":"unconfirmed","reason_code":"STOCK_DAILY_COLLECTION_UNCONFIRMED"}'),
        (1, b'{"status":"failed","reason_code":"SOURCE_REJECTED"}'),
        (0, b""),
        (0, b"not-json PRIVATE_EXCEPTION"),
        (0, b'{"status":"published","snapshot_id":"bad"}'),
        (0, json.dumps({**published(), "status": "unchanged", "snapshot_created": False}).encode()),
        (0, json.dumps(published()).encode() + b"\n" + json.dumps(published()).encode()),
    ],
)
def test_ambiguous_source_even_clean_exit_preserves_database(
    fake_owned_execute, tmp_path, code, output
):
    fake_owned_execute.code, fake_owned_execute.output = code, output
    with pytest.raises(subject.OutcomeUnconfirmed) as caught:
        subject.run_owned(["TEST"], {}, tmp_path, "source-cli", 60, {})
    assert caught.value.code == subject.UNKNOWN
    assert subject.unknown(caught.value)


@pytest.mark.parametrize("status", ["busy", "not_due"])
def test_closed_no_collection_is_not_a_fresh_publication(fake_owned_execute, tmp_path, status):
    fake_owned_execute.output = json.dumps({"status": status}).encode()
    with pytest.raises(subject.Rejected, match="CLI_NOT_PUBLISHED") as caught:
        subject.run_owned(["TEST"], {}, tmp_path, "source-cli", 60, {})
    assert not subject.unknown(caught.value)


@pytest.mark.parametrize(
    "kind", ["active_descendant", "forced", "source_exception", "seal_failure"]
)
def test_source_unknown_survives_cleanup_or_diagnostic_failure(
    fake_owned_execute, monkeypatch, tmp_path, kind
):
    if kind == "active_descendant":
        fake_owned_execute.active = 1
    elif kind == "forced":
        fake_owned_execute.forced = True
    else:
        fake_owned_execute.error = subject.OutcomeUnconfirmed()
    if kind == "seal_failure":
        monkeypatch.setattr(
            subject, "save", lambda *_args, **_kwargs: (_ for _ in ()).throw(PermissionError())
        )
    with pytest.raises(subject.OutcomeUnconfirmed) as caught:
        subject.run_owned(["TEST"], {}, tmp_path, "source-cli", 60, {})
    assert caught.value.code == subject.UNKNOWN
    if kind in {"source_exception", "seal_failure"}:
        assert caught.value is fake_owned_execute.error


@pytest.mark.parametrize("link", ["cause", "context", "group", "cycle", "deep"])
def test_nested_unknown_always_reaches_top_level_retention(link):
    primary = subject.OutcomeUnconfirmed()
    outer = RuntimeError("TEST_ONLY_PRIVATE")
    if link == "group":
        outer = ExceptionGroup("TEST_ONLY_PRIVATE", [ValueError(), primary])
    elif link == "cycle":
        outer.__cause__ = outer
    elif link == "deep":
        for _ in range(65):
            child = RuntimeError()
            child.__cause__ = outer
            outer = child
    else:
        setattr(outer, "__" + link + "__", primary)
    result = subject.final_failure(outer, [PermissionError("TEST_ONLY_PRIVATE")])
    assert result.code == subject.UNKNOWN
    assert subject.unknown(result)


def test_original_top_unknown_instance_wins_over_secondary_hook_or_seal():
    original = subject.OutcomeUnconfirmed()
    assert subject.final_failure(original, [KeyboardInterrupt(), PermissionError()]) is original
    ordinary = ValueError("TEST_ONLY_PRIVATE")
    assert subject.final_failure(ordinary, []) is ordinary
    assert subject.final_failure(None, []) is None
    assert subject.final_failure(ordinary, [original]) is original


def test_exception_code_property_is_never_evaluated_or_rendered():
    class PrivateError(RuntimeError):
        @property
        def code(self):
            raise AssertionError("PRIVATE_PROPERTY_MUST_NOT_RUN")

    error = PrivateError("TEST_ONLY_PRIVATE")
    assert subject.unknown(error) is False
    assert subject.final_failure(error, []) is error


@pytest.fixture
def fake_http(monkeypatch):
    state = SimpleNamespace(
        raw=b'{"actual":true}', status=200, read_error=None, close_error=None, calls=[]
    )

    class Response:
        @property
        def status(self):
            return state.status

        def getheader(self, key):
            return {"cache-control": "no-store", "content-type": "application/json; charset=utf-8"}[
                key
            ]

        def read(self, count):
            state.calls.append(("read", count))
            if state.read_error is not None:
                raise state.read_error
            return state.raw

    class Connection:
        def __init__(self, host, port, timeout):
            state.calls.append(("connection", host, port, timeout))

        def connect(self):
            state.calls.append(("connect",))

        def request(self, method, path, headers):
            state.calls.append(("request", method, path, headers))

        def getresponse(self):
            return Response()

        def close(self):
            state.calls.append(("close",))
            if state.close_error is not None:
                raise state.close_error

    monkeypatch.setattr(subject.http.client, "HTTPConnection", Connection)
    return state


def test_http_hash_is_actual_full_body_and_timing_excludes_hashing(
    fake_http, monkeypatch, tmp_path
):
    ticks = iter([10.0, 10.125])
    monkeypatch.setattr(subject, "perf_counter", lambda: next(ticks))
    value, record = subject.read_http(tmp_path, "actual", subject.DAILY)
    assert value == {"actual": True}
    assert record["seconds"] == 0.125
    assert record["sha256"] == hashlib.sha256(fake_http.raw).hexdigest()
    assert (tmp_path / record["body_file"]).read_bytes() == fake_http.raw
    assert record["bytes"] == len(fake_http.raw)
    assert fake_http.calls[0] == ("connection", "127.0.0.1", 8046, 4)
    assert ("read", subject.MAX_HTTP + 1) in fake_http.calls
    assert fake_http.calls[-1] == ("close",)


@pytest.mark.parametrize("kind", ["read_failed", "oversize", "non_success", "empty"])
def test_failed_http_never_fabricates_a_success_body_hash(fake_http, tmp_path, kind):
    if kind == "read_failed":
        fake_http.read_error = OSError("TEST_ONLY_PRIVATE")
    elif kind == "oversize":
        fake_http.raw = b"x" * (subject.MAX_HTTP + 1)
    elif kind == "non_success":
        fake_http.status = 503
    else:
        fake_http.raw = b""
    with pytest.raises(subject.Rejected):
        subject.read_http(tmp_path, kind, subject.DAILY)
    record = json.loads((tmp_path / (kind + ".http.json")).read_bytes())
    assert record["body_collected"] is False
    assert all(key not in record for key in ("sha256", "body_file", "bytes"))
    assert not list(tmp_path.glob("*.body.json"))
    assert "TEST_ONLY_PRIVATE" not in json.dumps(record)
    assert fake_http.calls[-1] == ("close",)


def test_connection_cleanup_unknown_is_preserved(fake_http, tmp_path):
    fake_http.close_error = RuntimeError("TEST_ONLY_PRIVATE")
    with pytest.raises(subject.OutcomeUnconfirmed):
        subject.read_http(tmp_path, "close", subject.DAILY)


def test_unknown_http_path_is_rejected_before_connection(tmp_path):
    with pytest.raises(subject.Rejected, match="HTTP_PATH_INVALID"):
        subject.read_http(tmp_path, "forbidden", "http://127.0.0.1:8000/api/v1/runtime")


def test_twenty_sample_p95_is_nearest_rank_nineteen_not_max_or_warmup():
    samples = [float(x) / 100 for x in range(20, 0, -1)]
    original = samples.copy()
    result = subject.statistics(samples)
    assert result == {"count": 20, "samples_seconds": original, "p95_seconds": 0.19, "p95_rank": 19}
    assert samples == original
    assert result["p95_seconds"] != max(samples)


@pytest.mark.parametrize(
    "samples",
    [
        [0.1] * 19,
        [0.1] * 21,
        [0] * 20,
        [True] * 20,
        [float("nan")] * 20,
        [float("inf")] * 20,
        [-0.1] * 20,
    ],
)
def test_incomplete_or_invalid_samples_have_no_percentile(samples):
    with pytest.raises(subject.Rejected, match="SAMPLES_INVALID"):
        subject.statistics(samples)


def test_measurement_keeps_three_warmups_separate_for_each_of_three_endpoints(
    monkeypatch, tmp_path
):
    calls = []

    def read(_output, label, path):
        ordinal = int(label.rsplit("-", 1)[1])
        calls.append((path, ordinal))
        seconds = 99.0 if ordinal < 3 else (ordinal - 2) / 100.0
        return {"path": path}, {"seconds": seconds, "started_at": "a", "received_at": "b"}

    monkeypatch.setattr(subject, "read_http", read)
    monkeypatch.setattr(subject, "validate_response", lambda path, value, *_args: value)
    receipt = {}
    assert subject.measure_http(tmp_path, {}, None, receipt) == {"path": subject.DAILY}
    assert len(calls) == 69
    for path in subject.HTTP_PATHS:
        group = receipt["http"][path]
        assert len(group["requests"]) == 23
        assert [row["warmup"] for row in group["requests"]] == [True] * 3 + [False] * 20
        assert group["count"] == 20
        assert group["p95_seconds"] == 0.19


def test_body_or_validation_failure_does_not_publish_partial_percentiles(monkeypatch, tmp_path):
    calls = []

    def read(*_args):
        calls.append(None)
        if len(calls) == 6:
            raise subject.Rejected("HTTP_READ_FAILED")
        return {}, {"seconds": 0.1, "started_at": "a", "received_at": "b"}

    monkeypatch.setattr(subject, "read_http", read)
    monkeypatch.setattr(subject, "validate_response", lambda *_args: None)
    receipt = {}
    with pytest.raises(subject.Rejected, match="HTTP_READ_FAILED"):
        subject.measure_http(tmp_path, {}, None, receipt)
    assert len(calls) == 6
    assert set(receipt["http"][subject.HTTP_PATHS[0]]) == {"requests"}
    assert not (tmp_path / "http-measurements.json").exists()


def daily_case(*, started=STARTED, checked=NOW):
    raw = collection(started_at=started)
    batch = admit(raw, now=started + timedelta(seconds=3))
    fact = fact_payload(batch)
    sid, rid = fact_digest(fact), receipt_digest(batch)
    metadata = {
        "started_at": batch.started_at.isoformat(),
        "completed_at": batch.completed_at.isoformat(),
        "recorded_at": (started + timedelta(seconds=3)).isoformat(),
    }
    result = {
        "contract": "stock-daily-read/v1",
        "instrument_id": subject.INSTRUMENT_ID,
        "availability": "ready",
        "reason_code": None,
        "snapshot": {"id": sid, **metadata, "fact": fact},
        "receipt": {
            "id": rid,
            **metadata,
            "snapshot_id": sid,
            "ordinal": 1,
            "evidence_digest": evidence_digest(batch),
        },
    }
    result["coverage"] = subject.coverage.build_coverage(
        subject.stock_dailies._calendar(batch),
        [date.fromisoformat(row["date"]) for row in fact["rows"]],
        checked,
        anchor={
            "kind": "stock",
            "instrument_id": subject.INSTRUMENT_ID,
            "snapshot_id": sid,
            "receipt_id": rid,
            "receipt_ordinal": 1,
        },
        sealed_hash=fact["calendar"]["raw_hash"],
        delay=subject.coverage.REAL_DELAY,
    )
    return raw, batch, result


@pytest.mark.parametrize(
    "checked,status,count,latest",
    [
        (NOW, "complete", 0, "2026-10-21"),
        (datetime(2026, 10, 22, 9, 29, 59, tzinfo=UTC), "complete", 0, "2026-10-21"),
        (datetime(2026, 10, 22, 9, 30, tzinfo=UTC), "later_completed_sessions", 1, "2026-10-22"),
        (datetime(2027, 1, 1, 10, tzinfo=UTC), "calendar_unknown", None, None),
    ],
)
def test_dynamic_coverage_uses_original_receipt_calendar_and_real_completion(
    checked, status, count, latest
):
    _, batch, expected = daily_case()
    _, _, current = daily_case(checked=checked)
    assert (
        subject.validate_daily(current, expected, batch, checked.isoformat(), checked.isoformat())
        is current
    )
    coverage = current["coverage"]
    assert (
        coverage["status"],
        coverage["later_completed_count"],
        coverage["latest_completed_date"],
    ) == (status, count, latest)
    assert coverage["completion"]["last_bar_completed_at"] == "2026-10-21T09:30:00Z"
    assert coverage["calendar"]["as_of"] == expected["receipt"]["completed_at"].replace(
        "+00:00", "Z"
    )
    assert current["snapshot"] == expected["snapshot"]
    assert current["receipt"] == expected["receipt"]


@pytest.mark.parametrize(
    "change",
    [
        "anchor",
        "ordinal",
        "calendar",
        "completion",
        "count",
        "checked_before",
        "checked_after",
        "receipt",
        "old_fact",
    ],
)
def test_reused_fact_cannot_borrow_foreign_anchor_or_fake_fresh_coverage(change):
    _, batch, expected = daily_case()
    value = deepcopy(expected)
    if change == "anchor":
        value["coverage"]["anchor"]["receipt_id"] = "f" * 64
    elif change == "ordinal":
        value["coverage"]["anchor"]["receipt_ordinal"] = 2
    elif change == "calendar":
        value["coverage"]["calendar"]["sealed_hash"] = "f" * 64
    elif change == "completion":
        value["coverage"]["completion"]["last_bar_completed_at"] = "2026-10-21T07:30:00Z"
    elif change == "count":
        value["coverage"]["range"]["observed_count"] -= 1
    elif change.startswith("checked_"):
        value["coverage"]["checked_at"] = (
            NOW + timedelta(seconds=-1 if change == "checked_before" else 1)
        ).isoformat()
    elif change == "receipt":
        value["receipt"]["recorded_at"] = (NOW - timedelta(days=1)).isoformat()
    else:
        value["snapshot"]["fact"]["rows"][-1]["close"] = "777"
    with pytest.raises(subject.Rejected):
        subject.validate_daily(value, expected, batch, NOW.isoformat(), NOW.isoformat())


@pytest.mark.parametrize("started", [STARTED, STARTED + timedelta(days=1)])
def test_normal_publication_validator_requires_first_fresh_receipt_not_190_rows(
    monkeypatch, started
):
    raw, batch, daily = daily_case(started=started, checked=started + timedelta(seconds=4))
    fact, saved = daily["snapshot"]["fact"], daily["receipt"]
    snapshot = SimpleNamespace(
        id=daily["snapshot"]["id"],
        payload=fact,
        first_receipt_id=saved["id"],
        instrument_id=subject.INSTRUMENT_ID,
        started_at=batch.started_at,
        completed_at=batch.completed_at,
        recorded_at=started + timedelta(seconds=3),
    )
    receipt = SimpleNamespace(
        id=saved["id"],
        snapshot_id=snapshot.id,
        payload=raw,
        ordinal=1,
        instrument_id=subject.INSTRUMENT_ID,
        started_at=batch.started_at,
        completed_at=batch.completed_at,
        recorded_at=snapshot.recorded_at,
    )

    class Session:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, model, _identifier):
            return receipt if model is subject.StockDailyReceipt else snapshot

    monkeypatch.setattr(source_checks, "Session", Session)
    monkeypatch.setattr(source_checks.storage, "load_daily", lambda *_args: daily)
    public = {**published(), "snapshot_id": snapshot.id, "receipt_id": receipt.id}
    actual_raw, actual_daily = subject._published(
        None, public, started.isoformat(), (started + timedelta(seconds=4)).isoformat()
    )
    assert actual_raw == batch.model_dump(mode="json")
    assert actual_daily is daily
    assert len(actual_daily["snapshot"]["fact"]["rows"]) == len(batch.rows) > 0
    assert len(batch.rows) != 190
    for changed in ({**public, "snapshot_created": False}, {**public, "receipt_created": False}):
        with pytest.raises(AssertionError):
            subject._published(
                None, changed, started.isoformat(), (started + timedelta(seconds=4)).isoformat()
            )
    receipt.ordinal = 2
    with pytest.raises(AssertionError):
        subject._published(
            None, public, started.isoformat(), (started + timedelta(seconds=4)).isoformat()
        )


@pytest.fixture
def preparation(monkeypatch):
    raw, batch, daily = daily_case()
    public = {
        **published(),
        "snapshot_id": daily["snapshot"]["id"],
        "receipt_id": daily["receipt"]["id"],
    }
    before = {"logical": {"schema": {"sequence": [1, False]}, "snapshots": 0, "receipts": 0}}
    after = {"logical": {"schema": {"sequence": [1, False]}, "snapshots": 1, "receipts": 1}}
    old = {"queue_schema_version": "1"}
    new = {
        **old,
        **encode_record(
            RefreshRecord(
                attempt=STARTED,
                finished=NOW,
                success=NOW,
                next_attempt=next_check_at(NOW),
                failures=0,
                outcome="published",
                reason="STOCK_DAILY_REFRESH_PUBLISHED",
                snapshot_id=public["snapshot_id"],
                receipt_id=public["receipt_id"],
            )
        ),
    }
    state = SimpleNamespace(
        raw=raw,
        batch=batch,
        daily=daily,
        public=public,
        before=before,
        after=after,
        old=old,
        new=new,
        count=1,
        calls=[],
        published_error=None,
    )
    catalogs, metadata, instruments = iter([before, after]), iter([old, new]), iter([{}, {}])
    monkeypatch.setattr(subject, "catalog", lambda _engine: next(catalogs))
    monkeypatch.setattr(subject, "_metadata", lambda _engine: next(metadata))
    monkeypatch.setattr(subject, "_instruments", lambda _engine: next(instruments))
    monkeypatch.setattr(subject.resources, "quiesce", lambda _engine: state.calls.append("quiesce"))
    monkeypatch.setattr(
        subject,
        "cli_environment",
        lambda _lease: {
            **dict.fromkeys(subject.GATES, "0"),
            "LAICAI_STOCK_DAILY_DISPLAY_ENABLED": "1",
        },
    )

    def run(command, _environment, _output, label, seconds, _receipt):
        state.calls.append(("source", command, label, seconds))
        return {
            "public_cli_results": [public],
            "started_at": STARTED.isoformat(),
            "finished_at": NOW.isoformat(),
        }

    def checked_publication(_engine, actual, lower, upper):
        assert actual is public
        assert (lower, upper) == (STARTED.isoformat(), NOW.isoformat())
        if state.published_error is not None:
            raise state.published_error
        return raw, daily

    monkeypatch.setattr(subject, "run_owned", run)
    monkeypatch.setattr(subject, "_published", checked_publication)
    monkeypatch.setattr(subject, "_source_delta", lambda *args: state.calls.append(("delta", args)))

    class Session:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def scalars(self, _statement):
            return [object()] * state.count

    monkeypatch.setattr(subject, "Session", Session)
    return state


def test_prepare_requires_empty_to_one_publication_and_original_command(preparation, tmp_path):
    daily, batch, after = subject.prepare_stock(None, None, tmp_path, {})
    assert daily is preparation.daily
    assert batch == preparation.batch
    assert after is preparation.after
    assert preparation.before["logical"]["snapshots"] == 0
    assert preparation.after["logical"]["snapshots"] == 1
    assert preparation.before["logical"]["receipts"] == 0
    assert preparation.after["logical"]["receipts"] == 1
    source = next(
        call for call in preparation.calls if isinstance(call, tuple) and call[0] == "source"
    )
    assert source[1][1:] == ["-m", "laicai.market.stock_daily_collection", "--once"]
    assert source[2:] == ("source-cli", 60)
    assert preparation.calls.count("quiesce") == 2
    assert json.loads((tmp_path / "source-publication.json").read_bytes()) == preparation.public


@pytest.mark.parametrize(
    "change",
    [
        "preexisting",
        "missing_receipt",
        "second_receipt",
        "old_metadata_changed",
        "sequence_changed",
        "publication_unverified",
    ],
)
def test_prepare_rejects_reuse_or_unverified_commit_without_fallback(preparation, tmp_path, change):
    if change == "preexisting":
        preparation.old[subject.KEYS[0]] = "old"
    elif change in {"missing_receipt", "second_receipt"}:
        preparation.count = 0 if change == "missing_receipt" else 2
    elif change == "old_metadata_changed":
        preparation.new["queue_schema_version"] = "replaced"
    elif change == "sequence_changed":
        preparation.after["logical"]["schema"]["sequence"] = [1, True]
    else:
        preparation.published_error = AssertionError("TEST_ONLY_UNVERIFIED_PUBLICATION")
    with pytest.raises((subject.Rejected, subject.OutcomeUnconfirmed)) as caught:
        subject.prepare_stock(None, None, tmp_path, {})
    if change == "preexisting":
        assert all(not isinstance(call, tuple) or call[0] != "source" for call in preparation.calls)
    if change == "publication_unverified":
        assert caught.value.code == subject.UNKNOWN
    if change in {"preexisting", "publication_unverified"}:
        assert not (tmp_path / "source-publication.json").exists()
    else:
        assert (
            json.loads((tmp_path / "source-collection.private.json").read_bytes())
            == preparation.raw
        )
        assert json.loads((tmp_path / "source-publication.json").read_bytes()) == preparation.public


def test_real_refresh_codec_receives_its_three_keys_not_queue_baseline(
    preparation, monkeypatch, tmp_path
):
    """Use the production codec, not the older isolated preparation double."""
    preparation.old.clear()
    preparation.old["queue_schema_version"] = "1"
    record = RefreshRecord(
        attempt=STARTED,
        finished=NOW,
        success=NOW,
        next_attempt=next_check_at(NOW),
        failures=0,
        outcome="published",
        reason="STOCK_DAILY_REFRESH_PUBLISHED",
        snapshot_id=preparation.public["snapshot_id"],
        receipt_id=preparation.public["receipt_id"],
    )
    encoded = encode_record(record)
    assert decode_record(encoded) == record
    preparation.new.clear()
    preparation.new.update({**preparation.old, **encoded})
    monkeypatch.setattr(subject, "decode_record", decode_record)

    daily, batch, _after = subject.prepare_stock(None, None, tmp_path, {})

    assert daily is preparation.daily
    assert batch == preparation.batch
    before = json.loads((tmp_path / "metadata-before-source.json").read_bytes())
    after = json.loads((tmp_path / "metadata-after-source.json").read_bytes())
    assert before == {"queue_schema_version": "1"}
    assert after == {"queue_schema_version": "1", **encoded}
    assert set(after) == set(before) | set(subject.KEYS)
    assert all(after[key] == value for key, value in before.items())


def test_later_guard_failure_keeps_already_verified_original_batch(preparation, tmp_path):
    preparation.after["logical"]["schema"]["sequence"] = [1, True]
    with pytest.raises(subject.Rejected, match="SEQUENCE_CHANGED"):
        subject.prepare_stock(None, None, tmp_path, {})

    private = tmp_path / "source-collection.private.json"
    public = tmp_path / "source-publication.json"
    assert private.is_file(), "VERIFIED_ORIGINAL_BATCH_MUST_PRECEDE_LATER_GUARDS"
    assert public.is_file(), "VERIFIED_PUBLICATION_MUST_PRECEDE_LATER_GUARDS"
    assert json.loads(private.read_bytes()) == preparation.raw
    assert json.loads(public.read_bytes()) == preparation.public
    admitted = admit(json.loads(private.read_bytes()), now=STARTED + timedelta(seconds=3))
    assert receipt_digest(admitted) == preparation.public["receipt_id"]
    assert evidence_digest(admitted) == preparation.daily["receipt"]["evidence_digest"]


@pytest.fixture
def cache_wire_pair():
    """Closed in-memory evidence, never a claim of an actual Chromium request."""
    _raw, batch, daily = daily_case()
    items = [item.model_dump(mode="json") for item in configured_instruments()]
    stock = next(item for item in items if item["id"] == subject.INSTRUMENT_ID)
    stock["verification_status"] = "verified"
    stock["capabilities"]["daily_bars"] = {
        "status": "available",
        "reason_code": "STOCK_DAILY_DISPLAY_VERIFIED",
        "reason": "TEST_ONLY_DISPLAY_EVIDENCE",
    }
    catalog = {"catalog_source": "registered_catalog", "items": items}
    href = (
        subject.ORIGIN + "/?page=market&market_experiment_scope=real"
        "&market_experiment_instrument=XSHG%3A600519"
    )
    assets = {
        "index.html": b"<!doctype html><title>TEST_ONLY_HTML</title>",
        "assets/test-entry.js": b"/* TEST_ONLY_JS_BYTES */",
        "assets/test-style.css": b"/* TEST_ONLY_CSS_BYTES */",
    }
    manifest = {
        "assets": {name: hashlib.sha256(raw).hexdigest() for name, raw in assets.items()},
        "stock_daily": daily,
    }
    bodies = [
        ("/", "?" + href.split("?", 1)[1], assets["index.html"]),
        ("/assets/test-entry.js", "", assets["assets/test-entry.js"]),
        ("/assets/test-style.css", "", assets["assets/test-style.css"]),
        ("/api/v1/instruments", "", json.dumps(catalog).encode()),
        (subject.DAILY, "", json.dumps(daily).encode()),
    ]
    first, last = NOW.isoformat(), (NOW + timedelta(seconds=1)).isoformat()
    document = {
        "contract": "market-service-document/v1",
        "cohort": "cold",
        "number": 1,
        "status": "passed",
        "started_at": first,
        "finished_at": last,
        "href": href,
        "metrics": {
            "done": True,
            "failure": None,
            "reduced_motion": False,
            "document_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
            "first_core_ms": 100,
            "first_curve_pixels_ms": 200,
            "chart_next_frame_ms": 220,
            "blue_pixels": 31,
            "viewport": {"scroll_y": 0},
            "navigation": {"type": "navigate"},
        },
        "http": [],
        "network": [],
        "cache_observation": {},
        "rejected": [],
        "page_errors": [],
        "request_failures": [],
    }
    for ordinal, (path, query, raw) in enumerate(bodies, 1):
        is_api = path.startswith("/api/")
        headers = (
            {"cache-control": "no-store", "content-type": "application/json"}
            if is_api
            else {"etag": '"TEST_ONLY_ETAG"'}
        )
        request_id = str(ordinal)
        document["http"].append(
            {
                "id": ordinal,
                "path": path,
                "query": query,
                "method": "GET",
                "requested_at": first,
                "received_at": last,
                "browser_status": 200,
                "wire_status": 200,
                "headers": headers,
                "capture": "success_bytes",
                "sha256": hashlib.sha256(raw).hexdigest(),
                "raw_base64": base64.b64encode(raw).decode(),
                "bytes": len(raw),
                "cdp_request_id": request_id,
            }
        )
        document["network"].append(
            {
                "request_id": request_id,
                "url": subject.ORIGIN + path + query,
                "method": "GET",
                "request_timestamp": 1.0,
                "request_headers": {},
                "response_status": 200,
                "wire_status": 200,
                "response_headers": headers,
                "wire_headers": headers,
                "served_from_cache": False,
                "from_disk_cache": False,
                "from_prefetch_cache": False,
                "from_service_worker": False,
                "has_extra_info": True,
                "encoded_data_length": len(raw),
                "failed": False,
            }
        )
    prior = {}
    subject._document(document, manifest, batch, NOW, NOW + timedelta(seconds=1), prior)
    cold_prior = deepcopy(prior)
    warm = deepcopy(document)
    warm["cohort"] = "primed_reload"
    warm["metrics"]["navigation"]["type"] = "reload"
    warm["http"][1].update(wire_status=None, capture="cache_representation_bytes")
    warm["network"][1].update(
        wire_status=None,
        served_from_cache=True,
        from_disk_cache=False,
        encoded_data_length=0,
    )
    return SimpleNamespace(
        warm=warm,
        cold=document,
        manifest=manifest,
        batch=batch,
        prior=prior,
        cold_prior=cold_prior,
    )


def test_cached_asset_missing_wire_is_bound_to_cold_and_current_actual_bytes(cache_wire_pair):
    case = cache_wire_pair
    assert case.warm["network"][1]["has_extra_info"] is True
    assert case.warm["network"][1]["wire_status"] is None
    actual = subject._document(
        case.warm, case.manifest, case.batch, NOW, NOW + timedelta(seconds=1), case.prior
    )
    assert actual is case.warm["metrics"]
    assert case.prior == case.cold_prior


@pytest.mark.parametrize(
    "change",
    [
        "api_cache",
        "api_304",
        "no_cache",
        "cold_cohort",
        "unknown_asset",
        "no_prior",
        "wrong_prior",
        "wrong_current_sha",
        "response_non200",
        "browser_non200",
        "loading_not_finished",
        "service_worker",
        "prefetch",
        "positive_encoded",
        "boolean_encoded",
        "not_representation_bytes",
    ],
)
def test_missing_wire_exception_is_not_a_general_cache_or_status_bypass(cache_wire_pair, change):
    case = cache_wire_pair
    row, network = case.warm["http"][1], case.warm["network"][1]
    if change in {"api_cache", "api_304"}:
        row, network = case.warm["http"][-1], case.warm["network"][-1]
        row.update(wire_status=304 if change == "api_304" else None)
        network.update(wire_status=row["wire_status"])
        if change == "api_cache":
            row["capture"] = "cache_representation_bytes"
            network.update(served_from_cache=True, encoded_data_length=0)
    elif change == "no_cache":
        network["served_from_cache"] = False
    elif change == "cold_cohort":
        case.warm["cohort"] = "cold"
        case.warm["metrics"]["navigation"]["type"] = "navigate"
    elif change == "unknown_asset":
        row["path"] = "/assets/unknown.js"
        network["url"] = subject.ORIGIN + row["path"]
    elif change == "no_prior":
        del case.prior["assets/test-entry.js"]
    elif change == "wrong_prior":
        case.prior["assets/test-entry.js"] = ("f" * 64, '"TEST_ONLY_ETAG"')
    elif change == "wrong_current_sha":
        raw = b"/* WRONG_CURRENT_BUT_SELF_CONSISTENT_BYTES */"
        row.update(
            sha256=hashlib.sha256(raw).hexdigest(),
            raw_base64=base64.b64encode(raw).decode(),
            bytes=len(raw),
        )
    elif change == "response_non200":
        network["response_status"] = 201
    elif change == "browser_non200":
        row["browser_status"] = 201
    elif change == "loading_not_finished":
        network["encoded_data_length"] = None
    elif change == "service_worker":
        network["from_service_worker"] = True
    elif change == "prefetch":
        network["from_prefetch_cache"] = True
    elif change == "positive_encoded":
        network["encoded_data_length"] = 1
    elif change == "boolean_encoded":
        network["encoded_data_length"] = False
    else:
        row["capture"] = "success_bytes"
    with pytest.raises(subject.Rejected):
        subject._document(
            case.warm, case.manifest, case.batch, NOW, NOW + timedelta(seconds=1), case.prior
        )


def test_html_document_cannot_use_assets_only_missing_wire_exception(cache_wire_pair):
    case = cache_wire_pair
    case.warm["http"][0].update(wire_status=None, capture="cache_representation_bytes")
    case.warm["network"][0].update(wire_status=None, served_from_cache=True, encoded_data_length=0)
    assert "index.html" in case.manifest["assets"]
    assert case.prior["index.html"][0] == case.manifest["assets"]["index.html"]
    with pytest.raises(subject.Rejected):
        subject._document(
            case.warm, case.manifest, case.batch, NOW, NOW + timedelta(seconds=1), case.prior
        )


def test_asset_query_cannot_use_missing_wire_exception(cache_wire_pair):
    case = cache_wire_pair
    case.warm["http"][1]["query"] = "?test_only=1"
    case.warm["network"][1]["url"] += "?test_only=1"
    with pytest.raises(subject.Rejected):
        subject._document(
            case.warm, case.manifest, case.batch, NOW, NOW + timedelta(seconds=1), case.prior
        )


def test_failed_cold_document_cannot_commit_partial_representation_seals(cache_wire_pair):
    case = cache_wire_pair
    cold = deepcopy(case.cold)
    cold["http"][-1]["sha256"] = "f" * 64
    prior = {"earlier-context.js": ("a" * 64, '"TEST_ONLY_PRIOR"')}
    unchanged = deepcopy(prior)
    with pytest.raises(subject.Rejected, match="BROWSER_BYTES_INVALID"):
        subject._document(cold, case.manifest, case.batch, NOW, NOW + timedelta(seconds=1), prior)
    assert prior == unchanged


def test_cold_body_without_wire_200_is_readable_but_cannot_prime_representation(cache_wire_pair):
    case = cache_wire_pair
    cold = deepcopy(case.cold)
    cold["http"][1]["wire_status"] = None
    cold["network"][1].update(wire_status=None, has_extra_info=False)
    prior = {}
    actual = subject._document(
        cold, case.manifest, case.batch, NOW, NOW + timedelta(seconds=1), prior
    )
    assert actual is cold["metrics"]
    assert "index.html" in prior
    assert "assets/test-style.css" in prior
    assert "assets/test-entry.js" not in prior
