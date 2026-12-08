"""Test-only acceptance harness must remain incapable of using personal databases."""

from unittest.mock import MagicMock

import catalog_browser_fixture as fixture
import pytest

from laicai.platform.health import DependencyHealth


@pytest.mark.parametrize(
    "first,second", [(None, None), ("1", None), (None, "1"), ("true", "1"), ("1", "true")]
)
def test_acceptance_requires_both_explicit_flags(monkeypatch, first, second):
    for name, value in zip(
        ("LAICAI_CATEGORY_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED"),
        (first, second),
        strict=True,
    ):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    create = MagicMock()
    monkeypatch.setattr(fixture, "create_database_engine", create)
    with pytest.raises(RuntimeError, match="both explicit"):
        fixture.isolated_engine(object())
    create.assert_not_called()


@pytest.mark.parametrize(
    "database", [None, "laicai_preview", "laicai_test_categories20261011", "laicai_personal"]
)
def test_acceptance_refuses_other_databases_before_connection(monkeypatch, database):
    monkeypatch.setenv("LAICAI_CATEGORY_LIVE_E2E", "1")
    monkeypatch.setenv("LAICAI_E2E_DATABASE_ISOLATED", "1")
    engine = MagicMock()
    engine.url.database = database
    monkeypatch.setattr(fixture, "create_database_engine", lambda _: engine)
    with pytest.raises(RuntimeError, match="dedicated category browser"):
        fixture.isolated_engine(object())
    engine.connect.assert_not_called()
    engine.dispose.assert_called_once()


def test_acceptance_verifies_actual_database_and_health(monkeypatch):
    monkeypatch.setenv("LAICAI_CATEGORY_LIVE_E2E", "1")
    monkeypatch.setenv("LAICAI_E2E_DATABASE_ISOLATED", "1")
    engine = MagicMock()
    engine.url.database = "laicai_test_categories_browser_guard"
    connection = engine.connect.return_value.__enter__.return_value
    connection.scalar.return_value = "laicai_preview"
    monkeypatch.setattr(fixture, "create_database_engine", lambda _: engine)
    health = MagicMock(return_value=DependencyHealth(status="schema_pending"))
    monkeypatch.setattr(fixture, "database_health", health)
    with pytest.raises(RuntimeError, match="differs"):
        fixture.isolated_engine(object())
    health.assert_not_called()
    engine.dispose.assert_called_once()
    engine.reset_mock()
    connection.scalar.return_value = engine.url.database
    with pytest.raises(RuntimeError, match="migrate"):
        fixture.isolated_engine(object())
    engine.dispose.assert_called_once()


def test_synthetic_identities_are_stable_unique_and_permissions_independent():
    first = fixture.identities("laicai_test_categories_browser_guard")
    second = fixture.identities("laicai_test_categories_browser_guard")
    gold, normal, peers = first
    assert first == second
    assert gold.id.startswith("TEST:") and normal.id.startswith("TEST:")
    assert gold.id != normal.id
    assert gold.capabilities["daily_bars"].status == "available"
    assert gold.capabilities["research"].status == "disabled"
    assert gold.capabilities["simulation"].status == "disabled"
    assert peers[0].symbol == peers[1].symbol
    assert peers[0].id != peers[1].id
    assert peers[0].currency != peers[1].currency
    assert fixture.identities("laicai_test_categories_browser_other")[0].id != gold.id
