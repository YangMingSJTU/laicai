"""No-IO preflight boundaries; these tests never create an API/PG resource."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import release_results_live_api as api


@pytest.fixture
def pure(monkeypatch):
    leaf = SimpleNamespace(exists=Mock(return_value=False))

    class Directory:
        def __truediv__(self, _name):
            return leaf

        def is_dir(self):
            return True

    directory = Directory()
    monkeypatch.setattr(api, "Path", Mock(return_value=directory))
    monkeypatch.setattr(api.files, "local_path", Mock(side_effect=lambda path: path))
    write = Mock(side_effect=AssertionError("No evidence writes before preflight admission"))
    monkeypatch.setattr(api.files, "write_new", write)
    monkeypatch.setattr(api.time, "monotonic", lambda: 100.0)
    port = Mock()
    monkeypatch.setattr(api, "empty_port", port)
    monkeypatch.setattr(api.socket, "SO_EXCLUSIVEADDRUSE", -5, raising=False)
    resources = [
        Mock(side_effect=AssertionError("No resources in a preflight test")) for _ in range(5)
    ]
    monkeypatch.setattr(api.socket, "socket", resources[0])
    monkeypatch.setattr(api.threading, "Thread", resources[1])
    monkeypatch.setitem(
        sys.modules, "uvicorn", SimpleNamespace(Server=resources[2], Config=resources[3])
    )
    monkeypatch.setitem(sys.modules, "laicai.main", SimpleNamespace(create_app=resources[4]))
    listen = Mock(side_effect=AssertionError("No engine listeners before admission"))
    monkeypatch.setattr(api.event, "listen", listen)
    configuration = SimpleNamespace(
        **dict.fromkeys(api.GATES, False),
        database_url=object(),
        require_database_url=lambda: (
            "postgresql+psycopg://laicai:synthetic-secret@127.0.0.1:15432/"
            "laicai_test_process_00000000000000000000000000000001"
        ),
    )
    return SimpleNamespace(
        leaf=leaf,
        directory=directory,
        configuration=configuration,
        write=write,
        port=port,
        resources=[*resources, listen],
    )


def untouched(pure):
    pure.write.assert_not_called()
    for resource in pure.resources:
        resource.assert_not_called()


@pytest.mark.parametrize("stage", tuple(api.PREFLIGHT_CODES))
def test_closed_preflight_stage_before_every_resource(stage, pure, monkeypatch):
    receipt, deadline = {}, 200.0
    if stage == "receipt":
        receipt = {"api": {"existing": True}}
    elif stage == "deadline":
        deadline = 115.0
    elif stage == "config":
        pure.configuration.auth_enabled = True
    elif stage == "path":
        pure.leaf.exists.return_value = True
    elif stage == "port":
        pure.port.side_effect = api.Rejected()
    else:
        monkeypatch.delattr(api.socket, "SO_EXCLUSIVEADDRUSE")
    original = dict(receipt)
    with pytest.raises(api.Rejected) as caught:
        with api.owned_api(pure.configuration, "unused", deadline, receipt):
            pytest.fail("Preflight must reject before yielding")
    assert caught.value.code == api.PREFLIGHT_CODES[stage]
    assert str(caught.value) == api.PREFLIGHT_CODES[stage]
    assert receipt == original
    untouched(pure)


def test_admitted_preflight_returns_new_leaf_without_allocating_a_resource(pure):
    receipt = {}
    assert api.preflight(pure.configuration, "unused", 200.0, receipt) is pure.leaf
    assert receipt == {}
    pure.port.assert_called_once_with()
    untouched(pure)


@pytest.mark.parametrize("deadline", [None, "200", True, float("nan"), float("inf"), 114.0])
def test_deadline_shape_never_reaches_port_or_resource(deadline, pure):
    with pytest.raises(api.Rejected) as caught:
        api.preflight(pure.configuration, "unused", deadline, {})
    assert caught.value.code == api.PREFLIGHT_CODES["deadline"]
    pure.port.assert_not_called()
    untouched(pure)


@pytest.mark.parametrize("gate", api.GATES)
def test_each_current_gate_must_be_explicitly_false(gate, pure):
    setattr(pure.configuration, gate, True)
    with pytest.raises(api.Rejected) as caught:
        api.preflight(pure.configuration, "unused", 200.0, {})
    assert caught.value.code == api.PREFLIGHT_CODES["config"]
    pure.port.assert_not_called()
    untouched(pure)


@pytest.mark.parametrize("stage", ["config", "path", "port"])
def test_ordinary_preflight_error_text_is_not_exposed(stage, pure, monkeypatch):
    secret = "synthetic-private-url-or-text-must-not-render"
    failure = Mock(side_effect=ValueError(secret))
    if stage == "config":
        pure.configuration.require_database_url = failure
    elif stage == "path":
        monkeypatch.setattr(api.files, "local_path", failure)
    else:
        pure.port.side_effect = ValueError(secret)
    with pytest.raises(api.Rejected) as caught:
        api.preflight(pure.configuration, "unused", 200.0, {})
    assert caught.value.code == api.PREFLIGHT_CODES[stage]
    assert secret not in str(caught.value)
    assert secret not in repr(caught.value)
    assert caught.value.__suppress_context__ is True
    untouched(pure)


@pytest.mark.parametrize("error", [KeyboardInterrupt(), SystemExit(19)])
def test_preflight_interrupt_keeps_the_original_object(error, pure):
    pure.port.side_effect = error
    with pytest.raises(type(error)) as caught:
        api.preflight(pure.configuration, "unused", 200.0, {})
    assert caught.value is error
    untouched(pure)


@pytest.mark.parametrize("code", [None, {}, "private-dynamic-code"])
def test_rejected_code_is_a_closed_enum(code):
    error = api.Rejected(code)
    assert error.code == "RELEASE_RESULTS_API_INVALID"
    assert str(error) == error.code


def test_unconfirmed_retains_its_instance_retention_code():
    error = api.Unconfirmed()
    assert error.code == api.UNKNOWN
    assert str(error) == api.UNKNOWN
