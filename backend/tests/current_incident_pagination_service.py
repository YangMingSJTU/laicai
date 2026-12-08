"""Opt-in current-head normal8046 incident pagination; import/help perform no IO.

Business clocks are explicitly historical TEST inputs. SQL capture, delivery,
normal API and browser clocks stay real. This does not prove natural retries or
automatic delivery. The optional browser collaborator receives no database env.
"""

import argparse
import hashlib
import os
import re
import shutil
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import uuid4

import current_api_monitor_acceptance as resources
import current_api_monitor_browser as browser
import current_worker_restore_checks as catalog
import strategy_overview_service_support as support
from process_database_support import (
    RedactedEnvironment,
    isolated_process_database,
)
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from laicai.market.models import Instrument
from laicai.platform import incident_store, research_jobs, task_source_delivery
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.incident_schemas import AcknowledgeCommand, AcknowledgeReceipt, IncidentPage
from laicai.platform.incident_timeline_schemas import TimelinePage, consecutive
from laicai.platform.models import ResearchRun
from laicai.platform.task_source_delivery_models import PlatformTaskSourceDelivery
from laicai.platform.task_source_models import PlatformTaskSourceEvent
from laicai.platform.tasks import create_task_app

ROOT, ORIGIN, HEAD = support.ROOT, support.ORIGIN, support.HEAD
FLAGS = ("LAICAI_INCIDENT_PAGINATION_SERVICE_LIVE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN = "LAICAI_INCIDENT_PAGINATION_TEST_ADMIN_URL"
# Logical URL placeholder only: the existing lease connects to built-in
# postgres, never to this name, and creates only its owned random TEST database.
ADMIN_NAME = "laicai_test_incident_pagination_admin"
CONTRACT = "incident-pagination-service-acceptance/v1"
UNKNOWN = "INCIDENT_PAGINATION_CLEANUP_UNCONFIRMED"
COMMIT_UNKNOWN = "INCIDENT_PAGINATION_COMMIT_UNCONFIRMED"
PRESERVE = support.PRESERVE | resources.PRESERVE_ERRORS | {UNKNOWN, COMMIT_UNKNOWN}
MAX_HTTP = 4 * 1024 * 1024
MAX_ATTEMPTS = 6
WRITE_TABLES = frozenset(
    {
        "instruments",
        "research_runs",
        "research_attempts",
        "procrastinate_jobs",
        "procrastinate_events",
        "platform_task_source_events",
        "platform_task_source_deliveries",
        "platform_incidents",
        "platform_incident_events",
    }
)
LIST_PATH = "/api/v1/system/incidents"
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{1,2048}\Z")
ERRORS = frozenset(
    "INCIDENT_PAGINATION_" + suffix
    for suffix in (
        "OPT_IN_REQUIRED",
        "ADMIN_INVALID",
        "PLATFORM_REQUIRED",
        "OUTPUT_INVALID",
        "PATH_INVALID",
        "HTTP_INVALID",
        "WIRE_INVALID",
        "PREFIX_INVALID",
        "WRITER_INVALID",
        "DELIVERY_INVALID",
        "BOUNDARY_NOT_REACHED",
        "SCHEMA_INVALID",
        "FINANCIAL_CHANGED",
        "READ_CHANGED",
        "ACK_INVALID",
        "BROWSER_INVALID",
        "FAILED",
        "CLEANUP_UNCONFIRMED",
        "COMMIT_UNCONFIRMED",
    )
)


class Rejected(RuntimeError):
    def __init__(self, suffix):
        candidate = "INCIDENT_PAGINATION_" + suffix
        self.code = candidate if candidate in ERRORS else "INCIDENT_PAGINATION_FAILED"
        super().__init__(self.code)


def same(left, right):
    return support.files.json_bytes(left) == support.files.json_bytes(right)


def settings():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise Rejected("OPT_IN_REQUIRED")
    try:
        target = make_url(os.environ.get(ADMIN, ""))
        valid = (
            (target.drivername, target.host, target.port, target.username, target.database)
            == ("postgresql+psycopg", "127.0.0.1", 15432, "laicai", ADMIN_NAME)
            and bool(target.password)
            and not target.query
            and not any(key.upper().startswith("PG") for key in os.environ)
        )
    except Exception:
        valid = False
    if not valid:
        raise Rejected("ADMIN_INVALID") from None
    return Settings(
        database_url=SecretStr(os.environ[ADMIN]),
        static_dir=None,
        db_connect_timeout=3,
        market_collection_enabled=False,
        fund_distributions_enabled=False,
        fund_profiles_enabled=False,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=False,
        stock_daily_display_enabled=False,
        incident_monitor_enabled=False,
    )


def browser_environment():
    # Never pass the API/lease environment to a browser runner.
    environment = RedactedEnvironment(
        {
            key: os.environ[key]
            for key in (
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "LOCALAPPDATA",
                "APPDATA",
                "USERPROFILE",
            )
            if key in os.environ
        }
    )
    environment.update({FLAGS[1]: "1", "NO_COLOR": "1", "CI": "1"})
    environment["LAICAI_INCIDENT_PAGINATION_LIVE_E2E"] = "1"
    if os.name == "nt" and "SYSTEMROOT" in environment:
        environment["COMSPEC"] = str(Path(environment["SYSTEMROOT"]) / "System32/cmd.exe")
    return environment


def unknown(error):
    pending, seen = [error], set()
    while pending:
        item = pending.pop()
        if id(item) in seen:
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
    if any(unknown(error) for error in errors):
        return Rejected("CLEANUP_UNCONFIRMED")
    return errors[0] if errors else None


def safe_reason(error):
    code = vars(error).get("code")
    return code if type(code) is str and code in ERRORS else "INCIDENT_PAGINATION_FAILED"


def list_path(cursor=None):
    query = {"scope": "fixture", "status": "all", "limit": "20"}
    if cursor is not None:
        query["cursor"] = cursor
    return LIST_PATH + "?" + urlencode(query)


def timeline_path(row, watermark, cursor=None):
    query = {
        "scope": "fixture",
        "head_event_id": row["event_id"],
        "watermark": str(watermark),
        "limit": "20",
    }
    if cursor is not None:
        query["cursor"] = cursor
    return LIST_PATH + "/" + row["incident_id"] + "/events?" + urlencode(query)


def validate_path(path, method):
    if type(path) is not str or len(path) > 5000 or "#" in path:
        raise Rejected("PATH_INVALID")
    parsed = urlsplit(path)
    if parsed.scheme or parsed.netloc:
        raise Rejected("PATH_INVALID")
    try:
        pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        raise Rejected("PATH_INVALID") from None
    query = dict(pairs)
    if len(query) != len(pairs):
        raise Rejected("PATH_INVALID")
    if method == "POST":
        valid = (
            re.fullmatch(LIST_PATH + r"/[0-9a-f]{64}/acknowledgements", parsed.path) and not query
        )
    elif method == "GET" and parsed.path == LIST_PATH:
        valid = (
            set(query) in ({"scope", "status", "limit"}, {"scope", "status", "limit", "cursor"})
            and query.get("status") == "all"
        )
    elif method == "GET" and re.fullmatch(LIST_PATH + r"/[0-9a-f]{64}/events", parsed.path):
        valid = (
            set(query)
            in (
                {"scope", "head_event_id", "watermark", "limit"},
                {"scope", "head_event_id", "watermark", "limit", "cursor"},
            )
            and _HASH.fullmatch(query.get("head_event_id", ""))
            and re.fullmatch(r"[1-9][0-9]{0,15}", query.get("watermark", ""))
            and int(query["watermark"]) <= 9007199254740991
        )
    else:
        valid = False
    if method == "GET":
        valid = (
            valid
            and query.get("scope") == "fixture"
            and query.get("limit") == "20"
            and ("cursor" not in query or _TOKEN.fullmatch(query["cursor"]))
        )
    if not valid:
        raise Rejected("PATH_INVALID")


def http(output, leaf, path, *, command=None, expected_status=200, expected_code=None):
    method = "POST" if command is not None else "GET"
    validate_path(path, method)
    body = None
    headers = {"Accept": "application/json"}
    if command is not None:
        command = AcknowledgeCommand.model_validate(command).model_dump(mode="json")
        if command["scope"] != "fixture":
            raise Rejected("ACK_INVALID")
        body = support.files.json_bytes(command)
        headers.update({"Origin": ORIGIN, "Content-Type": "application/json"})
    connection = HTTPConnection("127.0.0.1", 8046, timeout=3)
    started = support.now()
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read(MAX_HTTP + 1)
        if (
            response.status != expected_status
            or not 0 < len(raw) <= MAX_HTTP
            or response.getheader("cache-control") != "no-store"
            or response.getheader("content-type", "").split(";")[0] != "application/json"
        ):
            raise Rejected("HTTP_INVALID")
        value = support.files.strict_json(raw)
        if expected_status != 200 and (
            type(value) is not dict
            or set(value) != {"detail"}
            or type(value["detail"]) is not dict
            or set(value["detail"]) != {"code", "message"}
            or value["detail"]["code"] != expected_code
        ):
            raise Rejected("HTTP_INVALID")
        support.save_bytes(output, leaf + ".json", raw)
        proof = {
            "method": method,
            "path": path,
            "status": response.status,
            "requested_at": started,
            "received_at": support.now(),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
        }
        support.save(output, leaf + "-http.json", proof)
        return value
    finally:
        connection.close()


def wire(value, model):
    try:
        result = model.model_validate(value)
        if not same(result.model_dump(mode="json"), value):
            raise ValueError
        return result
    except Exception:
        raise Rejected("WIRE_INVALID") from None


def validate_lists(pages, *, expected_ids=None):
    if not pages:
        raise Rejected("PREFIX_INVALID")
    first = wire(pages[0], IncidentPage)
    seen, cursors, rows = set(), set(), []
    for index, value in enumerate(pages):
        page = wire(value, IncidentPage)
        if (
            page.scope != "fixture"
            or (page.checked_at, page.watermark, page.counts, page.filtered_count)
            != (first.checked_at, first.watermark, first.counts, first.filtered_count)
            or (index < len(pages) - 1 and page.next_cursor is None)
            or len(page.items) != min(20, page.filtered_count - len(rows))
        ):
            raise Rejected("PREFIX_INVALID")
        for row in page.items:
            if (
                row.incident_id in seen
                or row.binding.source_scope != "fixture"
                or row.recorded_at > first.checked_at
                or row.version > first.watermark
            ):
                raise Rejected("PREFIX_INVALID")
            seen.add(row.incident_id)
            rows.append(row)
        if page.next_cursor:
            if page.next_cursor in cursors:
                raise Rejected("PREFIX_INVALID")
            cursors.add(page.next_cursor)
    if (
        pages[-1]["next_cursor"] is not None
        or len(rows) != first.filtered_count
        or (expected_ids is not None and seen != set(expected_ids))
        or rows
        != sorted(rows, key=lambda row: (row.first_detected_at, row.incident_id), reverse=True)
    ):
        raise Rejected("PREFIX_INVALID")
    counts = {
        "total": len(rows),
        "unacknowledged": sum(row.acknowledgement is None for row in rows),
        "acknowledged": sum(row.acknowledgement is not None for row in rows),
        "historical": sum(row.history_terminal for row in rows),
        **{
            state: sum(row.state == state for row in rows)
            for state in ("open", "waiting", "recovered", "closed", "unverified")
        },
    }
    if first.filtered_count != len(rows) or not same(first.counts.model_dump(mode="json"), counts):
        raise Rejected("PREFIX_INVALID")
    return rows


def validate_timeline(pages, parent, watermark):
    if not pages:
        raise Rejected("PREFIX_INVALID")
    first = wire(pages[0], TimelinePage)
    entries, cursors = [], set()
    for index, value in enumerate(pages):
        page = wire(value, TimelinePage)
        if (
            (
                page.scope,
                page.incident_id,
                page.head_event_id,
                page.checked_at,
                page.watermark,
                page.total_events,
            )
            != (
                "fixture",
                parent["incident_id"],
                parent["event_id"],
                first.checked_at,
                watermark,
                parent["version"],
            )
            or len(page.items) != min(20, page.total_events - len(entries))
            or (index < len(pages) - 1 and page.next_cursor is None)
        ):
            raise Rejected("PREFIX_INVALID")
        for entry in page.items:
            if not same(
                entry.record.binding.model_dump(mode="json"), parent["binding"]
            ) or not same(
                entry.record.first_detected_at.isoformat().replace("+00:00", "Z"),
                parent["first_detected_at"],
            ):
                raise Rejected("PREFIX_INVALID")
            if entries and not consecutive(entries[-1], entry):
                raise Rejected("PREFIX_INVALID")
            entries.append(entry)
        if page.next_cursor:
            if page.next_cursor in cursors:
                raise Rejected("PREFIX_INVALID")
            cursors.add(page.next_cursor)
    if (
        pages[-1]["next_cursor"] is not None
        or len(entries) != parent["version"]
        or entries[0].record.model_dump(mode="json") != parent
        or entries[-1].record.version != 1
    ):
        raise Rejected("PREFIX_INVALID")
    return entries


def snapshot(engine):
    value = catalog.snapshot(engine)
    guard = value["protection_and_sequences"]
    if (
        guard["schema_revision"],
        guard["table_count"],
        guard["triggers"]["count"],
        guard["sequences"]["count"],
    ) != (HEAD, 69, 106, 13):
        raise Rejected("SCHEMA_INVALID")
    for table in (
        "platform_security_audit_events",
        "stock_cash_evidence_snapshots",
        "stock_cash_evidence_receipts",
    ):
        if value["logical"].get(table) != {
            "count": 0,
            "sha256": hashlib.sha256(b"").hexdigest(),
        }:
            raise Rejected("SCHEMA_INVALID")
    for table, item in value["logical"].items():
        if table.startswith(("simulation_", "account_", "confirmation_")) or table in {
            "valuation_jobs",
            "comparison_jobs",
            "corporate_action_jobs",
            "decision_receipts",
            "observations",
            "data_snapshots",
            "bar_revisions",
            "snapshot_bars",
            "stock_daily_snapshots",
            "stock_daily_receipts",
        }:
            if item["count"] != 0:
                raise Rejected("FINANCIAL_CHANGED")
    return value


def readonly(engine, output, label, callback):
    before = snapshot(engine)
    support.save(output, label + "-before.json", before)
    result = callback()
    after = snapshot(engine)
    support.save(output, label + "-after.json", after)
    if not same(before, after):
        raise Rejected("READ_CHANGED")
    return result


def originals(engine):
    result = {}
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
        for table, key in (
            ("platform_task_source_events", "id"),
            ("platform_task_source_deliveries", "source_event_id"),
            ("platform_incident_events", "id"),
        ):
            result[table] = {
                str(row[key]): row
                for row in connection.scalars(text(f"SELECT to_jsonb(t) FROM public.{table} t"))
            }
    return result


def validate_original_prefix(before, after):
    if set(before) != set(after) or any(
        key not in after[table] or not same(row, after[table][key])
        for table, rows in before.items()
        for key, row in rows.items()
    ):
        raise Rejected("PREFIX_INVALID")


def sequence_runtime(engine, value):
    names = [item["name"] for item in value["protection_and_sequences"]["sequences"]["items"]]
    if len(names) != 13 or any(not re.fullmatch(r"[a-z_][a-z0-9_]*", name) for name in names):
        raise Rejected("SCHEMA_INVALID")
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        return {
            name: list(
                connection.execute(text(f'SELECT last_value,is_called FROM public."{name}"')).one()
            )
            for name in names
        }


def validate_write_delta(before, after, previous_sequences, next_sequences, allowed):
    if (
        not same(before["protection_and_sequences"], after["protection_and_sequences"])
        or set(before["logical"]) != set(after["logical"])
        or set(previous_sequences) != set(next_sequences)
    ):
        raise Rejected("SCHEMA_INVALID")
    for table, value in before["logical"].items():
        if table not in allowed and table != "schema" and value != after["logical"][table]:
            raise Rejected("FINANCIAL_CHANGED")
    old_schema, new_schema = before["logical"]["schema"], after["logical"]["schema"]
    if old_schema["trigger_count"] != new_schema["trigger_count"] or {
        key: value for key, value in old_schema["components"].items() if key != "sequences"
    } != {key: value for key, value in new_schema["components"].items() if key != "sequences"}:
        raise Rejected("SCHEMA_INVALID")
    for item in before["protection_and_sequences"]["sequences"]["items"]:
        owned = {owner["table"] for owner in item["owned_by"]}
        previous, following = previous_sequences[item["name"]], next_sequences[item["name"]]
        if (
            len(previous) != 2
            or len(following) != 2
            or any(
                type(state[0]) is not int or type(state[1]) is not bool
                for state in (previous, following)
            )
            or following[0] < previous[0]
            or previous[1]
            and not following[1]
        ):
            raise Rejected("SCHEMA_INVALID")
        if not owned or not owned <= allowed:
            if previous != following:
                raise Rejected("FINANCIAL_CHANGED")


def write_phase(engine, output, label, callback, allowed):
    before = snapshot(engine)
    previous = sequence_runtime(engine, before)
    support.save(output, label + "-before.json", {"catalog": before, "sequence_runtime": previous})
    try:
        result = callback()
    except (SQLAlchemyError, KeyboardInterrupt, SystemExit):
        raise Rejected("COMMIT_UNCONFIRMED") from None
    after = snapshot(engine)
    following = sequence_runtime(engine, after)
    support.save(output, label + "-after.json", {"catalog": after, "sequence_runtime": following})
    validate_write_delta(before, after, previous, following, allowed)
    return result


class FailingProvider:
    def __init__(self, source_id):
        self.source_id = source_id

    def windows(self, _now):
        return ()

    def fetch(self, _ticket):
        raise TimeoutError("ISOLATED_TEST_SOURCE_FAILURE")


def commit(session):
    try:
        session.commit()
    except BaseException:
        raise Rejected("COMMIT_UNCONFIRMED") from None


def prepare(engine, task, config):
    now = datetime.now(UTC)
    token = uuid4().hex
    instrument_id = "TEST:INCIDENT_PAGINATION_" + token[:20]
    business_start = now - timedelta(hours=2)
    spec = research_jobs.WindowSpec(
        instrument_id=instrument_id,
        source_id="test-pagination-" + token,
        source_evidence_hash="a" * 64,
        calendar_id="test-pagination-calendar-" + token,
        calendar_evidence_hash="b" * 64,
        decision_date=(business_start - timedelta(minutes=30)).date(),
        session_close=business_start - timedelta(minutes=30),
        window_start=business_start,
        window_end=business_start + timedelta(hours=5, minutes=30),
        data_mode="fixture",
    )
    provider = FailingProvider(spec.source_id)
    registry = {spec.source_id: provider}
    with Session(engine) as session:
        session.add(
            Instrument(
                id=instrument_id,
                symbol=token[:20],
                name="合成真实分页验收",
                venue="TEST",
                asset_type="etf",
                currency="CNY",
                timezone="UTC",
                verification_status="fixture",
                capabilities={},
            )
        )
        session.flush()
        run = research_jobs.create_run(session, spec, task, now=business_start, providers=registry)
        run_id = run.id
        commit(session)
    for attempt in range(1, 6):
        fail_next(engine, task, spec, run_id, attempt, registry)
    first_delivery, first_rows = deliver(engine, config)
    first_target = selected(first_rows, run_id)
    if len(first_rows) != 1:
        raise Rejected("WRITER_INVALID")
    blocked = []
    for _ in range(20):
        blocked.append(create_blocked(engine, task, spec))
    return {
        "instrument_id": instrument_id,
        "run_id": run_id,
        "blocked_run_ids": blocked,
        "spec": spec.model_dump(mode="json"),
        "business_clock": "historical_TEST_not_natural_retry",
        "prepared_at": support.now(),
        "first_delivery": first_delivery,
        "target_first_detected_at": first_target["first_detected_at"],
    }


def create_blocked(engine, task, spec):
    spec = spec.model_copy(update={"kind": "backfill", "request_key": uuid4().hex})
    with Session(engine) as session:
        run = research_jobs.create_run(session, spec, task, now=datetime.now(UTC), providers={})
        if (
            run.status != "blocked"
            or run.reason_code != "PROVIDER_NOT_REGISTERED"
            or run.attempt != 0
        ):
            raise Rejected("WRITER_INVALID")
        run_id = run.id
        commit(session)
    return run_id


def fail_next(engine, task, spec, run_id, number, registry):
    if type(number) is not int or not 1 <= number <= MAX_ATTEMPTS:
        raise Rejected("WRITER_INVALID")
    at = spec.window_start + (number - 1) * research_jobs.RETRY_INTERVAL
    if at >= datetime.now(UTC):
        raise Rejected("WRITER_INVALID")
    if number > 1:
        if research_jobs.scan_windows(engine, task, now=at, providers=registry) != 1:
            raise Rejected("WRITER_INVALID")
    with Session(engine) as session:
        row = session.get(ResearchRun, run_id)
        if row is None or row.attempt != number or row.status != "queued":
            raise Rejected("WRITER_INVALID")
        token = row.attempt_token
    research_jobs.execute_run(
        engine, run_id, number, token, providers=registry, clock=lambda: at + timedelta(seconds=1)
    )
    with Session(engine) as session:
        row = session.get(ResearchRun, run_id)
        if (
            row.status != "retry_wait"
            or row.reason_code != "SOURCE_TEMPORARILY_UNAVAILABLE"
            or row.observation_id is not None
            or row.snapshot_id is not None
        ):
            raise Rejected("WRITER_INVALID")


def deliver(engine, config):
    try:
        result = task_source_delivery.consume_once(engine, config, limit=100)
    except BaseException:
        # The consumer owns its commit; no returned result means no confirmed
        # commit acknowledgement, even if rollback may subsequently be attempted.
        raise Rejected("COMMIT_UNCONFIRMED") from None
    if (
        result["status"] != "recorded"
        or result["has_more"]
        or result["consumed"] < 1
        or result["consumed"] != result["observations"] + result["ignored"]
    ):
        raise Rejected("DELIVERY_INVALID")
    with Session(engine) as session:
        sources = set(session.scalars(select(PlatformTaskSourceEvent.id)))
        delivered = set(session.scalars(select(PlatformTaskSourceDelivery.source_event_id)))
        if sources != delivered:
            raise Rejected("DELIVERY_INVALID")
        _, rows = incident_store.read_rows(session, scope="fixture", checked_at=datetime.now(UTC))
    return result, [row.model_dump(mode="json") for row in rows]


def selected(rows, run_id):
    matches = [
        row
        for row in rows
        if row["snapshot"].get("task_transition", {}).get("source", {}).get("run_id") == run_id
    ]
    if len(matches) != 1 or matches[0]["version"] < 21:
        raise Rejected("BOUNDARY_NOT_REACHED")
    return matches[0]


def read_pages(output, first, path_for, prefix):
    pages = [first]
    while pages[-1]["next_cursor"] is not None:
        if len(pages) >= 4:
            raise Rejected("PREFIX_INVALID")
        pages.append(
            http(output, prefix + f"-{len(pages) + 1}", path_for(pages[-1]["next_cursor"]))
        )
    return pages


def validate_ack_append(before, after, old_sequences, new_sequences, receipt, command):
    validate_original_prefix(before, after)
    name = "platform_incident_events"
    if set(after[name]) - set(before[name]) != {receipt["event_id"]} or any(
        not same(before[table], after[table]) for table in before if table != name
    ):
        raise Rejected("ACK_INVALID")
    event = after[name][receipt["event_id"]]
    previous = before[name].get(command["expected_event_id"])
    if (
        previous is None
        or any(
            not same(event.get(key), value)
            for key, value in {
                "id": receipt["event_id"],
                "incident_id": receipt["incident_id"],
                "ordinal": receipt["version"],
                "previous_event_id": command["expected_event_id"],
                "acknowledged_event_id": command["expected_event_id"],
                "request_id": command["request_id"],
                "request_scope": "fixture",
                "event_type": "acknowledged",
                "sequence": old_sequences["platform_incident_events_sequence_seq"][0] + 1,
            }.items()
        )
        or any(
            not same(event.get(key), previous.get(key))
            for key in (
                "incident_id",
                "state",
                "snapshot",
                "signature",
                "source_occurred_at",
                "detected_at",
            )
        )
        or event["ordinal"] != previous["ordinal"] + 1
        or support.files.utc(event["recorded_at"]) != support.files.utc(receipt["acknowledged_at"])
    ):
        raise Rejected("ACK_INVALID")
    if set(old_sequences) != set(new_sequences):
        raise Rejected("ACK_INVALID")
    for sequence, state in old_sequences.items():
        expected = (
            [state[0] + 1, True] if sequence == "platform_incident_events_sequence_seq" else state
        )
        if (
            new_sequences[sequence] != expected
            or sequence == "platform_incident_events_sequence_seq"
            and state[1] is not True
        ):
            raise Rejected("ACK_INVALID")


def backend_phases(engine, lease, output, prepared, task):
    row = prepared["selected"]
    frozen_originals = originals(engine)
    support.save(output, "original-prefix-before.json", frozen_originals)

    def initial_reads():
        first = http(output, "initial-list-1", list_path())
        timeline = http(output, "initial-timeline-1", timeline_path(row, first["watermark"]))
        return read_pages(output, first, list_path, "initial-list"), read_pages(
            output,
            timeline,
            lambda cursor: timeline_path(row, first["watermark"], cursor),
            "initial-timeline",
        )

    initial_lists, initial_timeline = readonly(engine, output, "initial-read", initial_reads)
    first, timeline = initial_lists[0], initial_timeline[0]
    initial_rows = validate_lists(initial_lists, expected_ids=prepared["incident_ids"])
    validate_timeline(initial_timeline, row, first["watermark"])
    if (
        len(first["items"]) != 20
        or not first["next_cursor"]
        or len(initial_rows) != 21
        or not timeline["next_cursor"]
        or len(timeline["items"]) != 20
    ):
        raise Rejected("BOUNDARY_NOT_REACHED")
    spec = research_jobs.WindowSpec.model_validate(prepared["spec"])
    registry = {spec.source_id: FailingProvider(spec.source_id)}

    def append_sources():
        fail_next(engine, task, spec, prepared["run_id"], 6, registry)
        create_blocked(engine, task, spec)
        return deliver(engine, lease.settings)[1]

    new_rows = write_phase(engine, output, "append-source", append_sources, WRITE_TABLES)
    validate_original_prefix(frozen_originals, originals(engine))
    new_row = selected(new_rows, prepared["run_id"])
    if len(new_rows) != 22 or new_row["version"] <= row["version"]:
        raise Rejected("WRITER_INVALID")

    def fixed_reads():
        tail = http(output, "retained-list-tail", list_path(first["next_cursor"]))
        event_tail = http(
            output,
            "retained-timeline-tail",
            timeline_path(row, first["watermark"], timeline["next_cursor"]),
        )
        if not same(tail, initial_lists[1]) or not same(event_tail, initial_timeline[1]):
            raise Rejected("PREFIX_INVALID")
        fresh = http(output, "new-list-1", list_path())
        pages = read_pages(output, fresh, list_path, "new-list")
        rows = validate_lists(pages, expected_ids=[item["incident_id"] for item in new_rows])
        public_row = next(
            item.model_dump(mode="json")
            for item in rows
            if item.incident_id == new_row["incident_id"]
        )
        events = http(output, "new-timeline-1", timeline_path(public_row, fresh["watermark"]))
        event_pages = read_pages(
            output,
            events,
            lambda cursor: timeline_path(public_row, fresh["watermark"], cursor),
            "new-timeline",
        )
        validate_timeline(event_pages, public_row, fresh["watermark"])
        http(
            output,
            "wrong-cursor-binding",
            timeline_path(public_row, fresh["watermark"], timeline["next_cursor"]),
            expected_status=400,
            expected_code="INCIDENTS_CURSOR_INVALID",
        )
        http(
            output,
            "old-head-new-watermark",
            timeline_path(row, fresh["watermark"]),
            expected_status=409,
            expected_code="INCIDENT_HEAD_CHANGED",
        )
        return pages, public_row

    new_lists, current = readonly(engine, output, "fixed-prefix-read", fixed_reads)
    ack_path = LIST_PATH + "/" + current["incident_id"] + "/acknowledgements"
    command = {
        "scope": "fixture",
        "expected_event_id": current["event_id"],
        "request_id": str(uuid4()),
    }

    def acknowledge():
        try:
            return http(output, "ack-first", ack_path, command=command)
        except BaseException:
            raise Rejected("COMMIT_UNCONFIRMED") from None

    before_ack = originals(engine)
    ack_sequences = sequence_runtime(engine, snapshot(engine))
    ack = write_phase(engine, output, "ack-write", acknowledge, {"platform_incident_events"})
    validate_ack_append(
        before_ack,
        originals(engine),
        ack_sequences,
        sequence_runtime(engine, snapshot(engine)),
        ack,
        command,
    )
    receipt = wire(ack, AcknowledgeReceipt)
    if (
        receipt.acknowledged_event_id != current["event_id"]
        or receipt.version != current["version"] + 1
        or receipt.incident_id != current["incident_id"]
        or receipt.request_id != command["request_id"]
    ):
        raise Rejected("ACK_INVALID")

    def ack_retries():
        if not same(http(output, "ack-idempotent", ack_path, command=command), ack):
            raise Rejected("ACK_INVALID")
        stale = {**command, "request_id": str(uuid4())}
        http(
            output,
            "ack-stale",
            ack_path,
            command=stale,
            expected_status=409,
            expected_code="INCIDENT_HEAD_CHANGED",
        )
        conflict = {**command, "expected_event_id": row["event_id"]}
        http(
            output,
            "ack-request-conflict",
            ack_path,
            command=conflict,
            expected_status=409,
            expected_code="INCIDENT_REQUEST_CONFLICT",
        )
        old = http(
            output,
            "timeline-before-ack-still-readable",
            timeline_path(current, new_lists[0]["watermark"]),
        )
        prior = http(
            output,
            "timeline-before-ack-tail",
            timeline_path(current, new_lists[0]["watermark"], old["next_cursor"]),
        )
        validate_timeline([old, prior], current, new_lists[0]["watermark"])
        page = http(output, "browser-list-1", list_path())
        pages = read_pages(output, page, list_path, "browser-list")
        rows = validate_lists(pages, expected_ids=[item["incident_id"] for item in new_rows])
        selected_row = next(item for item in rows if item.incident_id == current["incident_id"])
        projected = selected_row.model_dump(mode="json")
        if (
            any(
                not same(projected[key], current[key])
                for key in (
                    "state",
                    "snapshot",
                    "source_occurred_at",
                    "detected_at",
                    "first_detected_at",
                    "binding",
                )
            )
            or selected_row.version != receipt.version
            or projected["acknowledgement"]["acknowledged_event_id"] != command["expected_event_id"]
        ):
            raise Rejected("ACK_INVALID")
        projected = selected_row.model_dump(mode="json")
        if (
            selected_row.incident_id in {item["incident_id"] for item in page["items"]}
            or rows[-1].incident_id != selected_row.incident_id
        ):
            raise Rejected("BOUNDARY_NOT_REACHED")
        events = http(output, "browser-timeline-1", timeline_path(projected, page["watermark"]))
        event_pages = read_pages(
            output,
            events,
            lambda cursor: timeline_path(projected, page["watermark"], cursor),
            "browser-timeline",
        )
        all_events = validate_timeline(event_pages, projected, page["watermark"])
        if not 20 < len(all_events) <= 40:
            raise Rejected("BOUNDARY_NOT_REACHED")
        expected = {
            "incident_count": len(rows),
            "incident_ids": [item.incident_id for item in rows],
            "target_event_count": len(all_events),
            "target_event_ids": [item.record.event_id for item in all_events],
        }
        return page, projected, expected

    page, current, expected = readonly(engine, output, "ack-idempotent-and-read", ack_retries)
    final_originals = originals(engine)
    validate_original_prefix(frozen_originals, final_originals)
    support.save(output, "original-prefix-after.json", final_originals)
    return {
        "incidents": page,
        "target": current,
        "expected": expected,
    }


def exercise(lease, output, receipt, browser_runner=None):
    engine = current = None
    expected_stop = None
    launched = False
    primary, cleanup = None, []
    environment = support.environment(lease)
    try:
        engine = create_database_engine(lease.settings)
        receipt["identity"] = resources.identity(engine)
        support.save(output, "owned-identity.json", receipt["identity"])
        support.save(output, "catalog-fresh.json", snapshot(engine))
        app = create_task_app(lease.settings, synchronous=True)
        task = app.tasks["research.observe"]

        def prepare_and_deliver():
            prepared = prepare(engine, task, lease.settings)
            delivery, rows = deliver(engine, lease.settings)
            return prepared, delivery, rows

        receipt["stage"] = "source_delivery"
        prepared, delivery, rows = write_phase(
            engine, output, "preparation", prepare_and_deliver, WRITE_TABLES
        )
        prepared.update(
            selected=selected(rows, prepared["run_id"]),
            incident_ids=[row["incident_id"] for row in rows],
        )
        if len(rows) != 21:
            raise Rejected("BOUNDARY_NOT_REACHED")
        support.save(output, "preparation-private.json", prepared)
        receipt["initial_delivery"] = delivery
        resources.quiesce(engine)
        before_api = snapshot(engine)
        support.save(output, "catalog-api-start-before.json", before_api)
        support.require_port_free(environment)
        launched = True
        current, runtime = support.start(output, lease, environment, receipt, label="first")
        if not same(snapshot(engine), before_api):
            raise Rejected("READ_CHANGED")
        context = backend_phases(engine, lease, output, prepared, task)
        context.update(
            contract="incident-pagination-live/v1",
            api_origin=ORIGIN,
            created_at=support.now(),
            runtime=runtime,
            assets=browser.asset_manifest(),
        )
        support.save(output, "browser-context.json", context)
        if browser_runner is not None:
            if not callable(browser_runner):
                raise Rejected("BROWSER_INVALID")
            child = output / "browser"
            child.mkdir()
            result = readonly(
                engine,
                output,
                "built-browser-read",
                lambda: browser_runner(child, context, browser_environment()),
            )
            if (
                type(result) is not dict
                or result.get("status") != "passed"
                or result.get("runner_exit_confirmed") is not True
                or result.get("descendants_confirmed") is not True
            ):
                raise Rejected("BROWSER_INVALID")
            receipt["browser"] = result
        receipt["backend"] = {
            "status": "verified",
            "initial_subjects": 21,
            "final_subjects": context["expected"]["incident_count"],
            "final_events": context["expected"]["target_event_count"],
        }
        expected_stop = snapshot(engine)
        support.save(output, "catalog-api-stop-before.json", expected_stop)
        if support.get("/api/v1/runtime")[0] != runtime or support.anchor(environment) != current:
            raise support.OutcomeUnconfirmed()
    except BaseException as error:
        primary = error
    finally:
        if current is not None:
            try:
                support.stop(current, environment)
                current, launched = None, False
                receipt["first"]["stop_confirmed"] = True
                receipt["api_stopped_at"] = support.now()
                receipt["final_api_logs"] = support.seal_logs(output, "final-stopped")
            except BaseException:
                cleanup.append(Rejected("CLEANUP_UNCONFIRMED"))
        elif launched:
            cleanup.append(Rejected("CLEANUP_UNCONFIRMED"))
        if engine is not None:
            try:
                resources.quiesce(engine)
                stopped = snapshot(engine)
                support.save(output, "catalog-stopped.json", stopped)
                if expected_stop is not None and not same(expected_stop, stopped):
                    raise Rejected("READ_CHANGED")
                resources.identity(engine, expected=receipt["identity"])
            except BaseException:
                cleanup.append(Rejected("CLEANUP_UNCONFIRMED"))
            try:
                engine.dispose()
            except BaseException:
                cleanup.append(Rejected("CLEANUP_UNCONFIRMED"))
        outcome = final_failure(primary, cleanup)
        if outcome is not None:
            raise outcome


def run(output, *, browser_runner=None):
    config = settings()
    if os.name != "nt" or not shutil.which("pwsh"):
        raise Rejected("PLATFORM_REQUIRED")
    output = Path(output)
    if (
        not output.is_absolute()
        or output.parent != ROOT / "artifacts"
        or output.exists()
        or output.is_symlink()
    ):
        raise Rejected("OUTPUT_INVALID")
    output.mkdir()
    receipt = {
        "contract": CONTRACT,
        "status": "not_completed",
        "started_at": support.now(),
        "owned_database_cleaned": False,
        "worker_started": False,
        "source_network_started": False,
        "browser": {"status": "not_run"},
    }
    failure = None
    try:
        with isolated_process_database(
            config, preserve_on_error_codes=frozenset(PRESERVE)
        ) as lease:
            try:
                exercise(lease, output, receipt, browser_runner)
            except BaseException as error:
                if unknown(error):
                    # Lease retention reads only the TOP exception's own .code.
                    raise Rejected("CLEANUP_UNCONFIRMED") from None
                raise
        receipt.update(
            status="passed" if browser_runner is not None else "backend_verified",
            owned_database_cleaned=True,
        )
    except BaseException as error:
        failure = error
        receipt.update(
            status="unconfirmed" if unknown(error) else "failed", reason_code=safe_reason(error)
        )
        raise
    finally:
        receipt["finished_at"] = support.now()
        try:
            support.save(output, "receipt.json", receipt)
        except BaseException:
            if failure is not None and unknown(failure):
                raise Rejected("CLEANUP_UNCONFIRMED") from None
            raise
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Owned TEST normal8046 pagination acceptance; no source or Worker."
    )
    parser.add_argument("--once", action="store_true")
    arguments = parser.parse_args(argv)
    if not arguments.once:
        parser.error("--once is required")
    try:
        output = (
            ROOT
            / "artifacts"
            / (
                "incident-pagination-service-"
                + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-")
                + uuid4().hex
            )
        )
        receipt = run(output)
        print(
            support.files.json_bytes({"status": receipt["status"], "browser": "not_run"}).decode()
        )
        return 0
    except BaseException as error:
        if isinstance(error, (SystemExit, KeyboardInterrupt)):
            raise
        print(
            support.files.json_bytes(
                {
                    "status": "unconfirmed" if unknown(error) else "failed",
                    "reason_code": safe_reason(error),
                }
            ).decode()
        )
        return 3 if unknown(error) else 1


if __name__ == "__main__":
    raise SystemExit(main())
