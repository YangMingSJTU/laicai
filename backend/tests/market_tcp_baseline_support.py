"""One owned normal8046 baseline; importing never opens resources."""

import base64
import hashlib
import http.client
import math
import os
import re
import stat
from datetime import UTC, date, datetime
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from urllib.parse import parse_qsl, unquote, urlsplit
from xml.etree import ElementTree

import current_api_monitor_acceptance as resources
import current_api_monitor_browser as browser
import current_api_monitor_process as files
import current_worker_restore_checks as checks
import strategy_overview_service_support as service
from process_database_support import RedactedEnvironment
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_stock_daily_live_pg import _instruments, _metadata, _published, _source_delta

from laicai.market import coverage, stock_dailies
from laicai.market.stock_daily_collection import _public_result
from laicai.market.stock_daily_contract import admit, evidence_digest
from laicai.market.stock_daily_models import StockDailyReceipt, StockDailySnapshot
from laicai.market.stock_daily_refresh_contract import KEYS, decode_record
from laicai.market.stock_daily_review import INSTRUMENT_ID, REVIEW_HASH, SOURCE_ID
from laicai.market.summary_contract import MarketSummaries, utc
from laicai.platform.config import Settings

ROOT = Path(__file__).resolve().parents[2]
FLAGS = (
    "LAICAI_MARKET_TCP_BASELINE",
    "LAICAI_E2E_DATABASE_ISOLATED",
    "LAICAI_STOCK_DAILY_SOURCE_LIVE",
)
ADMIN = "LAICAI_MARKET_TCP_BASELINE_TEST_ADMIN_URL"
ADMIN_DATABASE = "laicai_test_market_tcp_baseline_admin"
ORIGIN = service.ORIGIN
HEAD = service.HEAD
GATES = service.GATES
DAILY = "/api/v1/instruments/XSHG:600519/stock-daily"
HTTP_PATHS = (
    "/api/v1/instruments?asset_type=stock",
    "/api/v1/market-summaries",
    DAILY,
)
UNKNOWN = "MARKET_TCP_BASELINE_OUTCOME_UNCONFIRMED"
PRESERVE = (
    service.PRESERVE
    | resources.PRESERVE_ERRORS
    | frozenset({UNKNOWN, "STOCK_DAILY_CLEANUP_UNCONFIRMED"})
)
MAX_HTTP = 4 * 1024 * 1024
CLI_SECONDS = 60
BROWSER_SECONDS = 420


class Rejected(RuntimeError):
    def __init__(self, suffix):
        self.code = "MARKET_TCP_BASELINE_" + suffix
        super().__init__(self.code)


class OutcomeUnconfirmed(RuntimeError):
    def __init__(self):
        self.code = UNKNOWN
        super().__init__(UNKNOWN)


def require(condition, suffix):
    if not condition:
        raise Rejected(suffix)


def unknown(error):
    pending, seen = [error], set()
    while pending:
        item = pending.pop()
        if id(item) in seen or len(seen) >= 64:
            return True
        seen.add(id(item))
        code = vars(item).get("code")
        if type(code) is str and code in PRESERVE:
            return True
        if isinstance(item, BaseExceptionGroup):
            pending.extend(item.exceptions)
        pending.extend(link for link in (item.__cause__, item.__context__) if link is not None)
    return False


def final_failure(primary, cleanup):
    errors = ([primary] if primary is not None else []) + list(cleanup)
    for error in errors:
        if unknown(error):
            code = vars(error).get("code")
            return error if type(code) is str and code in PRESERVE else OutcomeUnconfirmed()
    return errors[0] if errors else None


def safe_reason(error):
    if unknown(error):
        return UNKNOWN
    # Only statically enumerated codes, never an arbitrary prefix/string(error).
    allowed = {
        "STOCK_DAILY_REFRESH_STATE_INVALID",
        "STOCK_DAILY_REFRESH_CLOCK_INVALID",
    } | {
        "MARKET_TCP_BASELINE_" + suffix
        for suffix in (
            "ADMIN_INVALID",
            "API_ENV_INVALID",
            "ASSETS_CHANGED",
            "ASSETS_INVALID",
            "BROWSER_BYTES_INVALID",
            "BROWSER_CACHE_INVALID",
            "BROWSER_CLOCK_INVALID",
            "BROWSER_DOCUMENT_REUSED",
            "BROWSER_FAILED",
            "BROWSER_METRICS_INVALID",
            "BROWSER_PNG_INVALID",
            "BROWSER_PROOF_INVALID",
            "BROWSER_REQUEST_INVALID",
            "BROWSER_RESULTS_INVALID",
            "BROWSER_STATUS_INVALID",
            "BROWSER_SUMMARY_INVALID",
            "BROWSER_URL_INVALID",
            "CATALOG_INVALID",
            "CLI_ENV_INVALID",
            "CLI_NOT_PUBLISHED",
            "COVERAGE_INVALID",
            "DAILY_INVALID",
            "DATABASE_CHANGED",
            "HTTP_CLOCK_INVALID",
            "HTTP_INVALID",
            "HTTP_PATH_INVALID",
            "HTTP_READ_FAILED",
            "IDENTITY_INVALID",
            "LOCAL_HTTP_BUDGET_EXCEEDED",
            "LOG_INVALID",
            "METADATA_INVALID",
            "OPT_IN_REQUIRED",
            "OUTPUT_INVALID",
            "PATH_INVALID",
            "PERMISSION_INVALID",
            "PLATFORM_REQUIRED",
            "PREEXISTING_SOURCE",
            "PROCESS_FAILED",
            "PUBLICATION_INVALID",
            "RUNTIME_CHANGED",
            "SAMPLES_INVALID",
            "SCHEMA_INVALID",
            "SEQUENCE_CHANGED",
            "SUMMARY_INVALID",
        )
    }
    code = vars(error).get("code")
    return code if type(code) is str and code in allowed else "MARKET_TCP_BASELINE_FAILED"


def settings():
    require(all(os.environ.get(flag) == "1" for flag in FLAGS), "OPT_IN_REQUIRED")
    try:
        url = make_url(os.environ.get(ADMIN, ""))
        valid = (
            (url.drivername, url.host, url.port, url.username, url.database)
            == ("postgresql+psycopg", "127.0.0.1", 15432, "laicai", ADMIN_DATABASE)
            and bool(url.password)
            and not url.query
            and not any(key.upper().startswith("PG") for key in os.environ)
        )
    except Exception:
        valid = False
    require(valid, "ADMIN_INVALID")
    return Settings(
        database_url=SecretStr(os.environ[ADMIN]),
        static_dir=None,
        market_collection_enabled=False,
        fund_distributions_enabled=False,
        fund_profiles_enabled=False,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=False,
        stock_daily_display_enabled=False,
        incident_monitor_enabled=False,
        db_connect_timeout=3,
    )


def save(output, leaf, value, *, cap=16 * 1024 * 1024):
    return files.write_new(output / leaf, value, cap=cap)


def native_bytes(path):
    require(path.is_absolute(), "PATH_INVALID")
    path = files.local_path(path)
    if os.name == "nt" and not str(path).startswith("\\\\?\\"):
        path = Path("\\\\?\\" + str(path))
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        require(
            stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size <= MAX_HTTP,
            "BROWSER_BYTES_INVALID",
        )
        raw = stream.read(MAX_HTTP + 1)
        require(len(raw) == info.st_size, "BROWSER_BYTES_INVALID")
        return raw


def catalog(engine):
    value = checks.snapshot(engine)
    guard = value["protection_and_sequences"]
    require(
        (
            guard["schema_revision"],
            guard["table_count"],
            guard["triggers"]["count"],
            guard["sequences"]["count"],
        )
        == (HEAD, 69, 106, 13),
        "SCHEMA_INVALID",
    )
    return value


def cli_environment(lease):
    result = service.environment(lease)
    result.pop("LAICAI_STATIC_DIR", None)
    result.update(LAICAI_STOCK_DAILY_DISPLAY_ENABLED="1", PYTHONPATH=str(ROOT / "backend/src"))
    return result


class SafeOutput:
    """Discard arbitrary combined output; retain only production-closed CLI JSON."""

    def __init__(self):
        self.bytes_seen = 0
        self.results = []
        self.pending = bytearray()
        self.dropping = False
        self.opened = False

    def open(self, mode):
        require(mode == "xb" and not self.opened, "LOG_INVALID")
        self.opened = True
        return self

    def _line(self):
        if not self.dropping:
            try:
                value = files.strict_json(bytes(self.pending))
                unconfirmed = (
                    set(value) == {"status", "reason_code"}
                    and value.get("status") == "unconfirmed"
                    and value.get("reason_code")
                    in {
                        "STOCK_DAILY_LOGGING_UNAVAILABLE",
                        "STOCK_DAILY_COLLECTION_UNCONFIRMED",
                        "STOCK_DAILY_CLEANUP_UNCONFIRMED",
                    }
                )
                cleanup_unknown = (
                    set(value)
                    in (
                        {"status", "reason_code", "child_exit_confirmed"},
                        {
                            "status",
                            "reason_code",
                            "child_exit_confirmed",
                            "database_cleanup_confirmed",
                        },
                    )
                    and value.get("status") == "cleanup_unconfirmed"
                    and value.get("reason_code") == "STOCK_DAILY_CLEANUP_UNCONFIRMED"
                    and value.get("child_exit_confirmed") is False
                    and value.get("database_cleanup_confirmed", False) is False
                )
                if not (unconfirmed or cleanup_unknown):
                    value = _public_result(value)
            except Exception:
                pass
            else:
                if len(self.results) < 2:
                    self.results.append(value)
        self.pending.clear()
        self.dropping = False

    def write(self, data):
        self.bytes_seen += len(data)
        for byte in data:
            if byte == 10:
                self._line()
            elif not self.dropping:
                if len(self.pending) < 32768:
                    self.pending.append(byte)
                else:
                    self.pending.clear()
                    self.dropping = True
        return len(data)

    def flush(self):
        if self.pending or self.dropping:
            self._line()

    def close(self):
        self.flush()


def run_owned(command, environment, output, label, seconds, receipt):
    """Observe the existing Job's original direct handles; no new process framework."""
    original_spawn, original_poll, original_wait = (
        browser._spawn_suspended,
        browser._Process.poll,
        browser._Process.wait,
    )
    original_stop, original_job = browser._Process.terminate, browser._Job
    evidence = {"started_at": service.now(), "budget_seconds": seconds, "command": command}
    receipt[label] = evidence
    pids, polls, waits, active = [], [], [], []
    forced = False
    log = SafeOutput()

    def spawn(*args):
        value = original_spawn(*args)
        pids.append(value.pid)
        return value

    def poll(self):
        value = original_poll(self)
        if value is not None and not polls:
            polls.append({"pid": self.pid, "exit_code": value, "after_termination": forced})
        return value

    def wait(self, timeout):
        value = original_wait(self, timeout)
        waits.append({"pid": self.pid, "exit_code": value})
        return value

    def stop(self):
        nonlocal forced
        forced = True
        return original_stop(self)

    class Job(original_job):
        def terminate(self):
            nonlocal forced
            forced = True
            return super().terminate()

        def close(self):
            if self.handle:
                active.append(self.active())
            return super().close()

    failure = None
    with (
        patch.object(browser, "_spawn_suspended", spawn),
        patch.object(browser._Process, "poll", poll),
        patch.object(browser._Process, "wait", wait),
        patch.object(browser._Process, "terminate", stop),
        patch.object(browser, "_Job", Job),
    ):
        try:
            evidence["runner_exit_code"] = browser._execute(command, environment, log, seconds)
        except BaseException as error:
            failure = error
    evidence.update(
        finished_at=service.now(),
        direct_pids=pids,
        poll_exits=polls,
        wait_exits=waits,
        job_active_at_close=active,
        termination_requested=forced,
        discarded_output_bytes=log.bytes_seen,
        public_cli_results=log.results,
    )
    clean = (
        len(pids) == len(polls) == len(waits) == 1
        and active == [0]
        and not forced
        and pids[0] == polls[0]["pid"] == waits[0]["pid"]
        and polls[0]["exit_code"] == waits[0]["exit_code"]
    )
    evidence["cleanup_confirmed"] = clean
    original_unknown = (
        final_failure(failure, []) if failure is not None and unknown(failure) else None
    )
    try:
        save(output, label + "-process.json", evidence)
    except BaseException:
        if original_unknown is not None:
            raise original_unknown from None
        if label == "source-cli" or not clean or (failure is not None and unknown(failure)):
            raise OutcomeUnconfirmed() from None
        raise
    if original_unknown is not None:
        raise original_unknown from None
    if not clean or (failure is not None and unknown(failure)):
        raise OutcomeUnconfirmed() from None
    if failure is not None:
        # A failed CLI can have committed before its final output/cleanup failed.
        if label == "source-cli":
            raise OutcomeUnconfirmed() from None
        raise Rejected("BROWSER_FAILED") from None
    if label == "source-cli":
        # Any nonzero/missing output may follow a committed publication. The
        # lease sees a TOP instance preserve code, not an ordinary assertion.
        if evidence.get("runner_exit_code") != 0 or len(log.results) != 1:
            raise OutcomeUnconfirmed() from None
        if log.results[0].get("status") in {"busy", "not_due"}:
            raise Rejected("CLI_NOT_PUBLISHED")
        if log.results[0].get("status") != "published":
            raise OutcomeUnconfirmed() from None
    require(evidence.get("runner_exit_code") == 0, "PROCESS_FAILED")
    return evidence


def prepare_stock(engine, lease, output, receipt):
    resources.quiesce(engine)
    before, old_instruments, old_metadata = catalog(engine), _instruments(engine), _metadata(engine)
    save(output, "catalog-before-source.json", before)
    save(output, "metadata-before-source.json", old_metadata)
    save(output, "instruments-before-source.json", old_instruments)
    require(not any(key in old_metadata for key in KEYS), "PREEXISTING_SOURCE")
    env = cli_environment(lease)
    require(
        env["LAICAI_STOCK_DAILY_DISPLAY_ENABLED"] == "1"
        and all(env[key] == "0" for key in GATES if key != "LAICAI_STOCK_DAILY_DISPLAY_ENABLED"),
        "CLI_ENV_INVALID",
    )
    command = [
        str(ROOT / "backend/.venv/Scripts/python.exe"),
        "-m",
        "laicai.market.stock_daily_collection",
        "--once",
    ]
    evidence = run_owned(command, env, output, "source-cli", CLI_SECONDS, receipt)
    published = evidence["public_cli_results"][0]
    receipt["stage"] = "source-publication-verification"
    try:
        raw, daily = _published(engine, published, evidence["started_at"], evidence["finished_at"])
    except BaseException:
        raise OutcomeUnconfirmed() from None
    # Archive admitted original input immediately. Later oracle failures must not
    # erase the batch that the independent publication verifier already checked.
    receipt["source_input_sha256"] = save(
        output, "source-collection.private.json", raw, cap=2 * 1024 * 1024
    )
    receipt["source_publication_sha256"] = save(output, "source-publication.json", published)
    receipt["stage"] = "source-delta-and-refresh-verification"
    resources.quiesce(engine)
    after, new_instruments, new_metadata = catalog(engine), _instruments(engine), _metadata(engine)
    save(output, "catalog-after-source.json", after)
    save(output, "metadata-after-source.json", new_metadata)
    save(output, "instruments-after-source.json", new_instruments)
    _source_delta(before, after, old_instruments, new_instruments)
    require(before["logical"]["schema"] == after["logical"]["schema"], "SEQUENCE_CHANGED")
    require(set(new_metadata) == set(old_metadata) | set(KEYS), "METADATA_INVALID")
    require(
        all(new_metadata[key] == value for key, value in old_metadata.items()), "METADATA_INVALID"
    )
    record = decode_record({key: new_metadata[key] for key in KEYS})
    require(
        record.outcome == "published"
        and record.snapshot_id == published["snapshot_id"]
        and record.receipt_id == published["receipt_id"]
        and record.failures == 0
        and utc(evidence["started_at"])
        <= record.attempt
        <= utc(daily["receipt"]["started_at"])
        <= utc(daily["receipt"]["completed_at"])
        <= utc(daily["receipt"]["recorded_at"])
        <= record.success
        == record.finished
        <= utc(evidence["finished_at"]),
        "PUBLICATION_INVALID",
    )
    with Session(engine, autoflush=False) as session:
        require(
            len(list(session.scalars(select(StockDailySnapshot))))
            == len(list(session.scalars(select(StockDailyReceipt))))
            == 1,
            "PUBLICATION_INVALID",
        )
    batch = admit(raw, now=utc(daily["receipt"]["recorded_at"]))
    return daily, batch, after


def validate_daily(value, expected, batch, lower, upper):
    require(type(value) is dict and set(value) == set(expected), "DAILY_INVALID")
    require(
        all(value[key] == expected[key] for key in expected if key != "coverage"), "DAILY_INVALID"
    )
    checked = utc(value["coverage"]["checked_at"])
    require(utc(lower) <= checked <= utc(upper), "HTTP_CLOCK_INVALID")
    fact, saved = value["snapshot"]["fact"], value["receipt"]
    wanted = coverage.build_coverage(
        stock_dailies._calendar(batch),
        [date.fromisoformat(row["date"]) for row in fact["rows"]],
        checked,
        anchor={
            "kind": "stock",
            "instrument_id": INSTRUMENT_ID,
            "snapshot_id": value["snapshot"]["id"],
            "receipt_id": saved["id"],
            "receipt_ordinal": saved["ordinal"],
        },
        sealed_hash=fact["calendar"]["raw_hash"],
        delay=coverage.REAL_DELAY,
    )
    require(value["coverage"] == wanted, "COVERAGE_INVALID")
    return value


def validate_response(path, value, expected, batch, lower, upper):
    if path == DAILY:
        return validate_daily(value, expected, batch, lower, upper)
    if path == HTTP_PATHS[0]:
        require(
            type(value) is dict
            and set(value) == {"items", "catalog_source"}
            and value["catalog_source"] == "registered_catalog"
            and len(value["items"]) == 1,
            "CATALOG_INVALID",
        )
        item = value["items"][0]
        require(
            item["id"] == INSTRUMENT_ID
            and item["verification_status"] == "verified"
            and item["capabilities"]["daily_bars"]["status"] == "available"
            and all(
                item["capabilities"][key]["status"] == "disabled"
                for key in ("research", "simulation")
            ),
            "PERMISSION_INVALID",
        )
        return value
    require(path == HTTP_PATHS[1], "HTTP_PATH_INVALID")
    parsed = MarketSummaries.model_validate(value)
    require(utc(lower) <= parsed.checked_at <= utc(upper), "HTTP_CLOCK_INVALID")
    etf, stock = parsed.items
    row, saved = expected["snapshot"]["fact"]["rows"][-1], expected["receipt"]
    require(
        etf.instrument.id == "XSHG:510300"
        and etf.availability == "not_collected"
        and etf.quote is None
        and stock.instrument.id == INSTRUMENT_ID
        and stock.availability == "ready"
        and stock.quote is not None
        and stock.quote.price == row["close"]
        and stock.quote.trading_date.isoformat() == row["date"]
        and stock.quote.trade_status == row["trade_status"]
        and stock.quote.comparison.reference_price == row["preclose"]
        and stock.quote.received_at == utc(saved["completed_at"])
        and stock.quote.recorded_at == utc(saved["recorded_at"])
        and stock.quote.anchors.snapshot_id == expected["snapshot"]["id"]
        and stock.quote.anchors.receipt_id == saved["id"]
        and stock.quote.anchors.receipt_ordinal == saved["ordinal"]
        and stock.quote.anchors.row_hash == row["raw_hash"],
        "SUMMARY_INVALID",
    )
    return value


def read_http(output, label, path):
    require(path in HTTP_PATHS, "HTTP_PATH_INVALID")
    connection = http.client.HTTPConnection("127.0.0.1", 8046, timeout=4)
    lower = datetime.now(UTC)
    started = perf_counter()
    record = {
        "path": path,
        "started_at": lower.isoformat(),
        "received_at": None,
        "seconds": None,
        "status": None,
        "cache_control": None,
        "content_type": None,
        "body_collected": False,
    }
    try:
        connection.connect()
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        record.update(
            status=response.status,
            cache_control=response.getheader("cache-control"),
            content_type=response.getheader("content-type"),
        )
        raw = response.read(MAX_HTTP + 1)
        record.update(seconds=perf_counter() - started, received_at=datetime.now(UTC).isoformat())
    except BaseException:
        record.update(
            seconds=perf_counter() - started,
            received_at=service.now(),
            reason_code="MARKET_TCP_BASELINE_HTTP_READ_FAILED",
        )
        save(output, label + ".http.json", record)
        raise Rejected("HTTP_READ_FAILED") from None
    finally:
        try:
            connection.close()
        except BaseException:
            raise OutcomeUnconfirmed() from None
    try:
        if response.status == 200 and 0 < len(raw) <= MAX_HTTP:
            leaf = label + ".body.json"
            with (output / leaf).open("xb") as stream:
                require(stream.write(raw) == len(raw), "OUTPUT_INVALID")
            record.update(
                body_collected=True,
                body_file=leaf,
                bytes=len(raw),
                sha256=hashlib.sha256(raw).hexdigest(),
            )
    finally:
        save(output, label + ".http.json", record)
    require(
        response.status == 200
        and record["body_collected"]
        and record["cache_control"] == "no-store"
        and (record["content_type"] or "").split(";")[0].strip() == "application/json",
        "HTTP_INVALID",
    )
    return files.strict_json(raw), record


def statistics(samples):
    require(
        len(samples) == 20
        and all(type(x) is float and math.isfinite(x) and x >= 0 for x in samples),
        "SAMPLES_INVALID",
    )
    ordered = sorted(samples)
    return {"count": 20, "samples_seconds": samples, "p95_seconds": ordered[18], "p95_rank": 19}


def measure_http(output, expected, batch, receipt):
    latest, groups = None, {}
    receipt["http"] = groups
    for index, path in enumerate(HTTP_PATHS):
        records, samples = [], []
        groups[path] = {"requests": records}
        for ordinal in range(23):
            value, record = read_http(output, f"http-{index}-{ordinal:02d}", path)
            validate_response(
                path, value, expected, batch, record["started_at"], record["received_at"]
            )
            record["warmup"] = ordinal < 3
            records.append(record)
            if ordinal >= 3:
                samples.append(record["seconds"])
            if path == DAILY:
                latest = value
        groups[path] = {
            **statistics(samples),
            "requests": records,
            "local_p95_below_one_second": sorted(samples)[18] < 1,
        }
    receipt["http"] = groups
    save(output, "http-measurements.json", groups)
    require(
        all(group["local_p95_below_one_second"] for group in groups.values()),
        "LOCAL_HTTP_BUDGET_EXCEEDED",
    )
    return latest


def manifest(runtime, assets, daily, batch):
    return {
        "contract": "market-service-performance/v1",
        "api_origin": ORIGIN,
        "created_at": service.now(),
        "runtime": runtime,
        "assets": assets,
        "stock_daily": daily,
        "source_provenance": {
            "kind": "normal-stock-daily-cli-once",
            "source_id": SOURCE_ID,
            "source_review_hash": REVIEW_HASH,
            "evidence_digest": evidence_digest(batch),
        },
    }


def browser_environment(output, manifest_path, manifest_hash):
    environment = RedactedEnvironment(
        {key: value for key, value in os.environ.items() if key.upper() in service.OS_KEYS}
    )
    system = Path(os.environ["SYSTEMROOT"]) / "System32"
    environment.update(
        COMSPEC=str(system / "cmd.exe"),
        PATH=str(system) + os.pathsep + str(browser.NODE.parent),
        CI="1",
        NO_COLOR="1",
        LAICAI_MARKET_TCP_BASELINE_E2E="1",
        LAICAI_E2E_DATABASE_ISOLATED="1",
        LAICAI_MARKET_TCP_BASELINE_MANIFEST=str(manifest_path),
        LAICAI_MARKET_TCP_BASELINE_MANIFEST_SHA256=manifest_hash,
        LAICAI_MARKET_TCP_BASELINE_OUTPUT=str(output / "ui"),
    )
    return environment


def browser_nodes(output):
    root = output / "ui"
    xml = ElementTree.parse(root / "junit.xml").getroot()
    require(len(list(xml.iter("testcase"))) == 4, "BROWSER_RESULTS_INVALID")
    require(
        not any(list(xml.iter(kind)) for kind in ("failure", "error", "skipped")),
        "BROWSER_RESULTS_INVALID",
    )
    report = files.strict_json((root / "results.json").read_bytes())

    def nodes(suite):
        for child in suite.get("suites", []):
            yield from nodes(child)
        for spec in suite.get("specs", []):
            yield from spec["tests"]

    actual = list(nodes(report))
    require(
        len(actual) == 4
        and {node["projectName"] for node in actual} == set(browser.PROJECTS)
        and not report.get("errors")
        and all(
            node["status"] == "expected"
            and node["expectedStatus"] == "passed"
            and len(node["results"]) == 1
            and node["results"][0]["status"] == "passed"
            and type(node["results"][0]["retry"]) is int
            and node["results"][0]["retry"] == 0
            and not node["results"][0].get("errors")
            for node in actual
        ),
        "BROWSER_RESULTS_INVALID",
    )
    return report


def _raw_response(value):
    encoded = value["raw_base64"]
    require(type(encoded) is str and len(encoded) <= 6 * 1024 * 1024, "BROWSER_BYTES_INVALID")
    raw = base64.b64decode(encoded, validate=True)
    require(
        0 < len(raw) <= MAX_HTTP
        and base64.b64encode(raw).decode() == encoded
        and hashlib.sha256(raw).hexdigest() == value["sha256"],
        "BROWSER_BYTES_INVALID",
    )
    return raw


def _market_url(url):
    parsed = urlsplit(url)
    legal = {
        "page": "market",
        "market_experiment_scope": "real",
        "market_experiment_instrument": INSTRUMENT_ID,
        "market_observation_scope": "real",
        "market_observation_instrument": INSTRUMENT_ID,
        "market_observation_kind": "fixed",
    }
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    require(
        parsed.scheme + "://" + parsed.netloc == ORIGIN
        and parsed.path == "/"
        and not parsed.fragment
        and len(dict(pairs)) == len(pairs)
        and all(legal.get(key) == value for key, value in pairs)
        and all(
            dict(pairs).get(key) == legal[key]
            for key in ("page", "market_experiment_scope", "market_experiment_instrument")
        ),
        "BROWSER_URL_INVALID",
    )


def _allowed_request(path, query, assets):
    if path == "/":
        _market_url(ORIGIN + "/" + query)
        return True
    if path.lstrip("/") in assets:
        return query == ""
    if path in {
        "/api/v1/instruments",
        "/api/v1/market-categories",
        "/api/v1/watchlist",
        "/api/v1/market-summaries",
        "/api/v1/market-analysis-markers",
        DAILY,
        "/api/v1/instruments/XSHG:600519/overview",
        "/api/v1/instruments/XSHG:600519/stock-daily-refresh",
        "/api/v1/instruments/XSHG:600519/stock-profile",
        "/api/v1/instruments/XSHG:600519/stock-profile-refresh",
    }:
        return query == ""
    if path in {"/api/v1/system/scans", "/api/v1/system/incident-monitor"}:
        return query == "?scope=real"
    return path == "/api/v1/system/alerts" and query == "?scope=real&status=active&limit=20"


def _document(value, manifest, batch, lower, upper, representations):
    require(
        set(value)
        == {
            "contract",
            "cohort",
            "number",
            "status",
            "started_at",
            "finished_at",
            "href",
            "metrics",
            "http",
            "network",
            "cache_observation",
            "rejected",
            "page_errors",
            "request_failures",
        },
        "BROWSER_PROOF_INVALID",
    )
    require(
        value["contract"] == "market-service-document/v1"
        and value["status"] == "passed"
        and all(value[key] == [] for key in ("rejected", "page_errors", "request_failures")),
        "BROWSER_PROOF_INVALID",
    )
    first, last = utc(value["started_at"]), utc(value["finished_at"])
    require(lower <= first <= last <= upper, "BROWSER_CLOCK_INVALID")
    _market_url(value["href"])
    metrics = value["metrics"]
    require(
        metrics["done"] is True
        and metrics["failure"] is None
        and metrics["reduced_motion"] is False
        and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", metrics["document_id"])
        and 0
        < metrics["first_core_ms"]
        <= metrics["first_curve_pixels_ms"]
        <= metrics["chart_next_frame_ms"]
        < 8000
        and metrics["blue_pixels"] > 30
        and metrics["viewport"]["scroll_y"] == 0
        and metrics["navigation"]["type"]
        == ("navigate" if value["cohort"] == "cold" else "reload"),
        "BROWSER_METRICS_INVALID",
    )
    network = value["network"]
    require(type(network) is list and 0 < len(network) <= 256, "BROWSER_PROOF_INVALID")
    by_id = {row["request_id"]: row for row in network}
    require(len(by_id) == len(network), "BROWSER_PROOF_INVALID")
    for row in network:
        url = urlsplit(row["url"])
        require(
            url.scheme + "://" + url.netloc == ORIGIN
            and not url.username
            and not url.password
            and row["method"] == "GET"
            and not row["from_service_worker"]
            and not row["failed"]
            and _allowed_request(
                unquote(url.path), "?" + url.query if url.query else "", manifest["assets"]
            ),
            "BROWSER_REQUEST_INVALID",
        )
    daily_count = catalog_count = byte_count = 0
    actual_assets, cold_seals = {}, {}
    require(type(value["http"]) is list and 0 < len(value["http"]) <= 128, "BROWSER_PROOF_INVALID")
    for index, row in enumerate(value["http"], 1):
        require(
            set(row)
            == {
                "id",
                "path",
                "query",
                "method",
                "requested_at",
                "received_at",
                "browser_status",
                "wire_status",
                "headers",
                "capture",
                "sha256",
                "raw_base64",
                "bytes",
                "cdp_request_id",
            },
            "BROWSER_PROOF_INVALID",
        )
        require(
            row["id"] == index
            and row["method"] == "GET"
            and _allowed_request(row["path"], row["query"], manifest["assets"])
            and first <= utc(row["requested_at"]) <= utc(row["received_at"]) <= last,
            "BROWSER_REQUEST_INVALID",
        )
        original = by_id[row["cdp_request_id"]]
        parsed = urlsplit(original["url"])
        require(
            unquote(parsed.path) == row["path"]
            and ("?" + parsed.query if parsed.query else "") == row["query"]
            and original["wire_status"] == row["wire_status"],
            "BROWSER_REQUEST_INVALID",
        )
        api = row["path"].startswith("/api/")
        name = "index.html" if row["path"] == "/" else row["path"].lstrip("/")
        previous = representations.get(name)
        if row["wire_status"] is None and (
            original["has_extra_info"] is True or original["served_from_cache"] is True
        ):
            # Chromium may omit ExtraInfo on a genuine in-memory reload. This
            # does not turn a missing wire status into 200 or 304: admit only
            # actual representation bytes bound to this pair's completed cold.
            require(
                value["cohort"] == "primed_reload"
                and not api
                and row["path"].startswith("/assets/")
                and row["query"] == ""
                and name in manifest["assets"]
                and original["served_from_cache"] is True
                and type(original["response_status"]) is int
                and original["response_status"] == 200
                and type(row["browser_status"]) is int
                and row["browser_status"] == 200
                and type(original["encoded_data_length"]) in (int, float)
                and original["encoded_data_length"] == 0
                and original["from_service_worker"] is False
                and original["from_prefetch_cache"] is False
                and type(previous) is tuple
                and len(previous) == 2
                and previous[0] == row["sha256"] == manifest["assets"][name]
                and row["capture"] == "cache_representation_bytes",
                "BROWSER_CACHE_INVALID",
            )
        if api:
            require(
                row["headers"].get("cache-control") == "no-store"
                and row["wire_status"] != 304
                and not any(
                    original[key]
                    for key in ("served_from_cache", "from_disk_cache", "from_prefetch_cache")
                ),
                "BROWSER_CACHE_INVALID",
            )
        status = row["wire_status"] if row["wire_status"] is not None else row["browser_status"]
        if status != 200:
            require(
                row["capture"] == "non_success_headers_only"
                and all(row[key] is None for key in ("sha256", "raw_base64", "bytes")),
                "BROWSER_BYTES_INVALID",
            )
            if status == 304:
                name = "index.html" if row["path"] == "/" else row["path"].lstrip("/")
                previous = representations.get(name)
                require(
                    value["cohort"] == "primed_reload"
                    and previous is not None
                    and previous[0] == manifest["assets"].get(name)
                    and bool(previous[1])
                    and (original["wire_headers"].get("etag") or row["headers"].get("etag"))
                    == previous[1]
                    and previous[1] in original["request_headers"].get("if-none-match", ""),
                    "BROWSER_CACHE_INVALID",
                )
                actual_assets[name] = previous[0]
            else:
                require(
                    status in {403, 404, 503}
                    and row["path"]
                    in {
                        "/api/v1/instruments/XSHG:600519/overview",
                        "/api/v1/instruments/XSHG:600519/stock-profile",
                        "/api/v1/instruments/XSHG:600519/stock-profile-refresh",
                        "/api/v1/instruments/XSHG:600519/stock-daily-refresh",
                        "/api/v1/system/scans",
                        "/api/v1/system/incident-monitor",
                        "/api/v1/system/alerts",
                    },
                    "BROWSER_STATUS_INVALID",
                )
            continue
        require(
            row["browser_status"] == 200
            and row["capture"] in {"success_bytes", "cache_representation_bytes"},
            "BROWSER_BYTES_INVALID",
        )
        raw = _raw_response(row)
        require(type(row["bytes"]) is int and row["bytes"] == len(raw), "BROWSER_BYTES_INVALID")
        byte_count += len(raw)
        require(byte_count <= 8 * 1024 * 1024, "BROWSER_BYTES_INVALID")
        if api:
            require(
                row["capture"] == "success_bytes"
                and row["headers"].get("content-type", "").split(";")[0].strip()
                == "application/json",
                "BROWSER_BYTES_INVALID",
            )
            body = files.strict_json(raw)
            if row["path"] == DAILY:
                daily_count += 1
                validate_daily(
                    body, manifest["stock_daily"], batch, row["requested_at"], row["received_at"]
                )
            elif row["path"] == "/api/v1/instruments":
                catalog_count += 1
                require(
                    {item["id"] for item in body["items"]} == {INSTRUMENT_ID, "XSHG:510300"},
                    "CATALOG_INVALID",
                )
                selected = {
                    **body,
                    "items": [item for item in body["items"] if item["id"] == INSTRUMENT_ID],
                }
                validate_response(
                    HTTP_PATHS[0],
                    selected,
                    manifest["stock_daily"],
                    batch,
                    row["requested_at"],
                    row["received_at"],
                )
        else:
            name = "index.html" if row["path"] == "/" else row["path"].lstrip("/")
            require(manifest["assets"].get(name) == row["sha256"], "ASSETS_CHANGED")
            actual_assets[name] = row["sha256"]
            if row["wire_status"] == 200 and row["capture"] == "success_bytes":
                cold_seals[name] = (row["sha256"], row["headers"].get("etag"))
    require(
        daily_count == catalog_count == 1
        and "index.html" in actual_assets
        and any(name.endswith(".js") for name in actual_assets)
        and any(name.endswith(".css") for name in actual_assets),
        "BROWSER_PROOF_INVALID",
    )
    if value["cohort"] == "cold":
        representations.update(cold_seals)
    return metrics


def verify_browser(output, manifest, manifest_hash, batch, observed):
    browser_nodes(output)
    require(browser.asset_manifest() == manifest["assets"], "ASSETS_CHANGED")
    proofs = list((output / "ui/browser").glob("*/market-tcp-baseline-proof.json"))
    require(len(proofs) == 4, "BROWSER_PROOF_INVALID")
    projects, document_ids, origins = set(), set(), set()
    screenshots = 0
    lower, upper = utc(observed["started_at"]), utc(observed["finished_at"])
    for path in proofs:
        value = files.strict_json(files.read_bounded(path, 1024 * 1024))
        require(
            set(value)
            == {
                "contract",
                "status",
                "project",
                "manifest_sha256",
                "browser_version",
                "viewport",
                "started_at",
                "finished_at",
                "runtime",
                "bootstrap",
                "assets",
                "samples",
                "screenshots",
                "summary",
                "rejected",
                "page_errors",
                "request_failures",
                "limits",
                "seal",
            },
            "BROWSER_PROOF_INVALID",
        )
        project = value["project"]
        require(project in browser.PROJECTS and project not in projects, "BROWSER_PROOF_INVALID")
        projects.add(project)
        width, height = browser.PROJECTS[project]
        require(
            value["contract"] == "market-service-browser-proof/v1"
            and value["status"] == "passed"
            and value["manifest_sha256"] == manifest_hash
            and value["runtime"] == manifest["runtime"]
            and value["assets"] == manifest["assets"]
            and value["viewport"] == {"width": width, "height": height}
            and value["seal"]
            == {
                "runner_status_at_seal": "passed",
                "error_count": 0,
                "body_assertions_completed": True,
            }
            and all(value[key] == [] for key in ("rejected", "page_errors", "request_failures"))
            and bool(value["browser_version"])
            and bool(value["limits"]),
            "BROWSER_PROOF_INVALID",
        )
        first, last = utc(value["started_at"]), utc(value["finished_at"])
        require(lower <= first <= last <= upper, "BROWSER_CLOCK_INVALID")
        bootstrap = value["bootstrap"]
        require(
            set(bootstrap) == {"path", "status", "headers", "sha256", "raw_base64"}
            and bootstrap["path"] == "/api/v1/runtime"
            and bootstrap["status"] == 200
            and bootstrap["headers"].get("cache-control") == "no-store"
            and files.strict_json(_raw_response(bootstrap)) == manifest["runtime"],
            "BROWSER_PROOF_INVALID",
        )
        require(len(value["samples"]) == 5, "BROWSER_PROOF_INVALID")
        metrics_by_cohort = {"cold": [], "primed_reload": []}
        for number, sample in enumerate(value["samples"], 1):
            require(
                set(sample) == {"number", "cold", "primed_reload"} and sample["number"] == number,
                "BROWSER_PROOF_INVALID",
            )
            representations = {}
            for cohort, prefix in (("cold", "c"), ("primed_reload", "w")):
                descriptor = sample[cohort]
                require(
                    set(descriptor) == {"file", "sha256"}
                    and descriptor["file"] == f"{prefix}{number}.json",
                    "BROWSER_PROOF_INVALID",
                )
                raw = files.read_bounded(path.parent / descriptor["file"], 16 * 1024 * 1024)
                require(
                    hashlib.sha256(raw).hexdigest() == descriptor["sha256"], "BROWSER_BYTES_INVALID"
                )
                document = files.strict_json(raw)
                require(
                    document["number"] == number and document["cohort"] == cohort,
                    "BROWSER_PROOF_INVALID",
                )
                metrics = _document(document, manifest, batch, first, last, representations)
                require(
                    metrics["document_id"] not in document_ids
                    and metrics["time_origin"] not in origins,
                    "BROWSER_DOCUMENT_REUSED",
                )
                document_ids.add(metrics["document_id"])
                origins.add(metrics["time_origin"])
                metrics_by_cohort[cohort].append(metrics)
        for cohort, metrics in metrics_by_cohort.items():
            for public, field in (
                ("core", "first_core_ms"),
                ("first_curve", "first_curve_pixels_ms"),
                ("next_frame", "chart_next_frame_ms"),
            ):
                ordered = sorted(item[field] for item in metrics)
                require(
                    value["summary"][cohort][public]
                    == {
                        "count": 5,
                        "median_ms": ordered[2],
                        "p95_nearest_rank": 5,
                        "p95_ms": ordered[4],
                        "all_within_3s": all(item <= 3000 for item in ordered),
                    },
                    "BROWSER_SUMMARY_INVALID",
                )
        require(
            len(value["screenshots"]) == 2
            and {item["name"] for item in value["screenshots"]} == {"c1.png", "w1.png"},
            "BROWSER_PROOF_INVALID",
        )
        for item in value["screenshots"]:
            require(
                set(item) == {"name", "sha256", "bytes", "width", "height"}, "BROWSER_PROOF_INVALID"
            )
            raw = native_bytes((path.parent / item["name"]).resolve())
            require(
                24 <= len(raw) <= MAX_HTTP
                and raw.startswith(b"\x89PNG\r\n\x1a\n")
                and len(raw) == item["bytes"]
                and hashlib.sha256(raw).hexdigest() == item["sha256"]
                and (int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big"))
                == (item["width"], item["height"])
                == (width, height),
                "BROWSER_PNG_INVALID",
            )
            screenshots += 1
    require(
        len(document_ids) == len(origins) == 40 and projects == set(browser.PROJECTS),
        "BROWSER_PROOF_INVALID",
    )
    return {
        "status": "passed",
        "projects": sorted(projects),
        "documents": 40,
        "screenshots_digest_verified": screenshots,
        "pixels_visually_reviewed": 0,
    }
