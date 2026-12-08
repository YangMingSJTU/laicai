"""Guard handoff admission and same-handle cleanup; no OS resources or source IO."""

import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_sse_fund_cash_collection import NOW
from test_sse_fund_cash_collection import (
    isolated_parent_quarantine as isolated_parent_quarantine,
)
from test_sse_fund_cash_collection import parent_process as parent_process

from laicai.market.providers import _sse_fund_cash_bootstrap as bootstrap
from laicai.market.providers import sse_fund_cash_collection as source


def guard(*, secondary=None, close_fds=True):
    @contextmanager
    def inheritance():
        try:
            yield {
                "popen_options": {"pass_fds": (123,), "close_fds": close_fds},
                "arguments": ["123", "ANCHOR"],
            }
        finally:
            if secondary is not None:
                raise secondary

    return SimpleNamespace(inheritance=inheritance)


def test_guard_passes_only_explicit_inherited_resources_to_original_child(parent_process):
    assert source._run_child(deadline=55, started_at=NOW.isoformat(), guard=guard()) == (b"{}", 0)
    assert parent_process.captured["command"][-2:] == ["123", "ANCHOR"]
    assert parent_process.captured["pass_fds"] == (123,)
    assert parent_process.captured["close_fds"] is True
    assert parent_process.events == [("wait", 50)]


def test_guard_cannot_disable_the_closed_handle_inheritance_policy(parent_process):
    with pytest.raises(source.CollectionRejected):
        source._run_child(deadline=55, started_at=NOW.isoformat(), guard=guard(close_fds=False))
    parent_process.spawn.assert_not_called()


@pytest.mark.parametrize("elapsed", [50, 55])
def test_expired_guard_handoff_does_not_launch_a_new_source(parent_process, elapsed):
    @contextmanager
    def slow_handoff():
        parent_process.clock.now = elapsed
        yield {"popen_options": {}, "arguments": ["123", "ANCHOR"]}

    with pytest.raises(source.CollectionRejected, match="^FUND_CASH_COLLECTION_TIMEOUT$"):
        source._run_child(
            deadline=55,
            started_at=NOW.isoformat(),
            guard=SimpleNamespace(inheritance=slow_handoff),
        )
    parent_process.spawn.assert_not_called()


@pytest.mark.parametrize("secondary", [OSError("private"), KeyboardInterrupt(), SystemExit(2)])
def test_handoff_exit_failure_always_reaps_the_already_created_child(parent_process, secondary):
    with pytest.raises((source.CollectionRejected, type(secondary))):
        source._run_child(deadline=55, started_at=NOW.isoformat(), guard=guard(secondary=secondary))
    assert parent_process.events == ["kill", ("wait", 5)]
    assert source._QUARANTINE is None


def test_handoff_failure_cannot_downgrade_original_unknown_child(parent_process):
    parent_process.cls.kill_error = parent_process.cls.cleanup_error = True
    with pytest.raises(source.CollectionCleanupUnconfirmed) as caught:
        source._run_child(
            deadline=55, started_at=NOW.isoformat(), guard=guard(secondary=OSError("private"))
        )
    assert source._QUARANTINE[2] is caught.value
    assert parent_process.spawn.call_count == 1


def test_bootstrap_rejects_bad_guard_before_runtime_import(monkeypatch, capsys):
    admitted = Mock(side_effect=ValueError("private guard"))
    load = Mock(side_effect=AssertionError("Runtime import must not occur"))
    monkeypatch.setattr(bootstrap, "_admit_guard", admitted)
    monkeypatch.setattr(bootstrap, "_load_main", load)
    monkeypatch.setattr(bootstrap.sys, "argv", ["bootstrap", "packages", "123", "ANCHOR"])
    assert bootstrap.main() == 1
    load.assert_not_called()
    assert json.loads(capsys.readouterr().out) == {"error": "FUND_CASH_COLLECTION_FAILED"}


def test_guard_admission_precedes_all_runtime_imports(monkeypatch):
    events = []

    def admit(raw_handle, anchor):
        events.append(("admit", raw_handle, anchor))

    def load(packages):
        events.append(("import", packages))
        return lambda: events.append("execute") or 0

    monkeypatch.setattr(bootstrap, "_admit_guard", admit)
    monkeypatch.setattr(bootstrap, "_load_main", load)
    monkeypatch.setattr(bootstrap.sys, "argv", ["bootstrap", "packages", "123", "ANCHOR"])
    assert bootstrap.main() == 0
    assert events == [("admit", "123", "ANCHOR"), ("import", "packages"), "execute"]
