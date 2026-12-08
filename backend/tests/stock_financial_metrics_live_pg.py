"""One explicit TEST predecessor -> real source CLI -> normal API/UI chain.

Import is resource-free. The v2 predecessor is synthetic, while only the normal
finite CLI can supply the new v3 source batch. No Worker or financial grant runs.
"""

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import local_api_control_live_pg as api
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from stock_profile_semantics_support import versioned_batch
from test_release_results_pg import fingerprint
from test_stock_profile_semantics_pg import append_legacy_fixture

from laicai.market import stock_profile_current_contract as previous
from laicai.market import stock_profile_refresh_contract as refresh
from laicai.market import stock_profile_refresh_v1_contract as old_refresh
from laicai.market import stock_profile_v3_contract as current
from laicai.market import stock_profiles as storage
from laicai.market.stock_profile_models import StockProfileReceipt, StockProfileSnapshot
from laicai.market.stock_profile_read_contract import EVIDENCE_PATHS, admit_read
from laicai.platform.models import PlatformMetadata
from laicai.platform.runtime_identity import ExpectedIdentity

ROOT = api.ROOT
PORT = 8057
ORIGIN = f"http://127.0.0.1:{PORT}"
DIST = ROOT / "artifacts/stock-v3-dist"
PATH = "/api/v1/instruments/XSHG:600519/stock-profile"
CONTRACT = "stock-financial-metrics-normal-process/v1"
FLAG = "LAICAI_STOCK_FINANCIAL_METRICS_ACCEPTANCE"
BROWSER_FLAG = "LAICAI_STOCK_FINANCIAL_METRICS_BROWSER"
DEADLINE_ENV = "LAICAI_STOCK_FINANCIAL_METRICS_CASE_DEADLINE"
UNKNOWN = "STOCK_FINANCIAL_METRICS_UNCONFIRMED"
CLAIMS = (
    "normal_seven_source_v3_metrics_verified",
    "legacy_v2_rows_and_schedule_preserved",
    "normal_api_reads_unchanged_69_106_13",
)
BROWSER_CLAIM = "normal_four_width_financial_card_verified"
now, sha, save, read, raw, blob, reopen = (
    api.now,
    api.sha,
    api.save,
    api.read,
    api.raw,
    api.blob,
    api.reopen,
)


class Unconfirmed(RuntimeError):
    def __init__(self):
        self.code = UNKNOWN
        super().__init__(self.code)


def json_native(value):
    """Only container normalization; preserve original exact Python integers."""
    if type(value) is dict:
        assert all(type(key) is str for key in value)
        return {key: json_native(item) for key, item in value.items()}
    if type(value) in (tuple, list):
        return [json_native(item) for item in value]
    assert type(value) in (str, int, bool, type(None))
    return value


def snapshot(engine):
    value = json_native(fingerprint(engine))
    validate_fingerprint(value)
    return value


def validate_identity(value):
    assert set(value) == set(api.IDENTITY_FIELDS)
    assert re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", value["database"])
    assert value["owner"] == "laicai" and type(value["owner_oid"]) is int
    assert value["owner_oid"] == 10
    assert type(value["oid"]) is int and value["oid"] > 0
    assert re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", value["marker"])
    assert type(value["system_identifier"]) is str
    assert re.fullmatch(r"[1-9][0-9]{0,19}", value["system_identifier"])
    assert 0 < int(value["system_identifier"]) < 2**64


def validate_fingerprint(value):
    assert type(value) is dict and len(value) == 72
    assert len(value["triggers"]) == 106
    assert len(value["sequence_definition"]) == len(value["sequence_state"]) == 13
    for key, item in value.items():
        if key not in {"triggers", "sequence_definition", "sequence_state"}:
            assert re.fullmatch(r"[a-z_][a-z0-9_]*", key)
            assert type(item) is str and re.fullmatch(r"[0-9a-f]{64}", item)


def assets():
    assert DIST.is_dir() and not DIST.is_symlink()
    result = {}
    for path in sorted(DIST.rglob("*")):
        assert not path.is_symlink()
        if path.is_dir():
            continue
        assert path.is_file() and path.stat().st_nlink == 1
        size = path.stat().st_size
        assert 0 < size <= 8 * 1024 * 1024
        body = path.read_bytes()
        assert len(body) == size
        result[path.relative_to(DIST).as_posix()] = sha(body)
    assert "index.html" in result and 1 < len(result) <= 128
    return result


def rows(engine):
    """Store original PG JSON text, not lossy reconstructed row dictionaries."""
    with (
        engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection,
        connection.begin(),
    ):
        connection.execute(text("SET TRANSACTION READ ONLY"))
        result = {}
        for table in ("stock_profile_snapshots", "stock_profile_receipts", "platform_metadata"):
            result[table] = list(
                connection.scalars(
                    text(
                        f'SELECT to_jsonb(t)::text FROM "{table}" t ORDER BY key'
                        if table == "platform_metadata"
                        else f'SELECT to_jsonb(t)::text FROM "{table}" t ORDER BY id'
                    )
                )
            )
    return result


def sql_row(value):
    assert type(value) is str
    return api.control.decode(value.encode("utf-8"))


def predecessor_input(clock):
    """Engineering fixture clocks; the application/runtime clocks are untouched."""
    assert clock.utcoffset() == timedelta(0) and clock.year == 2026
    received = clock - timedelta(minutes=5)
    payload = versioned_batch(2).model_dump(mode="json")
    payload["received_at"] = received
    for index, (section, name) in enumerate(EVIDENCE_PATHS):
        payload[section][name]["received_at"] = received - timedelta(microseconds=7 - index)
        payload[section][name]["body_sha256"] = sha(
            f"TEST:synthetic-v2-financial-predecessor:{section}:{name}".encode()
        )
    batch = previous.admit(payload, now=clock)
    success = received + timedelta(seconds=1)
    record = old_refresh.RefreshRecord(
        received - timedelta(seconds=1),
        success,
        success,
        success + old_refresh.SUCCESS_INTERVAL,
        0,
        "published",
        "STOCK_PROFILE_REFRESH_PUBLISHED",
        previous.semantic_digest(batch),
        previous.receipt_id(batch),
    )
    old_refresh.project_record(record, checked_at=clock, enabled=True)
    return batch, old_refresh.encode_record(record)


def seed(owned):
    before = snapshot(owned.engine)
    with Session(owned.engine, autoflush=False) as session:
        assert session.scalar(select(StockProfileReceipt.id).limit(1)) is None
        assert session.scalar(select(StockProfileSnapshot.id).limit(1)) is None
        assert not dict(
            session.execute(
                select(PlatformMetadata.key, PlatformMetadata.value).where(
                    PlatformMetadata.key.in_((*old_refresh.KEYS, *refresh.KEYS))
                )
            ).all()
        )
    clock = datetime.now(UTC)
    batch, values = predecessor_input(clock)
    append_legacy_fixture(owned, batch, ordinal=1)
    with Session(owned.engine) as session, session.begin():
        for key, value in values.items():
            session.add(PlatformMetadata(key=key, value=value))
    after = snapshot(owned.engine)
    allowed = {
        "stock_profile_snapshots",
        "stock_profile_receipts",
        "platform_metadata",
        "instruments",
    }
    assert all(after[key] == value for key, value in before.items() if key not in allowed)
    return {
        "kind": "synthetic_v2_predecessor_not_live_source",
        "created_at": clock.isoformat(),
        "batch": batch.model_dump(mode="json"),
        "metadata": values,
        "rows": rows(owned.engine),
        "database_before": before,
        "database_after": after,
    }


def validate_cli(value):
    assert set(value) == {
        "status",
        "snapshot_id",
        "receipt_id",
        "snapshot_created",
        "receipt_created",
    }
    assert value["status"] in {"published", "unchanged"}
    assert all(
        type(value[key]) is str and re.fullmatch(r"[0-9a-f]{64}", value[key])
        for key in ("snapshot_id", "receipt_id")
    )
    assert type(value["snapshot_created"]) is bool and value["receipt_created"] is True
    assert value["status"] != "unchanged" or value["snapshot_created"] is False


def child_check(output, child, *, json_output=False):
    assert type(child["exit_code"]) is int and child["exit_code"] == 0
    assert child["exit_confirmed"] is True
    assert type(child["pid"]) is int and 0 < child["pid"] < 2**32
    birth = child["process_identity"]
    assert set(birth) == {"pid", "created_at_ticks", "witness"}
    assert birth["pid"] == child["pid"]
    assert birth["witness"] == "original_windows_process_handle"
    assert type(birth["created_at_ticks"]) is str
    assert re.fullmatch(r"[1-9][0-9]{0,19}", birth["created_at_ticks"])
    assert 0 < int(birth["created_at_ticks"]) < 2**64
    assert datetime.fromisoformat(child["started_at"]) <= datetime.fromisoformat(
        child["finished_at"]
    )
    assert read(output / (child["name"] + ".json")) == child
    body = reopen(output, child["stdout"])
    assert reopen(output, child["stderr"]) == b""
    return api.control.decode(body) if json_output else None


def current_rows(owned, result, *, checked_at):
    with (
        owned.engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection,
        connection.begin(),
    ):
        connection.execute(text("SET TRANSACTION READ ONLY"))
        with Session(connection, autoflush=False) as session:
            all_rows = list(
                session.scalars(select(StockProfileReceipt).order_by(StockProfileReceipt.ordinal))
            )
            assert [row.ordinal for row in all_rows] == [1, 2]
            assert all_rows[0].payload["contract"] == previous.CONTRACT
            latest = all_rows[1]
            stored_snapshot, _first, batch = storage._validated_receipt(
                session, latest, now=checked_at
            )
            assert latest.id == result["receipt_id"] and stored_snapshot.id == result["snapshot_id"]
            assert batch.contract == current.CONTRACT
            record = refresh.decode_record(
                dict(
                    session.execute(
                        select(PlatformMetadata.key, PlatformMetadata.value).where(
                            PlatformMetadata.key.in_(refresh.KEYS)
                        )
                    ).all()
                )
            )
            assert record.outcome == "published" and record.receipt_id == latest.id
            assert record.snapshot_id == stored_snapshot.id and record.next_attempt > checked_at
            assert all(
                getattr(batch.financials, key).value is not None
                for key in ("revenue", "net_profit", "eps_ttm", "roe_average")
            )
            return {
                "batch": batch.model_dump(mode="json"),
                "metadata": refresh.encode_record(record),
                "rows": rows(owned.engine),
            }


def start_api(owned, output, environment, deadline, receipt):
    assert not api.control._listeners(PORT)
    assert all(
        not (ROOT / f"artifacts/backend-{PORT}.{kind}.log").exists()
        for kind in ("stdout", "stderr")
    )
    phase = {"name": "financial-api", "children": [], "http": []}
    receipt["api"] = phase
    started = api.command(
        output,
        "financial-api-start",
        api.ps("start-backend.ps1", port=PORT),
        environment,
        deadline=deadline,
        seconds=31,
    )
    phase["children"].append(started)
    child_check(output, started)
    index, _ = api.control._read(api.control._index(PORT))
    private, launch, digest = api.control._launch(index["control_directory"], indexed=True)
    ready, _ = api.control._ready(private, launch, digest)
    assert launch["port"] == PORT and ready["launcher"]["parent_pid"] == started["pid"]
    phase["ready"] = ready
    save(output, "financial-api-ready-original.json", ready)
    handles = []
    try:
        for name in ("server", "launcher"):
            handle = api.control.NativeProcess(ready[name]["pid"])
            handles.append(handle)
            assert handle.identity == ready[name] and handle.exit_code() == 259
        expected = api.expected_identity(owned.settings).model_dump(mode="json")
        phase["expected"] = expected
        assert all(
            ready["runtime"][key] == value for key, value in expected.items() if key != "contract"
        )
        runtime, original = api.http(output, "financial-api-runtime", "/api/v1/runtime", port=PORT)
        phase["http"].append(original)
        assert runtime == ready["runtime"]
        health, original = api.http(output, "financial-api-ready", "/api/v1/ready", port=PORT)
        phase["http"].append(original)
        assert health["database"]["status"] == "ready"
        phase["database_before"] = fingerprint(owned.engine)
        return phase, handles
    except BaseException:
        for handle in handles:
            handle.close()
        raise


def exercise(owned, output, receipt, deadline, *, with_browser=False):
    assert api.identity(owned.engine) == owned.identity
    validate_identity(owned.identity)
    receipt.update(
        identity=owned.identity, api_port=PORT, with_browser=with_browser, cleanup_confirmed=False
    )
    receipt["scope"] = {
        "synthetic_v2_predecessor": True,
        "normal_real_source_cli": True,
        "normal_api": True,
        "browser": with_browser,
        "worker": False,
        "price_or_daily_live_claim": False,
        "financial_permission": False,
    }
    receipt["assets_before"] = assets()
    receipt["predecessor"] = seed(owned)
    save(output, "synthetic-predecessor.json", receipt["predecessor"])
    env = api.environment(owned.settings)
    env["LAICAI_STOCK_PROFILES_ENABLED"] = "true"
    cli = api.command(
        output,
        "stock-profile-source",
        [str(api.PYTHON), "-m", "laicai.market.stock_profile_collection", "--once"],
        env,
        deadline=deadline,
        seconds=60,
    )
    receipt["source_child"] = cli
    result = child_check(output, cli, json_output=True)
    validate_cli(result)
    assert result["status"] == "published" and result["snapshot_created"] is True
    receipt["source_result"] = result
    receipt["current"] = current_rows(owned, result, checked_at=datetime.now(UTC))
    receipt["database_after_source"] = snapshot(owned.engine)
    env = api.environment(owned.settings)
    env["LAICAI_STATIC_DIR"] = str(DIST)
    phase, handles = start_api(owned, output, env, deadline, receipt)
    try:
        value, original = api.http(output, "financial-profile", PATH, port=PORT)
        phase["http"].append(original)
        admitted = admit_read(value, now=datetime.now(UTC))
        assert admitted.current_source_contract == current.CONTRACT
        assert admitted.profile.snapshot_id == result["snapshot_id"]
        assert admitted.latest_receipt.receipt_id == result["receipt_id"]
        assert (
            admitted.profile.financials.model_dump(mode="json")
            == receipt["current"]["batch"]["financials"]
        )
        assert snapshot(owned.engine) == receipt["database_after_source"]
        manifest = {
            "contract": "stock-financial-metrics-browser/v1",
            "schema_revision": "0046_forward_simulation",
            "origin": ORIGIN,
            "created_at": now(),
            "identity": owned.identity,
            "profile": value,
            "assets": receipt["assets_before"],
        }
        manifest_path = output / "browser-manifest.json"
        save(output, manifest_path.name, manifest)
        receipt["manifest_sha256"] = sha(raw(manifest_path))
        if with_browser:
            from stock_financial_metrics_browser import run

            receipt["browser"] = run(output, manifest_path, deadline=deadline)
        stop = api.command(
            output,
            "financial-api-stop",
            api.ps("stop-backend.ps1", port=PORT),
            env,
            deadline=deadline,
            seconds=31,
        )
        phase["children"].append(stop)
        child_check(output, stop)
        api._end(owned, output, phase, handles[0], handles[1], deadline, port=PORT)
        for field in ("database_before", "database_after"):
            phase[field] = json_native(phase[field])
        receipt["database_after_api"] = snapshot(owned.engine)
        assert receipt["database_after_api"] == receipt["database_after_source"]
        receipt["rows_after_api"] = rows(owned.engine)
        receipt["assets_after"] = assets()
        assert receipt["assets_before"] == receipt["assets_after"]
    finally:
        for handle in handles:
            handle.close()


def preserved_predecessor(old, new):
    for table in ("stock_profile_snapshots", "stock_profile_receipts"):
        assert len(old[table]) == 1 and len(new[table]) == 2
        assert all(item in new[table] for item in old[table])
    old_metadata = {sql_row(item)["key"]: item for item in old["platform_metadata"]}
    new_metadata = {sql_row(item)["key"]: item for item in new["platform_metadata"]}
    assert all(new_metadata.get(key) == value for key, value in old_metadata.items())
    assert set(new_metadata) - set(old_metadata) == set(refresh.KEYS)


def stored_batch(rows_value, batch, *, ordinal):
    """Bind saved SQL row texts back to the complete admitted source payload."""
    module = previous if batch.contract == previous.CONTRACT else current
    identifier, receipt = module.semantic_digest(batch), module.receipt_id(batch)
    snapshots = [sql_row(item) for item in rows_value["stock_profile_snapshots"]]
    receipts = [sql_row(item) for item in rows_value["stock_profile_receipts"]]
    source = next(item for item in snapshots if item["id"] == identifier)
    collected = next(item for item in receipts if item["id"] == receipt)
    assert set(source) == {"id", "instrument_id", "received_at", "payload"}
    assert set(collected) == {
        "id",
        "instrument_id",
        "snapshot_id",
        "ordinal",
        "received_at",
        "payload",
    }
    assert collected["snapshot_id"] == identifier
    assert type(collected["ordinal"]) is int and collected["ordinal"] == ordinal
    for row in (source, collected):
        assert row["instrument_id"] == current.INSTRUMENT_ID
        assert datetime.fromisoformat(row["received_at"]) == batch.received_at
        assert row["payload"] == batch.model_dump(mode="json")


def validate_logs(output, phase):
    assert reopen(output, phase["api_logs"]["stdout"]) == b""
    events = [
        api.control.decode(line)
        for line in reopen(output, phase["api_logs"]["stderr"]).splitlines()
    ]
    lifecycle = []
    for row in events:
        assert type(row) is dict
        assert row["event"] in {
            "server_started",
            "server_stopped",
            "http_completed",
            "process_diagnostic",
        }
        datetime.fromisoformat(row["time"])
        if row["event"] in {"server_started", "server_stopped"}:
            assert set(row) == {"event", "level", "time"} and row["level"] == "INFO"
            lifecycle.append(row["event"])
        elif row["event"] == "http_completed":
            assert set(row) == {"event", "level", "time", "method", "status", "request_id"}
            assert row["level"] == "INFO" and row["method"] in {"GET", "HEAD"}
            assert type(row["status"]) is int and 100 <= row["status"] <= 599
            assert re.fullmatch(r"[0-9a-f]{32}", row["request_id"])
        else:
            assert set(row) == {"event", "level", "time"}
    assert lifecycle == ["server_started", "server_stopped"]


def validate_evidence(output, receipt):
    assert receipt["contract"] == CONTRACT and receipt["api_port"] == PORT
    validate_identity(receipt["identity"])
    assert type(receipt["with_browser"]) is bool
    old, collected = receipt["predecessor"], receipt["current"]
    assert old["kind"] == "synthetic_v2_predecessor_not_live_source"
    batch = previous.admit(old["batch"], now=datetime.fromisoformat(old["created_at"]))
    old_record = old_refresh.decode_record(old["metadata"])
    assert old_record.receipt_id == previous.receipt_id(batch)
    assert old_record.snapshot_id == previous.semantic_digest(batch)
    assert old_record.next_attempt > datetime.fromisoformat(receipt["source_child"]["started_at"])
    assert read(output / "synthetic-predecessor.json") == old
    stored_batch(old["rows"], batch, ordinal=1)
    old_metadata = {
        sql_row(item)["key"]: sql_row(item)["value"] for item in old["rows"]["platform_metadata"]
    }
    assert {key: old_metadata[key] for key in old_refresh.KEYS} == old["metadata"]
    result = child_check(output, receipt["source_child"], json_output=True)
    validate_cli(result)
    assert result == receipt["source_result"] and result["status"] == "published"
    assert result["snapshot_created"] is True
    assert receipt["source_child"]["arguments"] == [
        str(api.PYTHON),
        "-m",
        "laicai.market.stock_profile_collection",
        "--once",
    ]
    started, finished = (
        datetime.fromisoformat(receipt["source_child"][key])
        for key in ("started_at", "finished_at")
    )
    current_batch = current.admit(collected["batch"], now=finished)
    assert current_batch.received_at >= started
    assert all(
        started <= getattr(getattr(current_batch, section), name).received_at <= finished
        for section, name in EVIDENCE_PATHS
    )
    assert current.semantic_digest(current_batch) == result["snapshot_id"]
    assert current.receipt_id(current_batch) == result["receipt_id"]
    assert all(
        getattr(current_batch.financials, key).value is not None
        for key in ("revenue", "net_profit", "eps_ttm", "roe_average")
    )
    record = refresh.decode_record(collected["metadata"])
    assert record.receipt_id == result["receipt_id"] and record.snapshot_id == result["snapshot_id"]
    assert record.outcome == "published" and record.success <= finished
    preserved_predecessor(old["rows"], collected["rows"])
    stored_batch(collected["rows"], current_batch, ordinal=2)
    new_metadata = {
        sql_row(item)["key"]: sql_row(item)["value"]
        for item in collected["rows"]["platform_metadata"]
    }
    assert {key: new_metadata[key] for key in refresh.KEYS} == collected["metadata"]
    assert receipt["rows_after_api"] == collected["rows"]
    for value in (
        old["database_before"],
        old["database_after"],
        receipt["database_after_source"],
        receipt["database_after_api"],
    ):
        validate_fingerprint(value)
    for key, value in old["database_after"].items():
        if key not in {
            "stock_profile_snapshots",
            "stock_profile_receipts",
            "platform_metadata",
            "instruments",
        }:
            assert receipt["database_after_source"][key] == value
    assert receipt["database_after_api"] == receipt["database_after_source"]
    phase = receipt["api"]
    assert (
        ExpectedIdentity.model_validate(phase["expected"]).model_dump(mode="json")
        == phase["expected"]
    )
    assert all(
        phase["ready"]["runtime"][key] == value
        for key, value in phase["expected"].items()
        if key != "contract"
    )
    assert [child["name"] for child in phase["children"]] == [
        "financial-api-start",
        "financial-api-stop",
    ]
    for child in phase["children"]:
        child_check(output, child)
    for child, script in zip(
        phase["children"], ("start-backend.ps1", "stop-backend.ps1"), strict=True
    ):
        assert child["arguments"] == api.ps(script, port=PORT)
    assert phase["database_before"] == phase["database_after"] == receipt["database_after_source"]
    assert phase["native_exit"]["witness"] == "independently_held_windows_native_handles"
    for name in ("server", "launcher"):
        assert phase["native_exit"][name] == phase["ready"][name]
        assert type(phase["native_exit"][name + "_exit_code"]) is int
        assert phase["native_exit"][name + "_exit_code"] == 0
    assert read(output / "financial-api-ready-original.json") == phase["ready"]
    assert read(output / "financial-api.json") == phase
    controls = api.stopped_files(output, phase["ready"], port=PORT)
    assert controls == phase["controls"]
    assert [item["url"] for item in phase["http"]] == [
        ORIGIN + "/api/v1/runtime",
        ORIGIN + "/api/v1/ready",
        ORIGIN + PATH,
    ]
    bodies = []
    for entry in phase["http"]:
        assert entry["method"] == "GET" and type(entry["status"]) is int and entry["status"] == 200
        assert all(type(pair) is list and len(pair) == 2 for pair in entry["headers"])
        headers = {key.lower(): value for key, value in entry["headers"]}
        assert headers["content-type"].split(";")[0] == "application/json"
        if entry["url"].endswith("/stock-profile"):
            assert headers["cache-control"] == "no-store"
        assert datetime.fromisoformat(entry["started_at"]) <= datetime.fromisoformat(
            entry["finished_at"]
        )
        bodies.append(api.control.decode(reopen(output, entry["body"])))
    assert bodies[0] == phase["ready"]["runtime"] and bodies[1]["database"]["status"] == "ready"
    admitted = admit_read(
        bodies[2],
        now=finished
        if finished > datetime.fromisoformat(phase["http"][2]["finished_at"])
        else datetime.fromisoformat(phase["http"][2]["finished_at"]),
    )
    assert admitted.profile.snapshot_id == result["snapshot_id"]
    assert admitted.latest_receipt.receipt_id == result["receipt_id"]
    assert admitted.profile.financials.model_dump(mode="json") == collected["batch"]["financials"]
    validate_logs(output, phase)
    manifest_path = output / "browser-manifest.json"
    manifest = read(manifest_path)
    assert sha(raw(manifest_path)) == receipt["manifest_sha256"]
    assert set(manifest) == {
        "contract",
        "schema_revision",
        "origin",
        "created_at",
        "identity",
        "profile",
        "assets",
    }
    assert manifest["contract"] == "stock-financial-metrics-browser/v1"
    assert manifest["schema_revision"] == "0046_forward_simulation" and manifest["origin"] == ORIGIN
    assert manifest["identity"] == receipt["identity"] and manifest["profile"] == bodies[2]
    assert manifest["assets"] == receipt["assets_before"] == receipt["assets_after"] == assets()
    if receipt["with_browser"]:
        from stock_financial_metrics_browser import verify

        assert verify(output, manifest_path) == receipt["browser"]
    else:
        assert "browser" not in receipt
    return receipt


def revalidate(output, *, receipt_name="receipt.json"):
    output = Path(output).resolve()
    receipt = read(output / receipt_name)
    expected = "passed" if receipt["with_browser"] else "backend_verified"
    assert receipt["status"] == expected
    validate_evidence(output, receipt)
    if receipt_name == "receipt.json":
        assert receipt["cleanup_confirmed"] is True
        candidate = read(output / "receipt-before-cleanup.json")
        assert candidate["cleanup_confirmed"] is False
        ignored = {"cleanup_confirmed", "finished_at"}
        assert {key: value for key, value in candidate.items() if key not in ignored} == {
            key: value for key, value in receipt.items() if key not in ignored
        }
    else:
        assert receipt["cleanup_confirmed"] is False
    return receipt
