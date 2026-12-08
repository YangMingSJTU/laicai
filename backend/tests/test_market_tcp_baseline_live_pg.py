"""Explicit normal CLI -> normal8046 TCP -> built UI; default collection is inert."""

import os
import shutil
from datetime import UTC, datetime
from uuid import uuid4

import market_tcp_baseline_support as support
import pytest
from process_database_support import isolated_process_database

from laicai.platform.database import create_database_engine

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in support.FLAGS),
        reason="Explicit owned market TCP baseline, isolated TEST and real-source flags required",
    ),
]


def _exercise(lease, output, receipt):
    engine = current = before = None
    launched = False
    primary, cleanup = None, []
    environment = support.service.environment(lease)
    try:
        receipt["stage"] = "owned-database-identity"
        support.require(all(environment[key] == "0" for key in support.GATES), "API_ENV_INVALID")
        support.service.require_port_free(environment)
        assets = support.browser.asset_manifest()
        support.require(len(assets) == 25, "ASSETS_INVALID")
        engine = create_database_engine(lease.settings)
        receipt["identity"] = support.resources.identity(engine)
        support.require(receipt["identity"]["database"] == lease.name, "IDENTITY_INVALID")
        # Retain exact private ownership before the source can start or fail.
        support.save(output, "owned-identity.private.json", receipt["identity"])
        receipt["stage"] = "normal-source-cli"
        expected, batch, before = support.prepare_stock(engine, lease, output, receipt)
        support.save(output, "catalog-before-reads.json", before)
        support.service.require_port_free(environment)
        receipt["stage"] = "normal-api-start"
        launched = True
        current, runtime = support.service.start(output, lease, environment, receipt, label="api")
        receipt["stage"] = "timed-http"
        daily = support.measure_http(output, expected, batch, receipt)
        manifest = support.manifest(runtime, assets, daily, batch)
        manifest_path = output / "browser-manifest.json"
        manifest_hash = support.save(output, manifest_path.name, manifest)
        receipt["manifest_sha256"] = manifest_hash
        receipt["stage"] = "forty-browser-documents"
        command = [
            str(support.browser.NODE),
            str(support.browser.CLI),
            "test",
            "--config",
            str(support.ROOT / "frontend/playwright.market-tcp-baseline.config.ts"),
            "--workers=1",
            "--retries=0",
            "--global-timeout=410000",
        ]
        observed = support.run_owned(
            command,
            support.browser_environment(output, manifest_path, manifest_hash),
            output,
            "browser",
            support.BROWSER_SECONDS,
            receipt,
        )
        receipt["browser_verification"] = support.verify_browser(
            output, manifest, manifest_hash, batch, observed
        )
        support.require(
            support.service.get("/api/v1/runtime")[0] == runtime
            and support.service.anchor(environment) == current,
            "RUNTIME_CHANGED",
        )
        support.require(support.browser.asset_manifest() == assets, "ASSETS_CHANGED")
        receipt["stage"] = "verified-before-stop"
    except BaseException as error:
        primary = error
        receipt["stage_reason"] = support.safe_reason(error)
    finally:
        if current is not None:
            try:
                support.service.stop(current, environment)
                current, launched = None, False
                receipt["api"]["stop_confirmed"] = True
                receipt["api_stopped_at"] = support.service.now()
                receipt["api_logs"] = support.service.seal_logs(output, "api-stopped")
            except BaseException:
                cleanup.append(support.OutcomeUnconfirmed())
        elif launched:
            # A start attempted without a confirmed anchor cannot be adopted or
            # stopped by guesswork, even when its final exception is ordinary.
            cleanup.append(support.OutcomeUnconfirmed())
        if engine is not None:
            try:
                support.resources.quiesce(engine)
                support.resources.identity(engine, receipt.get("identity"))
                after = support.catalog(engine)
                support.save(output, "catalog-after-reads.json", after)
                if before is not None:
                    support.require(after == before, "DATABASE_CHANGED")
                    receipt["read_catalog_unchanged"] = True
            except BaseException:
                cleanup.append(support.OutcomeUnconfirmed())
            try:
                engine.dispose()
                receipt["engine_disposed"] = True
            except BaseException:
                cleanup.append(support.OutcomeUnconfirmed())
        outcome = support.final_failure(primary, cleanup)
        if outcome is not None:
            raise outcome from None


def _removed(source, identity):
    """Maintenance catalogs only; no business read, forced disconnect or deletion."""
    import psycopg
    from pydantic import SecretStr
    from sqlalchemy.engine import make_url

    url = make_url(source.require_database_url()).set(database="postgres")
    maintenance = source.model_copy(
        update={"database_url": SecretStr(url.render_as_string(hide_password=False))}
    )
    try:
        with (
            psycopg.connect(maintenance.psycopg_conninfo(), connect_timeout=3) as connection,
            connection.transaction(),
        ):
            connection.execute("SET TRANSACTION READ ONLY")
            support.require(
                connection.execute("SELECT current_database(),current_user").fetchone()
                == ("postgres", "laicai"),
                "MAINTENANCE_IDENTITY_INVALID",
            )
            databases = connection.execute(
                "SELECT count(*) FROM pg_database WHERE datname=%s OR oid=%s",
                (identity["database"], identity["oid"]),
            ).fetchone()[0]
            sessions = connection.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE datname=%s OR datid=%s",
                (identity["database"], identity["oid"]),
            ).fetchone()[0]
        support.require(databases == sessions == 0, "DATABASE_REMOVAL_UNCONFIRMED")
        return {"checked_at": support.service.now(), "database_count": 0, "session_count": 0}
    except BaseException:
        raise support.OutcomeUnconfirmed() from None


def test_normal_cli_stock_source_normal_tcp_and_forty_built_documents(record_property):
    support.require(os.name == "nt" and bool(shutil.which("pwsh")), "PLATFORM_REQUIRED")
    source = support.settings()
    output = (
        support.ROOT
        / "artifacts"
        / ("market-tcp-baseline-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex)
    )
    output.mkdir()
    record_property("artifact_directory", str(output))
    receipt = {
        "contract": "market-tcp-baseline-acceptance/v1",
        "status": "not_completed",
        "started_at": support.service.now(),
        "worker_started": False,
        "daily_services_changed": False,
        "scope": (
            "One saved real stock; local diagnostic, not reference hardware/50/10/10 or full T19"
        ),
    }
    primary = None
    try:
        with isolated_process_database(source, preserve_on_error_codes=support.PRESERVE) as lease:
            try:
                _exercise(lease, output, receipt)
            except BaseException as error:
                primary = support.final_failure(error, [])
                try:
                    support.save(
                        output,
                        "before-lease-exit.json",
                        {
                            **receipt,
                            "status": "unconfirmed" if support.unknown(primary) else "failed",
                        },
                    )
                except BaseException as seal_error:
                    primary = support.final_failure(primary, [seal_error])
                raise primary from None
        receipt["owned_database_cleaned"] = True
        receipt["removal"] = _removed(source, receipt["identity"])
        receipt["status"] = "passed"
    except BaseException as error:
        primary = support.final_failure(error, [])
        receipt["status"] = "unconfirmed" if support.unknown(primary) else "failed"
        receipt["reason_code"] = support.safe_reason(primary)
    receipt["finished_at"] = support.service.now()
    try:
        support.save(output, "receipt.json", receipt)
    except BaseException as error:
        primary = support.final_failure(primary, [error])
    if primary is not None:
        pytest.fail(
            support.UNKNOWN if support.unknown(primary) else "MARKET_TCP_BASELINE_FAILED",
            pytrace=False,
        )
