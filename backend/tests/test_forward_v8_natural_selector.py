"""The test bootstrap selects TEST jobs without replacing their writers or budget."""

from datetime import UTC, datetime

import forward_v8_natural_child as child
import pytest

from laicai import worker
from laicai.research.strategies import registered_observation_jobs


def test_fixed_test_selector_keeps_original_task_clock_and_budget(monkeypatch):
    monkeypatch.setenv("LAICAI_FORWARD_V8_NATURAL_TEST", "1")
    monkeypatch.setenv("LAICAI_E2E_DATABASE_ISOLATED", "1")
    monkeypatch.setattr(worker, "scan_registered", None)
    calls = []
    monkeypatch.setattr(
        registered_observation_jobs,
        "scan",
        lambda *args, **kwargs: calls.append((args, kwargs)) or {"queued": 2},
    )
    engine, task, now = object(), object(), datetime(2026, 10, 25, tzinfo=UTC)
    child.install_registered_test_selector()
    assert worker.scan_registered(engine, task, mode="real", now=now, limit=17) == {"queued": 2}
    assert calls == [((engine, task), {"mode": "fixture", "now": now, "limit": 17})]
    with pytest.raises(RuntimeError, match="ORIGINAL_SCAN_MODE_CHANGED"):
        worker.scan_registered(engine, task, mode="fixture", now=now, limit=17)
    assert len(calls) == 1


@pytest.mark.parametrize(
    "missing", ["LAICAI_FORWARD_V8_NATURAL_TEST", "LAICAI_E2E_DATABASE_ISOLATED"]
)
def test_selector_cannot_be_installed_without_both_explicit_test_flags(monkeypatch, missing):
    monkeypatch.setenv("LAICAI_FORWARD_V8_NATURAL_TEST", "1")
    monkeypatch.setenv("LAICAI_E2E_DATABASE_ISOLATED", "1")
    monkeypatch.delenv(missing)
    marker = object()
    monkeypatch.setattr(worker, "scan_registered", marker)
    with pytest.raises(RuntimeError, match="TEST_BOOTSTRAP_FLAGS_REQUIRED"):
        child.install_registered_test_selector()
    assert worker.scan_registered is marker
