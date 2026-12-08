from pathlib import Path

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LAICAI_", extra="ignore", hide_input_in_errors=True
    )

    database_url: SecretStr | None = None
    static_dir: Path | None = None
    opportunities_root: Path | None = Field(default=None, repr=False)
    opportunities_charts_public: bool = False
    opportunities_runtime_sha256: str | None = Field(
        default=None, repr=False, pattern=r"^[0-9a-f]{64}$"
    )
    backup_schedule_root: Path | None = None
    host_journal_root: Path | None = Field(default=None, repr=False)
    db_connect_timeout: int = 3
    market_collection_enabled: bool = False
    fund_distributions_enabled: bool = False
    fund_profiles_enabled: bool = False
    fund_cash_sources_enabled: bool = False
    stock_profiles_enabled: bool = False
    stock_daily_display_enabled: bool = False
    stock_cash_evidence_enabled: bool = False
    stock_share_evidence_enabled: bool = False
    incident_monitor_enabled: bool = False
    intraday_monitor_enabled: bool = False
    intraday_source_url: SecretStr | None = Field(default=None, repr=False)
    auth_enabled: bool = False
    auth_origin: str | None = None
    auth_password_hash: SecretStr | None = None
    restore_preview_descriptor: Path | None = None

    @model_validator(mode="after")
    def validate_access_configuration(self):
        from laicai.platform.access_control import validate_configuration

        validate_configuration(self)
        if self.opportunities_runtime_sha256 is not None and self.opportunities_root is None:
            raise ValueError("Opportunity runtime requires an explicit store")
        if self.opportunities_charts_public and self.opportunities_root is None:
            raise ValueError("Public opportunity charts require an explicit store")
        if self.restore_preview_descriptor is not None:
            from laicai.platform.restore_preview_contract import load_descriptor

            descriptor = load_descriptor(self.restore_preview_descriptor)
            url = make_url(self.require_database_url())
            if (
                any(
                    getattr(self, key)
                    for key in (
                        "market_collection_enabled",
                        "fund_distributions_enabled",
                        "fund_profiles_enabled",
                        "fund_cash_sources_enabled",
                        "stock_profiles_enabled",
                        "stock_daily_display_enabled",
                        "stock_cash_evidence_enabled",
                        "stock_share_evidence_enabled",
                        "incident_monitor_enabled",
                        "intraday_monitor_enabled",
                    )
                )
                or url.host != "127.0.0.1"
                or self.opportunities_root is not None
                or type(url.port) is not int
                or url.username != descriptor.identity.owner
                or url.database != descriptor.identity.database
                or url.query
                or self.auth_enabled
                and self.auth_origin != descriptor.origin
            ):
                raise ValueError("RESTORE_PREVIEW_CONFIGURATION_INVALID")
        return self

    @field_validator("database_url")
    @classmethod
    def validate_postgres(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            try:
                url = make_url(value.get_secret_value())
            except Exception:
                raise ValueError("A PostgreSQL psycopg connection URL is required") from None
            if url.drivername != "postgresql+psycopg":
                raise ValueError("Only postgresql+psycopg is supported; SQLite is not a substitute")
        return value

    @field_validator("db_connect_timeout")
    @classmethod
    def validate_timeout(cls, value: int) -> int:
        if not 1 <= value <= 10:
            raise ValueError("Connection timeout must be between 1 and 10 seconds")
        return value

    @field_validator("intraday_source_url")
    @classmethod
    def validate_intraday_source(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        from urllib.parse import urlsplit

        try:
            raw = value.get_secret_value()
            parsed = urlsplit(raw)
            if (
                not 1 <= len(raw) <= 2048
                or not raw.isascii()
                or any(ord(character) <= 32 or ord(character) == 127 for character in raw)
                or parsed.scheme != "http"
                or parsed.hostname != "127.0.0.1"
                or parsed.username is not None
                or parsed.password is not None
                or parsed.port is None
                or not 1 <= parsed.port <= 65535
                or parsed.netloc != f"127.0.0.1:{parsed.port}"
                or not parsed.path.startswith("/")
                or parsed.path.startswith("//")
                or "\\" in raw
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError()
        except Exception:
            raise ValueError("Intraday source must be an explicit local HTTP relay URL") from None
        return value

    def require_database_url(self) -> str:
        if self.database_url is None:
            raise RuntimeError("LAICAI_DATABASE_URL is required for database and worker commands")
        return self.database_url.get_secret_value()

    def psycopg_conninfo(self) -> str:
        return (
            make_url(self.require_database_url())
            .set(drivername="postgresql")
            .render_as_string(hide_password=False)
        )
