"""Closed child admission checks with injected doubles; never starts a server."""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import normal_creation_browser_child as child
import normal_creation_browser_fixture as fixture
import pytest
from pydantic import SecretStr
from test_normal_creation_browser_fixture import (
    TOKEN,
    Engine,
    flags,
    identity_payload,
    make_prepared,
    test_url,
)

from laicai.execution import (
    benchmark_sources,
    corporate_sources,
    readiness,
    readiness_service,
    resume_gate,
)
from laicai.platform import config, database, local_control, runtime_identity


def test_document_rejects_duplicate_keys_nonfinite_json_and_linked_files(tmp_path):
    path = tmp_path / "document.json"
    for body in (b'{"a":1,"a":2}', b'{"a":NaN}'):
        path.write_bytes(body)
        with pytest.raises(ValueError):
            child.document(path)
    path.write_text('{"ok":true}')
    assert child.document(path) == {"ok": True}


def setup_child(monkeypatch, tmp_path):
    flags(monkeypatch)
    prepared = make_prepared()
    root = tmp_path / "workspace"
    directory = root / ".local" / ("test-normal-creation-browser-" + TOKEN)
    directory.mkdir(parents=True)
    monkeypatch.setattr(child, "ROOT", root)
    monkeypatch.setattr(child, "helper_fingerprints", lambda: {"fixed-helper": "a" * 64})
    settings = config.Settings(
        database_url=SecretStr(test_url().render_as_string(hide_password=False)), static_dir=None
    )
    monkeypatch.setattr(config, "Settings", lambda: settings)
    monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda: "b" * 64)
    monkeypatch.setattr(runtime_identity, "database_target_fingerprint", lambda _: "c" * 64)
    control_directory = tmp_path / "LocalAppData" / "LaicaiApiControl" / ("d" * 32)
    launch = {
        "launch_id": "d" * 32,
        "host": "127.0.0.1",
        "port": 28061,
        "expected": {
            "schema_revision": fixture.HEAD,
            "source_fingerprint": "b" * 64,
            "database_target_fingerprint": "c" * 64,
        },
    }
    control_prepared = {
        "contract": local_control.PREPARED,
        "control_directory": str(control_directory),
        "launch_id": "d" * 32,
        "launch_sha256": "e" * 64,
    }
    monkeypatch.setattr(
        local_control, "_launch", lambda path: (control_directory, deepcopy(launch), "e" * 64)
    )
    descriptor = child.descriptor(
        prepared,
        directory=directory,
        source_fingerprint="b" * 64,
        database_target_fingerprint="c" * 64,
        control_prepared=control_prepared,
    )
    path = directory / "child-input.json"
    path.write_bytes(fixture.canonical(descriptor))
    engine = Engine()
    engine.pool = SimpleNamespace(checkedout=lambda: 0)
    used, disposed = [], []
    monkeypatch.setattr(database, "create_database_engine", lambda _: used.append(True) or engine)
    monkeypatch.setattr(local_control, "dispose_checked", lambda _: disposed.append(True) or True)
    monkeypatch.setattr(fixture, "_catalog", lambda _: prepared.baseline())
    for module, providers in (
        (readiness_service, "READINESS_PROVIDERS"),
        (resume_gate, "PROVIDERS"),
        (benchmark_sources, "PROVIDERS"),
    ):
        monkeypatch.setattr(module, providers, {})
        monkeypatch.setattr(module, "TRUSTED_REGISTRY", readiness.TrustedRegistry())
    return SimpleNamespace(
        path=path,
        descriptor=descriptor,
        prepared=prepared,
        engine=engine,
        used=used,
        disposed=disposed,
        settings=settings,
        control_directory=control_directory,
    )


def test_normal_child_installs_only_four_test_readiness_resume_benchmark_bindings(
    monkeypatch, tmp_path
):
    setup = setup_child(monkeypatch, tmp_path)
    corporate_before = (
        corporate_sources.PROVIDERS,
        corporate_sources.TRUSTED_REGISTRY,
        corporate_sources.FINALIZATION_APPROVALS,
    )
    selected = child.install(
        setup.path, control_directory=setup.control_directory, host="127.0.0.1", port=28061
    )
    assert len(selected) == 4 and setup.used == setup.disposed == [True]
    assert (
        len(readiness_service.READINESS_PROVIDERS)
        == len(resume_gate.PROVIDERS)
        == len(benchmark_sources.PROVIDERS)
        == 4
    )
    assert all(
        identifier.startswith("TEST:") for identifier in readiness_service.READINESS_PROVIDERS
    )
    assert corporate_before == (
        corporate_sources.PROVIDERS,
        corporate_sources.TRUSTED_REGISTRY,
        corporate_sources.FINALIZATION_APPROVALS,
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("source_fingerprint", "d" * 64),
        ("database_target_fingerprint", "d" * 64),
        ("helpers", {"fixed-helper": "d" * 64}),
        ("contract", "forward-v8-natural-child-input/v1"),
    ],
)
def test_mismatched_source_target_helpers_or_old_descriptor_refuse_before_engine(
    monkeypatch, tmp_path, field, value
):
    setup = setup_child(monkeypatch, tmp_path)
    setup.descriptor[field] = value
    setup.path.write_bytes(fixture.canonical(setup.descriptor))
    with pytest.raises(ValueError):
        child.install(
            setup.path, control_directory=setup.control_directory, host="127.0.0.1", port=28061
        )
    assert setup.used == setup.disposed == []
    assert not readiness_service.READINESS_PROVIDERS


def test_actual_target_identity_mismatch_disposes_probe_and_installs_nothing(monkeypatch, tmp_path):
    setup = setup_child(monkeypatch, tmp_path)
    original_execute = setup.engine.connection.execute

    def execute(statement):
        if str(statement) == fixture.IDENTITY_SQL:
            return SimpleNamespace(one=lambda: tuple((identity_payload() | {"oid": 999}).values()))
        return original_execute(statement)

    monkeypatch.setattr(setup.engine.connection, "execute", execute)
    with pytest.raises(ValueError, match="DATABASE_IDENTITY_MISMATCH"):
        child.install(
            setup.path, control_directory=setup.control_directory, host="127.0.0.1", port=28061
        )
    assert setup.used == setup.disposed == [True]
    assert not readiness_service.READINESS_PROVIDERS


def test_changed_baseline_and_unconfirmed_probe_pool_cannot_start(monkeypatch, tmp_path):
    setup = setup_child(monkeypatch, tmp_path)
    changed = deepcopy(setup.prepared.baseline())
    changed["unexpected"] = True
    monkeypatch.setattr(fixture, "_catalog", lambda _: changed)
    with pytest.raises(ValueError):
        child.install(
            setup.path, control_directory=setup.control_directory, host="127.0.0.1", port=28061
        )
    assert setup.disposed == [True] and not readiness_service.READINESS_PROVIDERS
    monkeypatch.setattr(fixture, "_catalog", lambda _: setup.prepared.baseline())
    monkeypatch.setattr(setup.engine.pool, "checkedout", lambda: 1)
    with pytest.raises(ValueError, match="POOL_UNCONFIRMED"):
        child.install(
            setup.path, control_directory=setup.control_directory, host="127.0.0.1", port=28061
        )
    assert setup.disposed == [True, True] and not readiness_service.READINESS_PROVIDERS


def test_disabled_source_and_monitor_gates_are_mandatory_before_probe(monkeypatch, tmp_path):
    setup = setup_child(monkeypatch, tmp_path)
    monkeypatch.setenv("LAICAI_INCIDENT_MONITOR_ENABLED", "1")
    with pytest.raises(ValueError, match="SOURCE_GATE_ENABLED"):
        child.install(
            setup.path, control_directory=setup.control_directory, host="127.0.0.1", port=28061
        )
    assert setup.used == []


def test_argument_errors_do_not_echo_the_supplied_secret(capsys):
    parser = child._Parser(allow_abbrev=False)
    with pytest.raises(SystemExit) as rejected:
        parser.parse_args(["--unexpected=private-value"])
    assert str(rejected.value) == "NORMAL_CREATION_BROWSER_CHILD_ARGUMENTS_INVALID"
    assert "private-value" not in capsys.readouterr().err


@pytest.mark.parametrize(
    "changes",
    [
        {"control_directory": Path("C:/invented/api-control")},
        {"host": "0.0.0.0"},
        {"port": 28060},
    ],
)
def test_child_refuses_a_different_control_or_listener_before_engine(
    monkeypatch, tmp_path, changes
):
    setup = setup_child(monkeypatch, tmp_path)
    values = {
        "control_directory": setup.control_directory,
        "host": "127.0.0.1",
        "port": 28061,
    } | changes
    with pytest.raises(ValueError):
        child.install(setup.path, **values)
    assert setup.used == []


def test_control_launch_substitution_cannot_reuse_an_original_prepare_ticket(monkeypatch, tmp_path):
    setup = setup_child(monkeypatch, tmp_path)
    setup.descriptor["control"]["launch"]["port"] = 28060
    setup.path.write_bytes(fixture.canonical(setup.descriptor))
    with pytest.raises(ValueError):
        child.install(
            setup.path, control_directory=setup.control_directory, host="127.0.0.1", port=28061
        )
    assert setup.used == []
