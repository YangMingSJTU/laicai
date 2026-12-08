"""Bootstrap rejection order with unit-only documents and an in-memory DB seam."""

import builtins
from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import forward_v8_natural_child as child
import forward_v8_natural_fixture as fixture
import pytest

from laicai.execution import benchmark_sources, corporate_sources, readiness_service, resume_gate
from laicai.platform import config, database, health, local_control, runtime_identity

TOKEN = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def boundary(monkeypatch):
    # This unit fixture exercises the sealed0046 child, not a current0047 launch.
    # Supply its historical import only to this function's own import statement;
    # the normal health module and every production caller keep their0047 guard.
    original_import = builtins.__import__

    def historical_import(name, globals=None, locals=None, fromlist=(), level=0):
        if (
            name == "laicai.platform.health"
            and globals is child.install.__globals__
            and fromlist == ("SCHEMA_REVISION",)
        ):
            return SimpleNamespace(SCHEMA_REVISION="0046_forward_simulation")
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", historical_import)
    directory = child.ROOT / ".local" / ("test-forward-v8-natural-" + TOKEN)
    path = directory / "input.json"
    identity = {
        "database": "laicai_test_forward_v8_natural_" + TOKEN,
        "oid": 12345,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-forward-v8-natural-owner:" + TOKEN,
        "system_identifier": "7700000000000000001",
    }
    descriptor = {
        "contract": "forward-v8-natural-child-input/v1",
        "directory": str(directory),
        "identity": identity,
        "instrument_id": "TEST:NATURAL" + TOKEN.upper(),
        "source_fingerprint": "c" * 64,
        "packet": "phase1-source.json",
        "packet_sha256": "a" * 64,
        "empty_actions": "phase1-empty-actions.json",
        "empty_actions_sha256": "b" * 64,
    }
    plan = fixture.scenario(datetime(2026, 10, 25, 6, 20, tzinfo=UTC), TOKEN)
    batch = fixture.initial_batch(plan)
    packet = fixture.approve_inputs(fixture.source_inputs(plan, batch, "d" * 64, plan.anchor))
    empty = fixture.approve_empty_actions(packet, plan.anchor)
    documents = {
        path: (descriptor, "e" * 64),
        directory / descriptor["packet"]: (fixture.packet_payload(packet), "a" * 64),
        directory / descriptor["empty_actions"]: (fixture.empty_actions_payload(empty), "b" * 64),
    }
    read = Mock(side_effect=lambda selected: deepcopy(documents[selected]))
    monkeypatch.setattr(child, "document", read)
    monkeypatch.setenv("LAICAI_FORWARD_V8_NATURAL_TEST", "1")
    monkeypatch.setenv("LAICAI_E2E_DATABASE_ISOLATED", "1")
    monkeypatch.setattr(config, "Settings", Mock(return_value=object()))
    monkeypatch.setattr(runtime_identity, "source_fingerprint", Mock(return_value="c" * 64))

    connection = Mock()
    connection.__enter__ = Mock(return_value=connection)
    connection.__exit__ = Mock(return_value=False)
    connection.execute.side_effect = [
        Mock(),
        SimpleNamespace(one=lambda: tuple(identity.values())),
    ]
    connection.scalar.return_value = "0046_forward_simulation"
    engine = SimpleNamespace(
        url=SimpleNamespace(database=identity["database"], host="127.0.0.1", port=15432, query={}),
        connect=Mock(return_value=connection),
    )
    create = Mock(return_value=engine)
    dispose = Mock()
    monkeypatch.setattr(database, "create_database_engine", create)
    monkeypatch.setattr(local_control, "dispose_checked", dispose)
    originals = []
    for module, names in (
        (readiness_service, ("READINESS_PROVIDERS", "TRUSTED_REGISTRY")),
        (resume_gate, ("PROVIDERS", "TRUSTED_REGISTRY")),
        (benchmark_sources, ("PROVIDERS", "TRUSTED_REGISTRY")),
        (corporate_sources, ("PROVIDERS", "TRUSTED_REGISTRY", "FINALIZATION_APPROVALS")),
    ):
        for name in names:
            value = getattr(module, name)
            monkeypatch.setattr(module, name, value)
            originals.append((module, name, value))

    def untouched():
        assert all(getattr(module, name) is value for module, name, value in originals)

    return SimpleNamespace(
        path=path,
        descriptor=descriptor,
        documents=documents,
        identity=identity,
        read=read,
        engine=engine,
        connection=connection,
        create=create,
        dispose=dispose,
        untouched=untouched,
    )


@pytest.mark.parametrize("flag", ["LAICAI_FORWARD_V8_NATURAL_TEST", "LAICAI_E2E_DATABASE_ISOLATED"])
def test_missing_optin_rejects_before_reading_documents_or_creating_engine(
    boundary, monkeypatch, flag
):
    monkeypatch.delenv(flag)
    with pytest.raises(AssertionError):
        child.install(boundary.path)
    boundary.read.assert_not_called()
    boundary.create.assert_not_called()
    boundary.untouched()


def test_outside_owned_local_directory_rejects_before_any_resource(boundary):
    with pytest.raises(AssertionError):
        child.install(child.ROOT / "artifacts" / "input.json")
    boundary.read.assert_not_called()
    boundary.create.assert_not_called()
    boundary.untouched()


@pytest.mark.parametrize("key,value", [("contract", "wrong/v1"), ("instrument_id", "XSHG:510300")])
def test_bad_descriptor_rejects_before_engine_creation(boundary, key, value):
    boundary.descriptor[key] = value
    with pytest.raises(AssertionError):
        child.install(boundary.path)
    boundary.create.assert_not_called()
    boundary.untouched()


def test_changed_current_source_rejects_before_connection(boundary):
    boundary.descriptor["source_fingerprint"] = "f" * 64
    with pytest.raises(AssertionError):
        child.install(boundary.path)
    boundary.create.assert_not_called()
    boundary.untouched()


@pytest.mark.parametrize(
    "field,value", [("port", 15433), ("host", "localhost"), ("database", "laicai")]
)
def test_wrong_configured_target_never_connects_or_installs_provider(boundary, field, value):
    setattr(boundary.engine.url, field, value)
    with pytest.raises(AssertionError):
        child.install(boundary.path)
    boundary.engine.connect.assert_not_called()
    boundary.dispose.assert_called_once_with(boundary.engine)
    boundary.untouched()


@pytest.mark.parametrize("position", range(6))
def test_each_actual_database_identity_field_must_match_before_packet_read(boundary, position):
    row = list(boundary.identity.values())
    row[position] = 123 if type(row[position]) is str else row[position] + 1
    boundary.connection.execute.side_effect = [Mock(), SimpleNamespace(one=lambda: tuple(row))]
    with pytest.raises(AssertionError):
        child.install(boundary.path)
    assert boundary.read.call_count == 1
    boundary.dispose.assert_called_once_with(boundary.engine)
    boundary.untouched()


def test_wrong_current_schema_rejects_with_readonly_connection_closed(boundary):
    boundary.connection.scalar.return_value = "0045_stock_cash_evidence"
    with pytest.raises(AssertionError):
        child.install(boundary.path)
    assert str(boundary.connection.execute.call_args_list[0].args[0]) == "SET TRANSACTION READ ONLY"
    boundary.connection.__exit__.assert_called_once()
    boundary.dispose.assert_called_once_with(boundary.engine)
    boundary.untouched()


@pytest.mark.parametrize("field", ["packet_sha256", "empty_actions_sha256"])
def test_wrong_original_packet_hash_cannot_install_sources(boundary, field):
    boundary.descriptor[field] = "f" * 64
    with pytest.raises(AssertionError):
        child.install(boundary.path)
    boundary.dispose.assert_called_once_with(boundary.engine)
    boundary.untouched()


def test_unknown_cleanup_prevents_installing_approved_sources(boundary):
    original = RuntimeError("unit cleanup failure")
    boundary.dispose.side_effect = original
    with pytest.raises(RuntimeError) as raised:
        child.install(boundary.path)
    assert raised.value is original
    assert boundary.read.call_count == 1
    boundary.untouched()


def test_valid_unit_packet_installs_only_after_actual_guard_and_cleanup(boundary):
    child.install(boundary.path)
    assert boundary.create.call_count == boundary.dispose.call_count == 1
    boundary.connection.__exit__.assert_called_once()
    identifier = boundary.descriptor["instrument_id"]
    assert set(readiness_service.READINESS_PROVIDERS) == {identifier}
    assert set(resume_gate.PROVIDERS) == {identifier}
    assert set(benchmark_sources.PROVIDERS) == {identifier}
    assert set(corporate_sources.PROVIDERS) == {identifier}
    assert len(corporate_sources.FINALIZATION_APPROVALS) == 1
    assert corporate_sources.FINALIZATION_APPROVALS[0].instrument_id == identifier


def test_historical_fixture_does_not_lower_current_product_schema(boundary):
    from laicai.platform.health import SCHEMA_REVISION

    assert health.SCHEMA_REVISION == SCHEMA_REVISION == "0051_intraday_monitor"
    child.install(boundary.path)
    assert health.SCHEMA_REVISION == "0051_intraday_monitor"
