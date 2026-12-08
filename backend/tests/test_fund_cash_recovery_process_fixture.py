"""Pure interruption-fixture boundaries; never start a process or database."""

import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import fund_cash_recovery_process_fixture as fixture
import pytest

from laicai.market import fund_cash_recovery_contract as contract
from laicai.market.fund_cash_refresh_contract import RefreshRecord, encode_record

NONCE = "a" * 32
DATABASE = "laicai_test_process_" + "b" * 32
FAILURE_KEYS = {
    "contract",
    "error",
    "role",
    "stage",
    "reason_code",
    "process_pid",
    "launcher_pid",
    "reported_child_pid",
    "checked_at",
    "admission_at",
}


@pytest.fixture
def manifest(tmp_path, monkeypatch):
    monkeypatch.setattr(fixture, "ROOT", tmp_path)
    for key in fixture.FLAGS:
        monkeypatch.setenv(key, "1")
    output = tmp_path / "artifacts" / ("fund-cash-recovery-process-" + NONCE)
    guards = output / "guards"
    guards.mkdir(parents=True)
    value = {
        "contract": fixture.CONTRACT,
        "schema_revision": fixture.HEAD,
        "database": DATABASE,
        "oid": 1234,
        "marker": "laicai-process-smoke-owner:" + "c" * 32,
        "directory": str(output),
        "nonce": NONCE,
        "guard_directory": str(guards),
    }
    path = output / "fixture-manifest.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    return path, value


def test_manifest_requires_exact_owned_directory_database_schema_and_guards(manifest):
    path, raw = manifest
    assert fixture.read_manifest(str(path), fresh=True) == raw


@pytest.mark.parametrize("flag", range(2))
def test_flags_fail_before_manifest_or_runtime(monkeypatch, flag, capsys):
    for key in fixture.FLAGS:
        monkeypatch.setenv(key, "1")
    monkeypatch.delenv(fixture.FLAGS[flag])
    monkeypatch.setattr(fixture, "read_manifest", lambda *a, **kw: pytest.fail("manifest read"))
    assert fixture.main(["--manifest", "never-read"]) == 2
    report = json.loads(capsys.readouterr().out)
    assert set(report) == FAILURE_KEYS
    assert report["error"] == "RECOVERY_PROCESS_FIXTURE_REJECTED"
    assert report["stage"] == "flags" and report["reason_code"] == "FIXTURE_FLAGS_REQUIRED"
    assert report["launcher_pid"] is report["reported_child_pid"] is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("extra", True),
        ("schema_revision", "0041_fund_cash_sources"),
        ("database", "laicai_local_20261020"),
        ("database", "laicai_test_process_" + "B" * 32),
        ("oid", True),
        ("oid", 0),
        ("oid", 2**32),
        ("marker", "test"),
        ("nonce", "A" * 32),
        ("nonce", "d" * 32),
        ("contract", "other"),
        ("guard_directory", "relative"),
        ("directory", "relative"),
    ],
)
def test_manifest_bad_identity_and_unknown_fields_reject(manifest, field, value):
    path, raw = manifest
    path.write_text(json.dumps({**raw, field: value}), encoding="utf-8")
    with pytest.raises(fixture.FixtureRejected):
        fixture.read_manifest(str(path), fresh=True)


def test_manifest_duplicate_key_oversize_wrong_filename_and_populated_guards_reject(manifest):
    path, raw = manifest
    original = path.read_text()
    path.write_text(original[:-1] + ',"oid":1234}', encoding="utf-8")
    with pytest.raises(fixture.FixtureRejected):
        fixture.read_manifest(str(path), fresh=True)
    path.write_bytes(b" " * 16385)
    with pytest.raises(fixture.FixtureRejected):
        fixture.read_manifest(str(path), fresh=True)
    path.write_text(original)
    other = path.with_name("manifest.json")
    other.write_text(original)
    with pytest.raises(fixture.FixtureRejected):
        fixture.read_manifest(str(other), fresh=True)
    (path.parent / "guards" / "existing.guard").write_text("old")
    with pytest.raises(fixture.FixtureRejected):
        fixture.read_manifest(str(path), fresh=True)
    assert fixture.read_manifest(str(path), fresh=False) == raw


@pytest.mark.parametrize("name", fixture._CONTROLS)
@pytest.mark.parametrize("suffix", ["", ".pending"])
def test_existing_control_or_incomplete_publish_is_not_adopted(manifest, name, suffix):
    path, _ = manifest
    (path.parent / (name + suffix)).write_bytes(b"")
    with pytest.raises(fixture.FixtureRejected):
        fixture.read_manifest(str(path), fresh=True)


def test_publish_exclusive_fsync_before_rename_and_no_partial_final(manifest, monkeypatch):
    path, _ = manifest
    target = path.parent / "parent-ready.json"
    events = []
    rename = fixture.os.rename

    def publish(source, destination):
        assert not destination.exists()
        assert json.loads(source.read_bytes()) == {"complete": True}
        events.append("rename")
        rename(source, destination)

    monkeypatch.setattr(fixture.os, "fsync", lambda fd: events.append("fsync"))
    monkeypatch.setattr(fixture.os, "rename", publish)
    fixture._publish(target, {"complete": True})
    assert events == ["fsync", "rename"]
    assert not target.with_name(target.name + ".pending").exists()
    with pytest.raises(fixture.FixtureRejected):
        fixture._publish(target, {"replacement": True})
    assert json.loads(target.read_bytes()) == {"complete": True}


@pytest.mark.parametrize("raw", [b"", b"yes", (NONCE + "\r\n").encode(), b"b" * 32 + b"\n"])
def test_control_is_exact_nonce_newline_and_pending_is_not_a_signal(manifest, raw):
    path, _ = manifest
    target = path.parent / "parent-exit"
    target.with_name(target.name + ".pending").write_bytes(raw)
    assert fixture._control(target, NONCE) is False
    target.write_bytes(raw)
    with pytest.raises(fixture.FixtureRejected):
        fixture._control(target, NONCE)
    target.write_bytes((NONCE + "\n").encode())
    assert fixture._control(target, NONCE) is True


def test_child_environment_has_no_dsn_pg_runtime_or_pythonpath(monkeypatch):
    for key in list(fixture.os.environ):
        monkeypatch.delenv(key)
    for key in [
        "LAICAI_DATABASE_URL",
        "PGPASSWORD",
        "PGSERVICE",
        "PYTHONPATH",
        "LAICAI_FUND_CASH_GUARD_DIR",
        "LAICAI_FUND_CASH_SOURCES_ENABLED",
    ]:
        monkeypatch.setenv(key, "private")
    monkeypatch.setenv("SystemRoot", "safe-system")
    assert {key.upper(): value for key, value in fixture._child_environment().items()} == {
        "SYSTEMROOT": "safe-system",
        **{key: "1" for key in fixture.FLAGS},
        "PYTHONIOENCODING": "utf-8",
    }


def test_child_admits_native_guard_before_manifest_and_no_runtime_load(manifest, monkeypatch):
    path, _ = manifest
    events = []
    original = fixture.read_manifest
    monkeypatch.setattr(fixture, "_guard_admit", lambda *args: events.append(("admit", args)))
    monkeypatch.setattr(fixture, "_load_runtime", lambda: pytest.fail("child runtime import"))

    def read(*args, **kwargs):
        events.append("manifest")
        return original(*args, **kwargs)

    monkeypatch.setattr(fixture, "read_manifest", read)
    monkeypatch.setattr(fixture, "_control", lambda *args: True)
    assert fixture._guard_child(str(path), "123", "anchor", 123.0) == 0
    assert events == [("admit", ("123", "anchor")), "manifest"]
    admitted = json.loads((path.parent / "child-admitted.json").read_bytes())
    assert set(admitted) == {"contract", "pid", "admitted_at"}
    assert admitted["pid"] == fixture.os.getpid()
    assert datetime.fromisoformat(admitted["admitted_at"]).utcoffset() == timedelta(0)


@pytest.mark.parametrize("deadline", ["nan", "inf", "-1", "131", "100", "private"])
def test_child_deadline_cannot_extend_original_thirty_seconds(monkeypatch, deadline, capsys):
    for key in fixture.FLAGS:
        monkeypatch.setenv(key, "1")
    monkeypatch.setattr(fixture.time, "monotonic", lambda: 100.0)
    monkeypatch.setattr(fixture, "_watchdog", lambda *args: pytest.fail("watchdog allocated"))
    assert fixture.main(["--guard-child", "path", "handle", "anchor", deadline]) == 2
    assert "private" not in capsys.readouterr().out


def test_parent_starts_shared_deadline_before_manifest_and_child_uses_same_deadline(
    monkeypatch, tmp_path
):
    for key in fixture.FLAGS:
        monkeypatch.setenv(key, "1")
    events = []
    timer = SimpleNamespace(cancel=lambda: events.append("cancel"))
    monkeypatch.setattr(fixture.time, "monotonic", lambda: 100.0)
    monkeypatch.setattr(
        fixture, "_watchdog", lambda end: (events.append(("watchdog", end)), timer)[1]
    )
    monkeypatch.setattr(
        fixture,
        "read_manifest",
        lambda *a, **kw: events.append("manifest") or {"directory": str(tmp_path)},
    )
    monkeypatch.setattr(fixture, "_parent", lambda path, raw, end: events.append(("parent", end)))
    fixture.main(["--manifest", "somewhere"])
    assert events == [("watchdog", 130.0), "manifest", ("parent", 130.0), "cancel"]
    events.clear()
    monkeypatch.setattr(
        fixture, "_guard_child", lambda *args: events.append(("child", args[-1])) or 0
    )
    assert fixture.main(["--guard-child", "path", "handle", "anchor", "125"]) == 0
    assert events == [("watchdog", 125.0), ("child", 125.0), "cancel"]


def test_factory_wraps_original_guard_without_replacing_its_identity():
    original = Mock(return_value=object())
    captured = []
    wrapped = fixture._capture_factory(original, captured)
    held = wrapped("root", "attempt")
    assert held is original.return_value is captured[0]
    original.assert_called_once_with("root", "attempt")
    with pytest.raises(fixture.FixtureRejected):
        wrapped("root", "attempt")
    original.assert_called_once()


def _runtime():
    return {"text": lambda value: value}


@pytest.mark.parametrize("index,value", [(0, "wrong"), (1, True), (1, 4321), (2, "wrong"), (3, 1)])
def test_real_database_identity_mismatch_rejects(manifest, index, value):
    _, raw = manifest
    row = [raw["database"], raw["oid"], raw["marker"], True]
    row[index] = value
    connection = SimpleNamespace(
        execute=lambda query: SimpleNamespace(one=lambda: row), scalar=lambda query: fixture.HEAD
    )
    engine = SimpleNamespace(connect=lambda: nullcontext(connection))
    with pytest.raises(fixture.FixtureRejected):
        fixture._identity(_runtime(), engine, raw)


def test_settings_reject_wrong_target_query_other_gates_guard_and_pg_override(
    manifest, monkeypatch
):
    from sqlalchemy.engine import make_url

    from laicai.platform.config import Settings

    _, raw = manifest
    for key in list(fixture.os.environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("LAICAI_FUND_CASH_GUARD_DIR", raw["guard_directory"])
    settings = Settings(
        database_url=f"postgresql+psycopg://laicai:secret@127.0.0.1:15432/{DATABASE}",
        fund_cash_sources_enabled=True,
    )
    runtime = {"Settings": lambda: settings, "make_url": make_url, "SCHEMA_REVISION": fixture.HEAD}
    assert fixture._settings(runtime, raw) is settings
    for changes in [
        dict(fund_profiles_enabled=True),
        dict(fund_cash_sources_enabled=False),
        dict(database_url="postgresql+psycopg://laicai:secret@localhost:15432/" + DATABASE),
        dict(database_url=settings.require_database_url() + "?options=private"),
    ]:
        altered = settings.model_copy(update=changes)
        if "database_url" in changes:
            altered = Settings(**{**settings.model_dump(), **changes})
        with pytest.raises(fixture.FixtureRejected):
            fixture._settings({**runtime, "Settings": lambda value=altered: value}, raw)
    monkeypatch.setenv("PGPASSWORD", "private")
    with pytest.raises(fixture.FixtureRejected):
        fixture._settings(runtime, raw)


def _pending_case(manifest, monkeypatch):
    _, raw = manifest
    now = datetime.now(UTC) - timedelta(seconds=1)
    record = RefreshRecord(
        now, None, None, None, 0, "in_progress", "FUND_CASH_REFRESH_IN_PROGRESS", None, None
    )
    anchor = {
        "version": "fund-cash-process-guard/v1",
        "attempt_id": "a" * 32,
        "host_fingerprint": "b" * 64,
        "device": "c" * 16,
        "file_id": "d" * 32,
        "content_sha256": "e" * 64,
    }
    started = contract.build_started(
        record,
        attempt_id=anchor["attempt_id"],
        database_name=raw["database"],
        database_oid=raw["oid"],
        source_head=None,
        guard=anchor,
    )
    current = SimpleNamespace(ordinal=1, started=started, rearm=None, consumed=None)
    runtime = {
        "Session": lambda *a, **kw: nullcontext(None),
        "contract": contract,
        "encode_record": encode_record,
        "refresh": SimpleNamespace(
            _validated_state=lambda *a, **kw: record, _values=lambda session: encode_record(record)
        ),
        "journal": SimpleNamespace(load_state=lambda *a, **kw: current),
    }
    monkeypatch.setattr(fixture, "_identity", lambda *args: None)
    return runtime, raw, SimpleNamespace(anchor=lambda: anchor), now, current


def test_pending_requires_committed_exact_three_keys_started_and_original_guard(
    manifest, monkeypatch
):
    runtime, raw, held, now, current = _pending_case(manifest, monkeypatch)
    values, original = fixture._pending(runtime, object(), raw, held, now)
    assert original == current.started.model_dump(mode="json")
    assert (
        contract.pending_digest(runtime["refresh"]._validated_state())
        == original["original_pending_digest"]
    )
    assert len(values) == 3
    runtime["refresh"]._values = lambda session: {**values, "extra": "no"}
    with pytest.raises(fixture.FixtureRejected):
        fixture._pending(runtime, object(), raw, held, now)
    runtime["refresh"]._values = lambda session: values
    current.ordinal = 2
    with pytest.raises(fixture.FixtureRejected):
        fixture._pending(runtime, object(), raw, held, now)


def test_interrupt_uses_guard_inheritance_no_dsn_and_waits_controller_before_exit(
    manifest, monkeypatch
):
    path, raw = manifest
    monkeypatch.setattr(fixture.sys, "executable", "venv-wrapper-must-not-be-used")
    monkeypatch.setattr(fixture.sys, "_base_executable", "original-base-interpreter")
    now = datetime.now(UTC) - timedelta(seconds=1)
    events = []
    inherited = {
        "arguments": ["native-handle", "native-anchor"],
        "popen_options": {"close_fds": False},
    }
    held = SimpleNamespace(inheritance=lambda: nullcontext(inherited))
    monkeypatch.setattr(fixture, "_pending", lambda *args: ({"three": "keys"}, {"original": True}))
    monkeypatch.setattr(fixture, "_birth", lambda child: "123456")
    monkeypatch.setattr(
        fixture, "_control", lambda target, nonce: events.append(target.name) or True
    )
    child = SimpleNamespace(pid=1234, poll=lambda: None)

    def popen(command, **options):
        assert command[:3] == [fixture.sys._base_executable, "-I", "-S"]
        assert command[0] != fixture.sys.executable
        assert command[-3:] == ["native-handle", "native-anchor", "123.0"]
        assert options["close_fds"] is False
        assert options["stdin"] == fixture.subprocess.DEVNULL
        assert "LAICAI_DATABASE_URL" not in options["env"]
        assert not any(key.startswith("PG") for key in options["env"])
        fixture._publish(
            path.parent / "child-admitted.json",
            {
                "contract": "fund-cash-recovery-guard-child/v1",
                "pid": child.pid,
                "admitted_at": datetime.now(UTC).isoformat(),
            },
        )
        events.append("spawn")
        return child

    def exit_parent(code):
        events.append(("exit", code))
        raise fixture.FixtureInterrupted()

    monkeypatch.setattr(fixture.subprocess, "Popen", popen)
    monkeypatch.setattr(fixture.os, "_exit", exit_parent)
    with pytest.raises(fixture.FixtureInterrupted):
        fixture._interrupt({}, object(), raw, path, [held], now, 123.0)
    ready = json.loads((path.parent / "parent-ready.json").read_bytes())
    assert set(ready) == {
        "contract",
        "schema_revision",
        "database",
        "oid",
        "marker",
        "parent_pid",
        "parent_started_at",
        "child_pid",
        "birth",
        "pending_values",
        "original_started",
        "child_admitted_at",
    }
    assert ready["child_pid"] == child.pid and ready["birth"] == "123456"
    assert events == ["spawn", "parent-exit", ("exit", 23)]


def test_callback_failure_is_baseexception_not_an_ordinary_source_failure(manifest, monkeypatch):
    path, raw = manifest
    runtime, _, _, _, _ = _pending_case(manifest, monkeypatch)
    engine = SimpleNamespace(dispose=Mock())
    runtime.update(
        create_database_engine=lambda settings: engine,
        recovery=SimpleNamespace(
            guards=SimpleNamespace(create_guard=Mock()), _head=lambda *args: None
        ),
    )
    runtime["refresh"]._validated_state = lambda *a, **kw: None
    runtime["journal"].load_state = lambda *a, **kw: SimpleNamespace(started=None)

    def sweep(engine, *, now, collect):
        assert type(now) is datetime and now.utcoffset() == timedelta(0)
        try:
            collect()
        except Exception:
            pytest.fail("Would overwrite pending as failed")

    runtime["refresh"].sweep = sweep
    monkeypatch.setattr(fixture, "_load_runtime", lambda: runtime)
    monkeypatch.setattr(fixture, "_settings", lambda *args: object())
    monkeypatch.setattr(
        fixture, "_interrupt", lambda *args: (_ for _ in ()).throw(ValueError("private"))
    )
    with pytest.raises(fixture.FixtureInterrupted):
        fixture._parent(path, raw, 123)
    engine.dispose.assert_called_once_with()


def test_mismatched_launcher_and_reported_pid_are_sealed_without_admitting_ready(
    manifest, monkeypatch, capsys
):
    path, raw = manifest
    now = datetime.now(UTC) - timedelta(seconds=1)
    child = SimpleNamespace(pid=1234, poll=lambda: None)
    held = SimpleNamespace(
        inheritance=lambda: nullcontext(
            {
                "arguments": ["handle", "anchor"],
                "popen_options": {},
            }
        )
    )
    birth = Mock(side_effect=AssertionError("must not capture wrong process as admitted child"))
    monkeypatch.setattr(fixture, "_birth", birth)
    monkeypatch.setattr(fixture, "_pending", lambda *args: ({"three": "keys"}, {"original": True}))
    monkeypatch.setattr(fixture, "_watchdog", lambda end: SimpleNamespace(cancel=lambda: None))

    def spawn(*args, **kwargs):
        fixture._publish(
            path.parent / "child-admitted.json",
            {
                "contract": "fund-cash-recovery-guard-child/v1",
                "pid": 5678,
                "admitted_at": datetime.now(UTC).isoformat(),
            },
        )
        return child

    monkeypatch.setattr(fixture.subprocess, "Popen", spawn)
    monkeypatch.setattr(
        fixture,
        "_parent",
        lambda path, value, deadline: fixture._interrupt(
            {},
            object(),
            value,
            path,
            [held],
            now,
            deadline,
        ),
    )
    assert fixture.main(["--manifest", str(path)]) == 2
    report = json.loads(capsys.readouterr().out)
    assert set(report) == FAILURE_KEYS
    assert report["contract"] == "fund-cash-recovery-process-failure/v1"
    assert report["role"] == "parent" and report["stage"] == "admission_pid"
    assert report["reason_code"] == "FIXTURE_CHILD_PID_MISMATCH"
    assert report["launcher_pid"] == child.pid and report["reported_child_pid"] == 5678
    assert json.loads((path.parent / "parent-failure.json").read_bytes()) == report
    assert not (path.parent / "parent-failure.json.pending").exists()
    assert not (path.parent / "parent-ready.json").exists()
    assert not (path.parent / "parent-ready.json.pending").exists()
    birth.assert_not_called()


@pytest.mark.parametrize("stage", list(fixture._STAGES))
def test_failure_stage_mapping_is_closed_and_never_prints_exception_text(
    monkeypatch, capsys, stage
):
    for key in fixture.FLAGS:
        monkeypatch.setenv(key, "1")
    monkeypatch.setattr(fixture, "_watchdog", lambda deadline: SimpleNamespace(cancel=lambda: None))

    def fail(*args, **kwargs):
        fixture._mark(stage)
        raise RuntimeError("PRIVATE_DSN response body arbitrary error.code")

    monkeypatch.setattr(fixture, "read_manifest", fail)
    assert fixture.main(["--manifest", "never-admitted"]) == 2
    output = capsys.readouterr().out
    report = json.loads(output)
    assert set(report) == FAILURE_KEYS and report["stage"] == stage
    assert report["reason_code"] == fixture._STAGES[stage]
    assert "PRIVATE" not in output and "response body" not in output


def test_diagnostic_publish_failure_still_emits_same_closed_record(monkeypatch, capsys, tmp_path):
    fixture._DIAGNOSTIC.clear()
    fixture._DIAGNOSTIC.update(role="guard_child", stage="child_release")
    monkeypatch.setattr(fixture, "_OUTPUT", tmp_path)
    monkeypatch.setattr(fixture, "_publish", Mock(side_effect=OSError("PRIVATE filesystem text")))
    fixture._failure_report()
    output = capsys.readouterr().out
    report = json.loads(output)
    assert set(report) == FAILURE_KEYS
    assert report["role"] == "guard_child"
    assert report["reason_code"] == "FIXTURE_CHILD_RELEASE_CONTROL_UNCONFIRMED"
    assert "PRIVATE" not in output
    fixture._publish.assert_called_once_with(tmp_path / "child-failure.json", report)
