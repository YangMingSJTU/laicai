import pytest
from pydantic import SecretStr, ValidationError

from laicai.platform.config import Settings


@pytest.mark.parametrize("url", ["sqlite:///local.db", "postgresql://u:p@localhost/d", "not a url"])
def test_rejects_unsupported_database_without_fallback(url):
    with pytest.raises(ValidationError):
        Settings(database_url=SecretStr(url))


def test_configuration_does_not_repr_credentials():
    settings = Settings(database_url=SecretStr("postgresql+psycopg://u:TOP_SECRET@localhost/db"))
    assert "TOP_SECRET" not in repr(settings)
    assert settings.psycopg_conninfo() == "postgresql://u:TOP_SECRET@localhost/db"


def test_timeout_is_bounded():
    with pytest.raises(ValidationError):
        Settings(db_connect_timeout=99)


def test_invalid_environment_url_is_not_disclosed_by_validation_error(monkeypatch):
    monkeypatch.setenv("LAICAI_DATABASE_URL", "postgresql://u:TOP_SECRET@localhost/db")
    with pytest.raises(ValidationError) as error:
        Settings()
    assert "TOP_SECRET" not in str(error.value)


def test_cash_sources_default_off_and_do_not_inherit_other_source_gates(monkeypatch):
    monkeypatch.delenv("LAICAI_FUND_CASH_SOURCES_ENABLED", raising=False)
    monkeypatch.setenv("LAICAI_FUND_PROFILES_ENABLED", "1")
    monkeypatch.setenv("LAICAI_FUND_DISTRIBUTIONS_ENABLED", "1")
    assert Settings().fund_cash_sources_enabled is False
    monkeypatch.setenv("LAICAI_FUND_CASH_SOURCES_ENABLED", "1")
    assert Settings().fund_cash_sources_enabled is True


def test_share_evidence_defaults_off_independently_of_other_stock_gates(monkeypatch):
    monkeypatch.delenv("LAICAI_STOCK_SHARE_EVIDENCE_ENABLED", raising=False)
    monkeypatch.setenv("LAICAI_STOCK_PROFILES_ENABLED", "1")
    monkeypatch.setenv("LAICAI_STOCK_CASH_EVIDENCE_ENABLED", "1")
    assert Settings().stock_share_evidence_enabled is False
    monkeypatch.setenv("LAICAI_STOCK_SHARE_EVIDENCE_ENABLED", "1")
    assert Settings().stock_share_evidence_enabled is True
