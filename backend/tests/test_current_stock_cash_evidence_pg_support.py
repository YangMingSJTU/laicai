"""Offline original-byte/clock/delta admission; no DB, socket or source IO."""

import base64
import hashlib
import json
import subprocess
import sys
import time
from contextlib import nullcontext
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import current_stock_cash_evidence_pg as support
import process_database_support as databases
import pytest
from pydantic import SecretStr
from test_moutai_cash_evidence_collection import NOW, bundle
from test_stock_cash_evidence_pg import CleanupUnconfirmed

from laicai.market.stock_cash_evidence_contract import assemble, database_stamp, public_evidence
from laicai.platform.config import Settings


@pytest.fixture
def originals(tmp_path):
    batch = assemble(bundle())
    payload = batch.model_dump(mode="json")
    common = {
        "instrument_id": batch.instrument_id,
        "started_at": batch.bundle.started_at,
        "completed_at": batch.bundle.completed_at,
        "recorded_at": database_stamp(NOW + timedelta(seconds=1)),
        "payload": payload,
    }
    snapshot = {"id": batch.semantic_digest, "first_receipt_id": batch.receipt_digest, **common}
    receipt = {
        "id": batch.receipt_digest,
        "snapshot_id": batch.semantic_digest,
        "ordinal": 1,
        **common,
    }
    value = {"snapshot": snapshot, "receipt": receipt, "batch": payload}
    support.save(tmp_path, "private-evidence.json", value)
    (tmp_path / "documents").mkdir()
    for doc in batch.bundle.documents:
        support.save_raw(
            tmp_path, "documents/" + doc.kind + ".pdf", base64.b64decode(doc.raw_pdf_base64)
        )
        support.save_raw(
            tmp_path,
            "documents/" + doc.kind + ".txt",
            "\n".join(f"--- PAGE {page.number} ---\n{page.text}" for page in doc.pages).encode(),
        )
        support.save(
            tmp_path,
            "documents/" + doc.kind + ".json",
            doc.model_dump(mode="json", exclude={"raw_pdf_base64"}),
        )
    result = {
        "status": "stored_evidence",
        "snapshot_id": snapshot["id"],
        "receipt_id": receipt["id"],
        "snapshot_created": True,
        "receipt_created": True,
    }
    return tmp_path, batch, value, result


def replace(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def test_saved_private_snapshot_receipt_raw_four_pdfs_and_selected_text(originals):
    output, batch, _, result = originals
    verified, row = support.validate_originals(output, result)
    assert verified == batch and row.ordinal == 1


@pytest.mark.parametrize(
    "kind",
    [
        "snapshot-id",
        "receipt-id",
        "snapshot-clock",
        "receipt-clock",
        "ordinal",
        "extra-row",
        "bad-latest-payload",
    ],
)
def test_corrupt_original_rows_are_not_admitted(originals, kind):
    output, _, value, result = originals
    changed = deepcopy(value)
    if kind == "snapshot-id":
        changed["snapshot"]["id"] = "a" * 64
    elif kind == "receipt-id":
        changed["receipt"]["id"] = "b" * 64
    elif kind == "snapshot-clock":
        changed["snapshot"]["started_at"] = "2026-10-24T01:00:00.0000001Z"
    elif kind == "receipt-clock":
        changed["receipt"]["recorded_at"] = database_stamp(NOW - timedelta(seconds=1))
    elif kind == "ordinal":
        changed["receipt"]["ordinal"] = 2
    elif kind == "extra-row":
        changed["receipt"]["private"] = True
    elif kind == "bad-latest-payload":
        changed["receipt"]["payload"]["receipt_digest"] = "c" * 64
    replace(output / "private-evidence.json", changed)
    with pytest.raises((ValueError, support.Rejected)):
        support.validate_originals(output, result)


@pytest.mark.parametrize("suffix", ["pdf", "txt", "json"])
def test_actual_saved_document_bytes_and_metadata_are_reopened(originals, suffix):
    output, _, _, result = originals
    (output / ("documents/interim_notice." + suffix)).write_bytes(b"CHANGED")
    with pytest.raises((ValueError, support.Rejected)):
        support.validate_originals(output, result)


@pytest.fixture
def http(originals):
    output, batch, private, _ = originals
    value = {
        "contract": "stock-cash-evidence-read/v1",
        "scope": "real",
        "instrument_id": batch.instrument_id,
        "state": "stored",
        "checked_at": database_stamp(NOW + timedelta(seconds=2)),
        "snapshot_id": batch.semantic_digest,
        "receipt_id": batch.receipt_digest,
        "receipt_ordinal": 1,
        "recorded_at": private["receipt"]["recorded_at"],
        "started_at": batch.bundle.started_at,
        "completed_at": batch.bundle.completed_at,
        "evidence": public_evidence(batch),
    }
    body = json.dumps(value).encode()
    proof = {
        "method": "GET",
        "url": support.ORIGIN + support.ENDPOINT,
        "status": 200,
        "headers": [["Cache-Control", "no-store"], ["Content-Type", "application/json"]],
        "started_at": database_stamp(NOW + timedelta(seconds=1)),
        "finished_at": database_stamp(NOW + timedelta(seconds=3)),
        **support.save_raw(output, "http-body.json", body),
    }
    return output, value, proof


def test_original_tcp_body_and_actual_request_bounds(http):
    output, value, proof = http
    assert support.validate_http(output, proof) == value


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", 503),
        ("bytes", 0),
        ("sha256", "0" * 64),
        ("method", "POST"),
        ("url", "http://127.0.0.1:8000" + support.ENDPOINT),
        ("file", "planned.json"),
        ("headers", [["Content-Type", "application/json"]]),
        ("started_at", "2026-10-24T01:00:04+00:00"),
        ("finished_at", "2026-10-24T01:00:01+00:00"),
    ],
)
def test_tcp_proof_does_not_accept_planned_body_or_outside_clock(http, field, value):
    output, _, proof = http
    with pytest.raises(support.Rejected):
        support.validate_http(output, {**proof, field: value})


def test_http_closed_model_is_revalidated_not_only_preexisting_hash(http):
    output, value, proof = http
    value["evidence"]["economic_coverage"] = "complete"
    body = json.dumps(value).encode()
    (output / "http-body.json").write_bytes(body)
    proof.update(bytes=len(body), sha256=hashlib.sha256(body).hexdigest())
    with pytest.raises(ValueError):
        support.validate_http(output, proof)


@pytest.mark.parametrize(
    "change",
    [
        {"status": "unconfirmed"},
        {"receipt_created": False},
        {"snapshot_created": 1},
        {"snapshot_id": "a"},
        {"extra": None},
    ],
)
def test_normal_cli_stdout_contract_is_closed(originals, change):
    with pytest.raises(support.Rejected):
        support.validate_cli({**originals[3], **change})


def test_duplicate_or_nonfinite_cli_json_is_rejected():
    for body in (b'{"status":1,"status":2}', b'{"value":NaN}'):
        with pytest.raises(ValueError):
            support.files.strict_json(body)


def catalogs():
    before = {
        "catalog": {
            "logical": {
                "schema": {"fixed": True},
                "instruments": {"count": 2, "sha256": "fixed"},
                **{name: {"count": 0, "sha256": "empty"} for name in support.TABLES},
            },
            "protection_and_sequences": {"fixed": True},
        },
        "sequence_runtime": {"seq": [1, False]},
    }
    after = deepcopy(before)
    for name in support.TABLES:
        after["catalog"]["logical"][name] = {"count": 1, "sha256": "new"}
    return before, after


def test_only_one_fact_and_one_receipt_change_all_other_rows_and_sequences_fixed():
    support.source_delta(*catalogs())


@pytest.mark.parametrize(
    "kind", ["capability", "sequence", "protection", "new-table", "two-receipts", "preexisting"]
)
def test_collection_delta_cannot_expand_finance_or_structure(kind):
    before, after = catalogs()
    if kind == "capability":
        after["catalog"]["logical"]["instruments"]["sha256"] = "changed"
    elif kind == "sequence":
        after["sequence_runtime"]["seq"] = [2, True]
    elif kind == "protection":
        after["catalog"]["protection_and_sequences"]["fixed"] = False
    elif kind == "new-table":
        after["catalog"]["logical"]["unexpected"] = {}
    elif kind == "two-receipts":
        after["catalog"]["logical"]["stock_cash_evidence_receipts"]["count"] = 2
    else:
        before["catalog"]["logical"]["stock_cash_evidence_receipts"]["count"] = 1
    with pytest.raises(support.Rejected):
        support.source_delta(before, after)


def test_only_normal_cli_environment_enables_independent_source_gate(monkeypatch):
    monkeypatch.setenv("PRIVATE_ENV", "PRIVATE")
    configuration = Settings(
        database_url=SecretStr(
            "postgresql+psycopg://laicai:PRIVATE@127.0.0.1:15432/laicai_test_process_" + "a" * 32
        ),
        **dict.fromkeys((*support.GATES, *support.EXTRA_GATES), False),
        auth_enabled=False,
    )
    environment = support.cli_environment(configuration)
    assert environment["LAICAI_STOCK_CASH_EVIDENCE_ENABLED"] == "1"
    assert environment["LAICAI_AUTH_ENABLED"] == "0" and "PRIVATE_ENV" not in environment
    assert all(environment["LAICAI_" + gate.upper()] == "0" for gate in support.GATES)
    assert "PRIVATE" not in repr(environment)


@pytest.mark.parametrize("gate", [*support.GATES, *support.EXTRA_GATES, "auth_enabled"])
def test_parent_and_api_configuration_must_not_enable_a_gate(gate):
    configuration = Settings(
        database_url=SecretStr(
            "postgresql+psycopg://laicai:PRIVATE@127.0.0.1:15432/laicai_test_process_" + "a" * 32
        ),
        **dict.fromkeys((*support.GATES, *support.EXTRA_GATES), False),
        auth_enabled=False,
    )
    configuration = configuration.model_copy(update={gate: True})
    with pytest.raises(support.Rejected):
        support.cli_environment(configuration)


@pytest.mark.parametrize("remaining", [0, -1, 221])
def test_parent_shared_deadline_cannot_restart_or_extend_case_budget(monkeypatch, remaining):
    monkeypatch.setattr(support, "now", lambda: database_stamp(NOW))
    monkeypatch.setenv(support.DEADLINE_ENV, database_stamp(NOW + timedelta(seconds=remaining)))
    with pytest.raises(support.Rejected):
        support.case_deadline()


def test_parent_shared_deadline_keeps_four_prior_tests_inside_original220(monkeypatch):
    monkeypatch.setattr(support, "now", lambda: database_stamp(NOW))
    monkeypatch.setenv(support.DEADLINE_ENV, database_stamp(NOW + timedelta(seconds=190)))
    monkeypatch.setattr(support.time, "monotonic", lambda: 1000)
    assert support.case_deadline() == 1190


@pytest.mark.parametrize("fault", [None, "nonzero", "timeout", "duplicate-json", "birth-mismatch"])
def test_cli_uses_original_closed_stdout_exit_and_native_birth_only(originals, monkeypatch, fault):
    output, _, _, result = originals
    born = {
        "pid": 1234,
        "created_at_ticks": "134372737224851029",
        "witness": "original_windows_process_handle",
    }
    monkeypatch.setattr(support, "cli_command", lambda: ["not-executed"])
    monkeypatch.setattr(support, "cli_environment", lambda value: {})
    births = iter(
        [born, {**born, "created_at_ticks": "134372737224851030"}]
        if fault == "birth-mismatch"
        else [born, born]
    )
    monkeypatch.setattr(support.native, "_birth", lambda child: next(births))

    def spawn(command, **options):
        assert command == ["not-executed"]
        body = json.dumps(result).encode()
        if fault == "duplicate-json":
            body = body[:-1] + b',"status":"stored_evidence"}'
        options["stdout"].write(body)
        options["stderr"].write(b"")

        def wait(timeout):
            assert 60 <= timeout <= 75
            if fault == "timeout":
                raise subprocess.TimeoutExpired("not-executed", timeout)
            return 1 if fault == "nonzero" else 0

        return SimpleNamespace(pid=1234, wait=wait)

    monkeypatch.setattr(support.subprocess, "Popen", spawn)
    receipt = {}
    if fault is None:
        assert support.run_cli(None, output, time.monotonic() + 220, receipt) == result
        assert support.document(output, "cli.json")["exit_confirmed"] is True
    else:
        with pytest.raises(support.Unconfirmed) as error:
            support.run_cli(None, output, time.monotonic() + 220, receipt)
        assert error.value.code == support.UNKNOWN
        assert (output / "cli-unknown.json").is_file() and not (output / "cli.json").exists()


def test_no_source_launch_if_shared_case_can_no_longer_hold_original55(monkeypatch, tmp_path):
    monkeypatch.setattr(
        support.subprocess, "Popen", lambda *args, **kwargs: pytest.fail("source launch")
    )
    with pytest.raises(support.Unconfirmed):
        support.run_cli(None, tmp_path, time.monotonic() + 160, {})


def test_primary_source_unknown_bridges_to_owned_database_retention(monkeypatch, tmp_path):
    disposed = []
    engine = SimpleNamespace(
        dispose=lambda: disposed.append(True),
        connect=lambda: nullcontext(SimpleNamespace(scalar=lambda query: 0)),
    )
    monkeypatch.setattr(support, "create_database_engine", lambda settings: engine)
    monkeypatch.setattr(support.generic_browser, "asset_manifest", lambda: {"index.html": "0" * 64})
    monkeypatch.setattr(support, "identity", lambda *args: {})
    monkeypatch.setattr(support, "snapshot", lambda *args: {"closed": True})
    monkeypatch.setattr(
        support,
        "run_cli",
        lambda *args: (_ for _ in ()).throw(support.Unconfirmed(support.UNKNOWN)),
    )
    with pytest.raises(support.Unconfirmed) as error:
        support.exercise(
            SimpleNamespace(settings=None),
            tmp_path,
            {},
            browser_callback=lambda *args: pytest.fail("browser"),
        )
    assert error.value.code == support.UNKNOWN and len(disposed) == 2


@pytest.fixture
def owned_context(monkeypatch):
    calls = []
    monkeypatch.setattr(databases, "_connect", lambda settings: object())
    monkeypatch.setattr(databases, "_fetchone", lambda *args, **kwargs: ("postgres", 10))
    monkeypatch.setattr(databases, "_metadata", lambda *args: (16384, 10, None))
    monkeypatch.setattr(databases, "_assert_owned", lambda *args: calls.append("owned"))
    monkeypatch.setattr(databases, "_assert_target", lambda *args: calls.append("target"))
    monkeypatch.setattr(databases, "_migrate", lambda *args: calls.append("migrate"))
    monkeypatch.setattr(
        databases, "_execute", lambda connection, query, **kwargs: calls.append(str(query))
    )
    monkeypatch.setattr(databases, "_close", lambda *args: calls.append("close"))
    source = Settings(
        database_url=SecretStr(
            "postgresql+psycopg://laicai:PRIVATE@127.0.0.1:15432/laicai_test_stock_cash_evidence_admin"
        )
    )
    return source, calls


@pytest.mark.parametrize("kind", ["evidence-reopen", "chain-cleanup", "storage-cleanup"])
def test_actual_owned_context_preserves_unknown_without_drop_and_keeps_exception_identity(
    owned_context, kind
):
    source, calls = owned_context
    failure = (
        CleanupUnconfirmed("unused")
        if kind == "storage-cleanup"
        else support.Unconfirmed(support.UNKNOWN)
    )
    with pytest.raises(type(failure)) as original:
        with databases.isolated_process_database(
            source, preserve_on_error_codes=frozenset({failure.code})
        ):
            raise failure
    assert original.value is failure
    assert not any("DROP DATABASE" in call for call in calls)
    assert calls[-2:] == ["owned", "close"]


def test_real_receipt_reopen_failure_is_inside_retaining_owned_context(
    owned_context, monkeypatch, tmp_path
):
    source, calls = owned_context
    monkeypatch.setattr(support, "save", lambda *args: None)
    with pytest.raises(support.Unconfirmed) as failure:
        with databases.isolated_process_database(
            source, preserve_on_error_codes=frozenset({support.UNKNOWN})
        ):
            support.admit_before_cleanup(
                tmp_path, {"status": "unknown", "cleanup_confirmed": False}
            )
    assert vars(failure.value)["code"] == support.UNKNOWN
    assert isinstance(failure.value.__cause__, FileNotFoundError)
    assert not any("DROP DATABASE" in call for call in calls)


def test_only_confirmed_candidate_can_leave_normal_owned_context(
    owned_context, monkeypatch, tmp_path
):
    source, calls = owned_context
    verified = []
    monkeypatch.setattr(
        support, "validate_evidence", lambda output, receipt: verified.append(receipt)
    )
    receipt = {"status": "unknown", "cleanup_confirmed": False, "proof": "original"}
    with databases.isolated_process_database(
        source, preserve_on_error_codes=frozenset({support.UNKNOWN})
    ):
        support.admit_before_cleanup(tmp_path, receipt)
    assert verified == [receipt]
    assert sum("DROP DATABASE" in call for call in calls) == 1


IMPORT_PROBE = """import json,os,runpy,sys
def audit(event,args):
    if event.startswith('socket.') or event=='subprocess.Popen':
        raise AssertionError('IMPORT_PROBE_FORBIDS_NETWORK_AND_SUBPROCESS')
sys.addaudithook(audit)
def probe(*args,**kwargs):
    import pathlib,sysconfig,pydantic,pypdf,time
    from types import SimpleNamespace
    from laicai.market.providers import _moutai_cash_evidence_bootstrap as bootstrap
    from laicai.market.providers import _moutai_cash_evidence_child as source_child
    from laicai.market.providers import moutai_cash_evidence_collection as source
    commands=[]
    def capture(command,**kwargs):
        commands.append(command)
        kwargs['stdout'].write(b'{}')
        kwargs['stdout'].flush()
        return SimpleNamespace(returncode=0,poll=lambda:0,wait=lambda timeout:0)
    source.subprocess.Popen=capture
    source._run_child(deadline=time.monotonic()+55,started_at='2026-10-24T00:00:00Z')
    assert len(commands)==1
    value={'pid':os.getpid(),'executable':sys.executable,'base_executable':sys._base_executable,
           'prefix':sys.prefix,'purelib':sysconfig.get_path('purelib'),
           'pydantic_file':pydantic.__file__,'pypdf_file':pypdf.__file__,
           'bootstrap_file':bootstrap.__file__,'source_child_file':source_child.__file__,
           'source_command':commands[0]}
    print(json.dumps(value,sort_keys=True))
runpy.run_module=probe
"""

DESCENDANT_IMPORT_PROBE = """import json,os,sys
def audit(event,args):
    if event.startswith('socket.') or event=='subprocess.Popen':
        raise AssertionError('IMPORT_PROBE_FORBIDS_NETWORK_AND_SUBPROCESS')
sys.addaudithook(audit)
sys.path[:0]=[sys.argv[1],sys.argv[2]]
try:
    import pydantic,pypdf
    from laicai.market.providers import _moutai_cash_evidence_bootstrap as bootstrap
    from laicai.market.providers import _moutai_cash_evidence_child as source_child
    print(json.dumps({'status':'imports_ready','pid':os.getpid(),'pydantic_file':pydantic.__file__,
          'pypdf_file':pypdf.__file__,'bootstrap_file':bootstrap.__file__,
          'source_child_file':source_child.__file__},sort_keys=True))
except ImportError as error:
    print(json.dumps({'status':'dependency_unavailable','failure_type':type(error).__name__}))
    raise SystemExit(3)
"""


def _import_only(command, environment, *, direct):
    deadline = time.monotonic() + 10
    process = subprocess.Popen(
        command,
        env=environment,
        cwd=support.ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        birth = support.native._birth(process)
        # One original 10-second test deadline includes exact-probe cleanup.
        stdout, stderr = process.communicate(timeout=max(0, deadline - time.monotonic() - 2))
        assert support.native._birth(process) == birth and len(stdout) <= 8192 and stderr == b""
        value = support.files.strict_json(stdout)
        if direct and process.returncode == 0:
            assert value["pid"] == process.pid
        return value, process.returncode, birth
    except BaseException:
        try:
            if process.poll() is None:
                process.kill()  # Only this import-only probe, never source graceful exit.
                process.communicate(timeout=max(0, deadline - time.monotonic()))
        except BaseException:
            raise AssertionError("IMPORT_ONLY_CLEANUP_UNCONFIRMED") from None
        raise AssertionError("IMPORT_ONLY_PROBE_FAILED") from None
    finally:
        if process.poll() is not None:
            process.stdout.close()
            process.stderr.close()
            process._handle.Close()


def test_import_only_timeout_has_no_unbounded_popen_context_exit(monkeypatch):
    calls = []
    state = {"returncode": None}

    def communicate(timeout):
        calls.append(("communicate", timeout))
        if state["returncode"] is None:
            raise subprocess.TimeoutExpired("IMPORT_ONLY", timeout)
        return b"", b""

    process = SimpleNamespace(
        pid=1234,
        communicate=communicate,
        poll=lambda: state["returncode"],
        kill=lambda: state.update(returncode=1),
        stdout=SimpleNamespace(close=lambda: calls.append("stdout_closed")),
        stderr=SimpleNamespace(close=lambda: calls.append("stderr_closed")),
        _handle=SimpleNamespace(Close=lambda: calls.append("handle_closed")),
    )
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: process)
    monkeypatch.setattr(support.native, "_birth", lambda child: {"pid": child.pid})
    clocks = iter((100, 100, 108))
    monkeypatch.setattr(time, "monotonic", lambda: next(clocks))
    with pytest.raises(AssertionError, match="IMPORT_ONLY_PROBE_FAILED"):
        _import_only(["not-executed"], {}, direct=True)
    assert calls[:2] == [("communicate", 8), ("communicate", 2)]
    assert calls[-3:] == ["stdout_closed", "stderr_closed", "handle_closed"]


@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows venv startup probe")
def test_real_cli_bootstrap_matches_normal_venv_and_descendant_imports_without_source_io(
    record_property,
):
    # The real native process runs only imports: normal CLI/source entry functions
    # are never invoked, and no database URL or source permission is passed.
    command = support.cli_command()
    command[6] = IMPORT_PROBE + command[6]
    environment = support.RedactedEnvironment(
        {
            key: value
            for key, value in support.os.environ.items()
            if key.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP"}
        }
    )
    actual, code, birth = _import_only(command, environment, direct=True)
    assert code == 0
    normal, normal_code, _ = _import_only(
        [
            str(support.ROOT / "backend/.venv/Scripts/python.exe"),
            "-I",
            "-X",
            "utf8",
            "-c",
            IMPORT_PROBE + "\nprobe()\n",
        ],
        environment,
        direct=False,
    )
    assert normal_code == 0
    expected_prefix = support.ROOT / "backend/.venv"
    expected_packages = expected_prefix / "Lib/site-packages"
    assert support.Path(actual["prefix"]).resolve() == expected_prefix.resolve()
    assert support.Path(actual["purelib"]).resolve() == expected_packages.resolve()
    assert support.Path(actual["pydantic_file"]).is_relative_to(expected_packages)
    assert support.Path(actual["pypdf_file"]).is_relative_to(expected_packages)
    for key in (
        "executable",
        "prefix",
        "purelib",
        "pydantic_file",
        "pypdf_file",
        "bootstrap_file",
        "source_child_file",
    ):
        assert support.Path(actual[key]).resolve() == support.Path(normal[key]).resolve()
    assert actual["source_command"][:7] == normal["source_command"][:7]
    descendant_command = [
        actual["source_command"][0],
        "-I",
        "-S",
        "-X",
        "utf8",
        "-c",
        DESCENDANT_IMPORT_PROBE,
        actual["source_command"][6],
        str(support.ROOT / "backend/src"),
    ]
    child, child_code, child_birth = _import_only(descendant_command, environment, direct=True)
    assert child_code == 0 and child["status"] == "imports_ready"
    assert support.Path(child["pydantic_file"]).is_relative_to(expected_packages)
    assert support.Path(child["pypdf_file"]).is_relative_to(expected_packages)
    assert (
        support.Path(child["bootstrap_file"]).resolve()
        == support.Path(actual["source_command"][5]).resolve()
    )
    old_bootstrap = "sys.path[:0]=[sys.argv[1],sys.argv[2]]\nprobe()\n"
    old, old_code, _ = _import_only(
        [
            command[0],
            "-I",
            "-S",
            "-X",
            "utf8",
            "-c",
            IMPORT_PROBE + old_bootstrap,
            str(expected_packages),
            str(support.ROOT / "backend/src"),
        ],
        environment,
        direct=True,
    )
    assert (
        old_code == 0
        and support.Path(old["source_command"][6]).resolve() != expected_packages.resolve()
    )
    descendant_command[7] = old["source_command"][6]
    missing, missing_code, _ = _import_only(descendant_command, environment, direct=True)
    assert missing_code == 3 and missing["status"] == "dependency_unavailable"
    assert missing["failure_type"] in {"ImportError", "ModuleNotFoundError"}
    record_property(
        "import_only_probe",
        json.dumps(
            {
                "normal_prefix": normal["prefix"],
                "normal_purelib": normal["purelib"],
                "native_runtime": birth,
                "descendant_runtime": child_birth,
                "native_pid_matches_self": True,
                "source_packages": actual["source_command"][6],
                "old_source_packages": old["source_command"][6],
                "old_descendant_exit_code": missing_code,
                "old_descendant_failure_type": missing["failure_type"],
                "scope": "imports_only_no_network_database_or_collect",
            },
            sort_keys=True,
        ),
    )
