"""Finite owned0045 PG/TCP timeline baseline; import is resource-free.

The 201 seed Findings are explicitly synthetic platform observations, written
through the unchanged normal append API. They are not Worker/source evidence.
"""

import hashlib
import http.client as transport
import math
import os
import re
import socket
import threading
import time
import tracemalloc
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode
from uuid import uuid4

import current_incident_pagination_service as previous
import market_tcp_baseline_support as market
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from laicai.platform import incident_timeline_pages as paging
from laicai.platform.config import Settings
from laicai.platform.incident_contract import event_id, source_id
from laicai.platform.incident_schemas import AcknowledgeCommand, Finding, IncidentPage
from laicai.platform.incident_timeline_schemas import TimelinePage

ROOT = Path(__file__).resolve().parents[2]
HEAD = "0046_forward_simulation"
CONTRACT = "incident-timeline-pg-tcp/v1"
FLAGS = ("LAICAI_INCIDENT_TIMELINE_PG_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN = "LAICAI_INCIDENT_TIMELINE_TEST_ADMIN_URL"
UNKNOWN = "INCIDENT_TIMELINE_PG_OUTCOME_UNCONFIRMED"
MAX_SECONDS = 220
MAX_HTTP = 4 * 1024 * 1024
GATES = (
    "market_collection_enabled",
    "fund_distributions_enabled",
    "fund_profiles_enabled",
    "fund_cash_sources_enabled",
    "stock_profiles_enabled",
    "stock_daily_display_enabled",
    "incident_monitor_enabled",
)
LIST = "/api/v1/system/incidents?scope=fixture&status=all&limit=20"


class Rejected(ValueError):
    def __init__(self, code="INCIDENT_TIMELINE_PG_INVALID"):
        self.code = code
        super().__init__(code)


class Unconfirmed(Rejected):
    def __init__(self):
        super().__init__(UNKNOWN)


def require(condition):
    if not condition:
        raise Rejected()


def now():
    return datetime.now(UTC).isoformat()


def save(output, name, value):
    return previous.support.save(output, name, value)


def settings():
    require(all(os.environ.get(flag) == "1" for flag in FLAGS))
    require(not any(key.upper().startswith("PG") for key in os.environ))
    url = make_url(os.environ.get(ADMIN, ""))
    require(
        url.drivername == "postgresql+psycopg"
        and (url.host, url.port, url.username, url.database)
        == ("127.0.0.1", 15432, "laicai", "laicai_test_incident_timeline_admin")
        and bool(url.password)
        and not url.query
    )
    return Settings(
        database_url=SecretStr(os.environ[ADMIN]),
        static_dir=None,
        auth_enabled=False,
        **dict.fromkeys(GATES, False),
    )


def identity(engine, expected=None):
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION READ ONLY"))
        row = connection.execute(
            text(
                "SELECT current_database(),d.oid,current_user,d.datdba,"
                "shobj_description(d.oid,'pg_database'),"
                "(pg_control_system()).system_identifier::text "
                "FROM pg_database d WHERE d.datname=current_database()"
            )
        ).one()
    value = dict(
        zip(
            ("database", "oid", "owner", "owner_oid", "marker", "system_identifier"),
            row,
            strict=True,
        )
    )
    require(
        value["database"] == engine.url.database
        and re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", value["database"]) is not None
        and value["owner"] == "laicai"
        and all(type(value[k]) is int and 0 < value[k] < 2**32 for k in ("oid", "owner_oid"))
        and type(value["marker"]) is str
        and re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", value["marker"]) is not None
        and re.fullmatch(r"[1-9][0-9]{0,19}", value["system_identifier"]) is not None
        and int(value["system_identifier"]) < 2**64
        and (expected is None or value == expected)
    )
    return value


def snapshot(engine):
    value = previous.snapshot(engine)
    return {"catalog": value, "sequence_runtime": previous.sequence_runtime(engine, value)}


def unchanged(engine, output, label, callback):
    before = snapshot(engine)
    save(output, label + "-before.json", before)
    result = callback()
    after = snapshot(engine)
    save(output, label + "-after.json", after)
    require(before == after)
    return result


def finding(ordinal, at):
    require(type(ordinal) is int and 1 <= ordinal <= 202)
    failed = ordinal % 2 == 1
    return Finding.model_validate(
        {
            "binding": {
                "source_scope": "shared",
                "source_type": "scan",
                "source_key": "market_research",
                "source_id": source_id("scan", "market_research"),
                "instrument_id": None,
            },
            "state": "open" if failed else "recovered",
            "source_occurred_at": at,
            "snapshot": {
                "task": None,
                "monitor": None,
                "scan": {
                    "worker_mode": "research_only",
                    "configuration_match": "matched",
                    "cycle_started_at": at,
                    "item": {
                        "key": "market_research",
                        "execution_scope": "shared",
                        "state": "failed" if failed else "fresh",
                        "reason_code": "SCAN_RAISED" if failed else "RECENT_SCAN",
                        "started_at": at,
                        "last_scan": at,
                        "outcome": "raised" if failed else "returned",
                    },
                },
            },
        }
    )


def append(engine, ordinals, deadline):
    from laicai.platform.incident_store import append_finding

    result = None
    try:
        with Session(engine, expire_on_commit=False) as session, session.begin():
            session.execute(text("SET LOCAL statement_timeout='5s'"))
            for ordinal in ordinals:
                require(time.monotonic() < deadline)
                at = datetime.now(UTC)
                result = append_finding(
                    session, finding(ordinal, at), detected_at=at, recorded_at=at
                )
                require(result is not None and result.ordinal == ordinal)
    except BaseException as error:
        raise Unconfirmed() from error
    require(result is not None)
    return result.incident_id


def validate_path(path, command):
    require(type(path) is str and len(path) <= 4096)
    if command is not None:
        require(
            re.fullmatch(r"/api/v1/system/incidents/[0-9a-f]{64}/acknowledgements", path)
            is not None
        )
        require(AcknowledgeCommand.model_validate(command).scope == "fixture")
    else:
        require(
            path in {LIST, "/api/v1/ready", "/api/v1/runtime"}
            or re.fullmatch(
                r"/api/v1/system/incidents/[0-9a-f]{64}/events\?scope=fixture&head_event_id=[0-9a-f]{64}&watermark=[1-9][0-9]{0,15}&limit=20(?:&cursor=[A-Za-z0-9_-]{1,2048})?",
                path,
            )
            is not None
        )


def http(output, label, port, path, deadline, *, command=None, status=200, code=None):
    validate_path(path, command)
    require(re.fullmatch(r"[a-z0-9-]{1,80}", label) is not None)
    remaining = deadline - time.monotonic()
    require(remaining > 0)
    connection = transport.HTTPConnection("127.0.0.1", port, timeout=min(3, remaining))
    proof = {
        "path": path,
        "method": "POST" if command else "GET",
        "started_at": now(),
        "body_collected": False,
    }
    headers = {"Accept": "application/json"}
    body = None
    if command is not None:
        body = previous.support.files.json_bytes(command)
        headers.update({"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"})
    started = time.perf_counter()
    primary = None
    raw = None
    try:
        connection.connect()
        connection.request(proof["method"], path, body=body, headers=headers)
        response = connection.getresponse()
        # Seal the transport's tuple pairs as JSON-native lists immediately.
        # Pre-cleanup in-memory proof must equal its original persisted JSON.
        proof.update(status=response.status, headers=[list(pair) for pair in response.getheaders()])
        raw = response.read(MAX_HTTP + 1)
        proof.update(seconds=time.perf_counter() - started, received_at=now())
    except BaseException as error:
        primary = error
        proof.update(seconds=time.perf_counter() - started, received_at=now(), read_failed=True)
    finally:
        try:
            connection.close()
        except BaseException as error:
            primary = (
                BaseExceptionGroup("HTTP operation and close unconfirmed", [primary, Unconfirmed()])
                if primary
                else Unconfirmed()
            )
            del error
        if raw is not None and 0 < len(raw) <= MAX_HTTP:
            leaf = label + ".body.json"
            previous.support.save_bytes(output, leaf, raw)
            proof.update(
                body_collected=True,
                body_file=leaf,
                bytes=len(raw),
                sha256=hashlib.sha256(raw).hexdigest(),
            )
        save(output, label + ".http.json", proof)
    if primary is not None:
        if command is not None:
            raise Unconfirmed() from primary
        raise primary
    require(proof["body_collected"] and proof["status"] == status)
    headers = {k.lower(): v for k, v in proof["headers"]}
    require(
        headers.get("cache-control") == "no-store"
        and headers.get("content-type", "").split(";")[0] == "application/json"
    )
    value = previous.support.files.strict_json(raw)
    if code is not None:
        require(type(value) is dict and value.get("detail", {}).get("code") == code)
    return value, proof


def timeline_path(row, watermark, cursor=None):
    query = {
        "scope": "fixture",
        "head_event_id": row["event_id"],
        "watermark": watermark,
        "limit": 20,
    }
    if cursor is not None:
        query["cursor"] = cursor
    return "/api/v1/system/incidents/" + row["incident_id"] + "/events?" + urlencode(query)


def read_chain(output, label, port, row, watermark, deadline):
    pages, paths, cursor = [], [], None
    for index in range(11):
        path = timeline_path(row, watermark, cursor)
        value, _ = http(output, f"{label}-{index + 1}", port, path, deadline)
        pages.append(value)
        paths.append(path)
        cursor = value["next_cursor"]
        if cursor is None:
            break
    require(cursor is None and len(pages) == 11)
    previous.validate_timeline(pages, row, watermark)
    return pages, paths


def lifespan_valid(server, application):
    require(server.started and not server.force_exit)
    require(
        all(
            getattr(server.lifespan, key, None) is False
            for key in ("startup_failed", "shutdown_failed", "error_occurred")
        )
    )
    require(
        application.state.engine is not None and application.state.local_runtime_identity is None
    )


@contextmanager
def owned_api(settings_value, output, deadline, receipt):
    import uvicorn

    from laicai.main import create_app

    require(
        all(getattr(settings_value, gate) is False for gate in GATES)
        and settings_value.auth_enabled is False
    )
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server = thread = application = None
    failures, primary, cleanup = [], None, []
    receipt.update(
        thread_exit_confirmed=False, socket_closed=False, lifespan_shutdown_confirmed=False
    )
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        application = create_app(settings_value)
        server = uvicorn.Server(
            uvicorn.Config(
                application,
                host="127.0.0.1",
                port=port,
                lifespan="on",
                access_log=False,
                log_config=None,
                timeout_graceful_shutdown=5,
            )
        )

        def serve():
            try:
                server.run(sockets=[sock])
            except BaseException as error:
                failures.append(error)

        thread = threading.Thread(target=serve, name="owned-incident-timeline-api", daemon=True)
        thread.start()
        startup_deadline = min(deadline - 10, time.monotonic() + 15)
        while not server.started:
            require(thread.is_alive() and not failures and time.monotonic() < startup_deadline)
            time.sleep(0.01)
        receipt.update(
            port=port, normal_create_app=True, same_process_thread=True, started_at=now()
        )
        yield port
    except BaseException as error:
        primary = error
    finally:
        if server is not None:
            server.should_exit = True
        if thread is not None:
            thread.join(max(0, min(10, deadline - time.monotonic())))
            if thread.is_alive():
                cleanup.append(Unconfirmed())
            else:
                receipt["thread_exit_confirmed"] = True
                try:
                    require(not failures)
                    lifespan_valid(server, application)
                    receipt["lifespan_shutdown_confirmed"] = True
                except BaseException as error:
                    cleanup.append(error)
        try:
            sock.close()
            require(sock.fileno() == -1)
            receipt["socket_closed"] = True
        except BaseException:
            cleanup.append(Unconfirmed())
        receipt["finished_at"] = now()
        save(output, "api-lifecycle.json", receipt)
        if cleanup:
            errors = ([primary] if primary else []) + cleanup
            raise Unconfirmed() from BaseExceptionGroup("API operation and cleanup", errors)
        if primary:
            raise primary


def target(value, incident_id, version):
    page = IncidentPage.model_validate(value)
    require(page.filtered_count == len(page.items) == 1 and page.next_cursor is None)
    row = page.items[0].model_dump(mode="json")
    require(
        row["incident_id"] == incident_id
        and row["version"] == version
        and row["binding"]["source_scope"] == "shared"
    )
    return row, page.watermark


def measure(output, port, paths, pages, deadline):
    require(not tracemalloc.is_tracing())
    groups = {}
    for name, index in (("first", 0), ("middle", 5), ("tail", 10)):
        proofs, samples = [], []
        for ordinal in range(23):
            require(not tracemalloc.is_tracing())
            value, proof = http(
                output, f"sample-{name}-{ordinal:02d}", port, paths[index], deadline
            )
            validate_sample(value, pages[index], first=index == 0, proof=proof)
            proof["warmup"] = ordinal < 3
            proofs.append(proof)
            if ordinal >= 3:
                samples.append(proof["seconds"])
        groups[name] = {
            **market.statistics(samples),
            "page_index": index + 1,
            "requests": proofs,
        }
    # Separate requests: no allocation tracer is active during a timing sample.
    memory_requests = []
    tracemalloc.start()
    try:
        for name, index in (("first", 0), ("middle", 5), ("tail", 10)):
            value, proof = http(output, "memory-" + name, port, paths[index], deadline)
            validate_sample(value, pages[index], first=index == 0, proof=proof)
            memory_requests.append(proof)
        current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return {
        "groups": groups,
        "memory": {
            "current_bytes": current,
            "peak_bytes": peak,
            "requests": memory_requests,
            "scope": (
                "tracemalloc mixed same-process API+TCP-client+validation+artifact-harness "
                "Python heap; not API RSS, PG, CPU or hardware-constrained SLA"
            ),
        },
    }


def validate_sample(value, expected, *, first, proof=None):
    parsed = previous.wire(value, TimelinePage)
    if proof is not None and first:
        require(
            previous.support.files.utc(proof["started_at"])
            <= parsed.checked_at
            <= previous.support.files.utc(proof["received_at"])
        )
    if first:
        # The original first page has no cursor: its new check clock/cursor is
        # not an immutable body. All event facts and original head remain fixed.
        ignored = {"checked_at", "next_cursor"}
        require(
            {k: v for k, v in value.items() if k not in ignored}
            == {k: v for k, v in expected.items() if k not in ignored}
        )
        original = previous.wire(expected, TimelinePage)
        arguments = dict(
            scope=parsed.scope,
            incident_id=parsed.incident_id,
            head_event_id=parsed.head_event_id,
            watermark=parsed.watermark,
            limit=20,
        )
        original_cursor = paging.decode_cursor(
            original.next_cursor, **arguments, now=original.checked_at
        )
        require(original_cursor is not None)
        current_cursor = paging.decode_cursor(
            parsed.next_cursor,
            **arguments,
            now=parsed.checked_at,
            database=original_cursor.database,
        )
        require(
            current_cursor is not None
            and current_cursor.checked_at == parsed.checked_at
            and current_cursor.offset == 20
            and current_cursor.total_events == parsed.total_events
        )
    else:
        require(value == expected)


def exercise(lease, output, receipt):
    from laicai.platform.database import create_database_engine

    deadline = time.monotonic() + MAX_SECONDS
    engine = create_database_engine(lease.settings)
    primary, cleanup = None, []
    try:
        receipt["identity"] = identity(engine)
        before = snapshot(engine)
        save(output, "initial.json", before)
        incident_id = append(engine, range(1, 202), deadline)
        seeded = snapshot(engine)
        previous.validate_write_delta(
            before["catalog"],
            seeded["catalog"],
            before["sequence_runtime"],
            seeded["sequence_runtime"],
            {"platform_incidents", "platform_incident_events"},
        )
        save(output, "seeded.json", seeded)
        receipt.update(
            seed_kind=(
                "synthetic Findings via normal incident_store.append_finding; "
                "not Worker/source evidence"
            ),
            incident_id=incident_id,
        )
        lifecycle = receipt["api"] = {}
        with owned_api(lease.settings, output, deadline, lifecycle) as port:
            http(output, "runtime", port, "/api/v1/runtime", deadline)

            def reads():
                listed, _ = http(output, "initial-list", port, LIST, deadline)
                row, watermark = target(listed, incident_id, 201)
                pages, paths = read_chain(output, "initial-chain", port, row, watermark, deadline)
                receipt["performance"] = measure(output, port, paths, pages, deadline)
                return row, watermark, pages, paths

            row, watermark, pages, paths = unchanged(engine, output, "get-only", reads)
            original = previous.originals(engine)
            save(output, "original-before.json", original)
            append(engine, [202], deadline)
            after_append_originals = previous.originals(engine)
            save(output, "original-appended.json", after_append_originals)
            appended = snapshot(engine)
            save(output, "appended.json", appended)
            previous.validate_write_delta(
                seeded["catalog"],
                appended["catalog"],
                seeded["sequence_runtime"],
                appended["sequence_runtime"],
                {"platform_incident_events"},
            )
            previous.validate_original_prefix(original, previous.originals(engine))

            def after_append():
                for index in range(1, 11):
                    value, proof = http(
                        output, f"retained-{index + 1}", port, paths[index], deadline
                    )
                    require(value == pages[index])
                    require(
                        proof["sha256"]
                        == hashlib.sha256(
                            (output / f"initial-chain-{index + 1}.body.json").read_bytes()
                        ).hexdigest()
                    )
                fresh, _ = http(output, "appended-list", port, LIST, deadline)
                current, fresh_watermark = target(fresh, incident_id, 202)
                http(
                    output,
                    "wrong-head",
                    port,
                    timeline_path(row, fresh_watermark),
                    deadline,
                    status=409,
                    code="INCIDENT_HEAD_CHANGED",
                )
                read_chain(output, "appended-chain", port, current, fresh_watermark, deadline)
                return current, fresh_watermark

            current, fresh_watermark = unchanged(engine, output, "append-reads", after_append)
            command = {
                "scope": "fixture",
                "expected_event_id": current["event_id"],
                "request_id": str(uuid4()),
            }
            save(output, "ack-command.json", command)
            ack_path = "/api/v1/system/incidents/" + incident_id + "/acknowledgements"
            pre_ack = previous.originals(engine)
            ack, _ = http(output, "ack", port, ack_path, deadline, command=command)
            after_ack_originals = previous.originals(engine)
            save(output, "original-acknowledged.json", after_ack_originals)
            acknowledged = snapshot(engine)
            save(output, "acknowledged.json", acknowledged)
            previous.validate_write_delta(
                appended["catalog"],
                acknowledged["catalog"],
                appended["sequence_runtime"],
                acknowledged["sequence_runtime"],
                {"platform_incident_events"},
            )
            previous.validate_ack_append(
                pre_ack,
                previous.originals(engine),
                appended["sequence_runtime"],
                acknowledged["sequence_runtime"],
                ack,
                command,
            )

            def retry_reads():
                duplicate, _ = http(
                    output, "ack-idempotent", port, ack_path, deadline, command=command
                )
                require(duplicate == ack)
                http(
                    output,
                    "ack-stale",
                    port,
                    ack_path,
                    deadline,
                    command={**command, "request_id": str(uuid4())},
                    status=409,
                    code="INCIDENT_HEAD_CHANGED",
                )
                http(
                    output,
                    "ack-conflict",
                    port,
                    ack_path,
                    deadline,
                    command={**command, "expected_event_id": row["event_id"]},
                    status=409,
                    code="INCIDENT_REQUEST_CONFLICT",
                )
                fresh, _ = http(output, "final-list", port, LIST, deadline)
                final_row, final_watermark = target(fresh, incident_id, 203)
                read_chain(output, "final-chain", port, final_row, final_watermark, deadline)
                for index in range(1, 11):
                    old, proof = http(
                        output, f"after-ack-retained-{index + 1}", port, paths[index], deadline
                    )
                    require(old == pages[index])
                    require(
                        proof["sha256"]
                        == hashlib.sha256(
                            (output / f"initial-chain-{index + 1}.body.json").read_bytes()
                        ).hexdigest()
                    )

            unchanged(engine, output, "ack-retries-reads", retry_reads)
            receipt.update(
                old_watermark=watermark,
                appended_watermark=fresh_watermark,
                seed_events=201,
                final_events=203,
            )
        identity(engine, receipt["identity"])
        require(snapshot(engine) == acknowledged)
        save(output, "final.json", acknowledged)
    except BaseException as error:
        primary = error
    finally:
        try:
            engine.dispose()
            # Only read the exact owned target. Never terminate other sessions.
            with engine.connect() as connection:
                require(
                    connection.scalar(
                        text(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE datname=current_database() AND pid<>pg_backend_pid()"
                        )
                    )
                    == 0
                )
            engine.dispose()
            receipt["engine_disposed"] = receipt["sessions_closed"] = True
        except BaseException:
            cleanup.append(Unconfirmed())
        if cleanup:
            raise Unconfirmed() from BaseExceptionGroup(
                "Case and cleanup", ([primary] if primary else []) + cleanup
            )
        if primary:
            raise primary


def revalidate(output):
    """Offline reopen of original bytes, all fixed prefixes and sample statistics."""
    read = previous.support.files.strict_json
    receipt = read((output / "receipt.json").read_bytes())
    require(
        receipt["contract"] == CONTRACT
        and receipt["status"] == "passed"
        and receipt["cleanup_confirmed"] is True
    )
    return validate_evidence(output, receipt)


def validate_evidence(output, receipt):
    """Audit original evidence while an owned database can still be retained.

    Neither completion nor cleanup is invented to admit this pre-cleanup pass.
    Final resource removal is a separate caller/parent outcome.
    """
    read = previous.support.files.strict_json
    require(receipt["contract"] == CONTRACT)
    require(
        receipt["schema_revision"] == HEAD
        and receipt["seed_events"] == 201
        and receipt["final_events"] == 203
    )
    api = read((output / "api-lifecycle.json").read_bytes())
    require(
        api == receipt["api"]
        and all(
            api.get(k) is True
            for k in (
                "normal_create_app",
                "same_process_thread",
                "thread_exit_confirmed",
                "socket_closed",
                "lifespan_shutdown_confirmed",
            )
        )
    )
    require(receipt["engine_disposed"] is True and receipt["sessions_closed"] is True)
    for phase in ("get-only", "append-reads", "ack-retries-reads"):
        require(
            read((output / (phase + "-before.json")).read_bytes())
            == read((output / (phase + "-after.json")).read_bytes())
        )
    initial, seeded, appended, acknowledged, final = [
        read((output / (name + ".json")).read_bytes())
        for name in ("initial", "seeded", "appended", "acknowledged", "final")
    ]
    require(final == acknowledged)
    sequence = "platform_incident_events_sequence_seq"
    require(initial["sequence_runtime"][sequence] == [1, False])
    for saved, total in ((seeded, 201), (appended, 202), (acknowledged, 203)):
        require(
            saved["sequence_runtime"][sequence] == [total, True]
            and saved["catalog"]["logical"]["platform_incidents"]["count"] == 1
            and saved["catalog"]["logical"]["platform_incident_events"]["count"] == total
        )
    for before, after, allowed in (
        (initial, seeded, {"platform_incidents", "platform_incident_events"}),
        (seeded, appended, {"platform_incident_events"}),
        (appended, acknowledged, {"platform_incident_events"}),
    ):
        previous.validate_write_delta(
            before["catalog"],
            after["catalog"],
            before["sequence_runtime"],
            after["sequence_runtime"],
            allowed,
        )
    originals, after_append, after_ack = [
        read((output / name).read_bytes())
        for name in ("original-before.json", "original-appended.json", "original-acknowledged.json")
    ]
    for value, total in ((originals, 201), (after_append, 202), (after_ack, 203)):
        validate_original_events(value, total, receipt["incident_id"])
    previous.validate_original_prefix(originals, after_append)
    previous.validate_original_prefix(after_append, after_ack)
    records = {}
    for path in output.glob("*.http.json"):
        proof = read(path.read_bytes())
        require(
            proof["body_collected"] is True
            and type(proof["seconds"]) is float
            and math.isfinite(proof["seconds"])
            and proof["seconds"] >= 0
        )
        leaf = proof["body_file"]
        require(
            type(leaf) is str and re.fullmatch(r"[a-z0-9-]{1,80}\.body\.json", leaf) is not None
        )
        raw = (output / leaf).read_bytes()
        require(len(raw) == proof["bytes"] and hashlib.sha256(raw).hexdigest() == proof["sha256"])
        headers = {k.lower(): v for k, v in proof["headers"]}
        require(headers.get("cache-control") == "no-store" and proof["status"] in {200, 409})
        records[path.name.removesuffix(".http.json")] = (read(raw), proof)
    row, watermark = target(records["initial-list"][0], receipt["incident_id"], 201)
    pages = [records[f"initial-chain-{i}"][0] for i in range(1, 12)]
    previous.validate_timeline(pages, row, watermark)
    for prefix, listed, total, original in (
        ("initial-chain", "initial-list", 201, originals),
        ("appended-chain", "appended-list", 202, after_append),
        ("final-chain", "final-list", 203, after_ack),
    ):
        head, bound_watermark = target(records[listed][0], receipt["incident_id"], total)
        chain_pages = [records[f"{prefix}-{i}"][0] for i in range(1, 12)]
        entries = previous.validate_timeline(chain_pages, head, bound_watermark)
        for entry in entries:
            saved = original["platform_incident_events"][entry.record.event_id]
            require(
                saved["ordinal"] == entry.record.version and saved["state"] == entry.record.state
            )
            require(saved["snapshot"] == entry.record.snapshot.model_dump(mode="json"))
    command = read((output / "ack-command.json").read_bytes())
    previous.validate_ack_append(
        after_append,
        after_ack,
        appended["sequence_runtime"],
        acknowledged["sequence_runtime"],
        records["ack"][0],
        command,
    )
    require(records["ack-idempotent"][0] == records["ack"][0])
    for label, code in (
        ("wrong-head", "INCIDENT_HEAD_CHANGED"),
        ("ack-stale", "INCIDENT_HEAD_CHANGED"),
        ("ack-conflict", "INCIDENT_REQUEST_CONFLICT"),
    ):
        require(records[label][1]["status"] == 409 and records[label][0]["detail"]["code"] == code)
    for name in ("first", "middle", "tail"):
        group = receipt["performance"]["groups"][name]
        proofs = [records[f"sample-{name}-{i:02d}"][1] for i in range(23)]
        require(
            [{k: v for k, v in p.items() if k != "warmup"} for p in group["requests"]] == proofs
        )
        index = {"first": 0, "middle": 5, "tail": 10}[name]
        for ordinal in range(23):
            validate_sample(
                records[f"sample-{name}-{ordinal:02d}"][0],
                pages[index],
                first=index == 0,
                proof=records[f"sample-{name}-{ordinal:02d}"][1],
            )
        validate_sample(
            records["memory-" + name][0],
            pages[index],
            first=index == 0,
            proof=records["memory-" + name][1],
        )
        require(
            {k: group[k] for k in ("count", "samples_seconds", "p95_seconds", "p95_rank")}
            == market.statistics([p["seconds"] for p in proofs[3:]])
        )
    require(
        receipt["performance"]["memory"]["requests"]
        == [records["memory-" + name][1] for name in ("first", "middle", "tail")]
    )
    for i in range(2, 12):
        require(
            records[f"retained-{i}"][0] == pages[i - 1] == records[f"after-ack-retained-{i}"][0]
        )
        require(
            records[f"retained-{i}"][1]["sha256"]
            == records[f"initial-chain-{i}"][1]["sha256"]
            == records[f"after-ack-retained-{i}"][1]["sha256"]
        )
    return receipt["identity"]


def validate_original_events(originals, count, incident_id):
    require(
        set(originals)
        == {
            "platform_task_source_events",
            "platform_task_source_deliveries",
            "platform_incident_events",
        }
    )
    require(
        originals["platform_task_source_events"]
        == originals["platform_task_source_deliveries"]
        == {}
    )
    rows = sorted(originals["platform_incident_events"].values(), key=lambda row: row["ordinal"])
    require(len(rows) == count)
    previous_id = None
    for ordinal, row in enumerate(rows, 1):
        require(
            row["incident_id"] == incident_id
            and row["ordinal"] == ordinal
            and type(row["sequence"]) is int
            and row["sequence"] == ordinal
            and row["previous_event_id"] == previous_id
        )
        decoded = dict(row)
        for key in ("source_occurred_at", "detected_at", "recorded_at"):
            decoded[key] = previous.support.files.utc(row[key]) if row[key] is not None else None
        require(event_id(SimpleNamespace(**decoded)) == row["id"])
        previous_id = row["id"]
