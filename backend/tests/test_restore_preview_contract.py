"""Pure boundary checks; no database, subprocess, OS control or restored facts."""

from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy.engine import make_url

from laicai.platform import access_control, restore_preview
from laicai.platform import restore_preview_contract as contract
from laicai.platform.config import Settings
from laicai.platform.restore_preview_cli import arguments, main
from laicai.platform.restore_preview_frontend import freeze_preview_frontend


def descriptor():
    identifier = "a" * 32
    return {
        "contract": "restore-preview-descriptor/v1",
        "preview_id": "b" * 32,
        "restore_id": identifier,
        "backup_id": "c" * 32,
        "schema_revision": "0051_intraday_monitor",
        "created_at": "2026-10-25T10:00:00Z",
        "archive_completed_at": "2026-10-25T09:00:00Z",
        "origin": "http://127.0.0.1:28059",
        "identity": {
            "database": "laicai_test_restore_" + identifier,
            "oid": 16384,
            "owner": "laicai",
            "owner_oid": 10,
            "marker": "laicai-local-backup-restore:" + identifier,
            "system_identifier": "7700496648866530768",
        },
        "source_fingerprint": "d" * 64,
        "backend_fingerprint": "e" * 64,
        "frontend_fingerprint": "f" * 64,
    }


def test_descriptor_binds_six_fields_and_public_output_has_no_credentials():
    parsed = contract.admit_descriptor(descriptor(), now=datetime(2026, 10, 25, 11, tzinfo=UTC))
    public = contract.public_status(
        parsed, started_at="2026-10-25T10:00:01Z", checked_at=datetime(2026, 10, 25, 11, tzinfo=UTC)
    )
    assert public["read_only"] is True and public["worker_started"] is False
    assert set(public) == {
        "contract",
        "application_mode",
        "preview_id",
        "restore_id",
        "backup_id",
        "schema_revision",
        "archive_completed_at",
        "started_at",
        "checked_at",
        "origin",
        "target_fingerprint",
        "read_scope",
        "read_only",
        "worker_started",
    }
    assert len(public["target_fingerprint"]) == 64
    assert "identity" not in public and "database" not in public


@pytest.mark.parametrize(
    "key,value",
    [
        ("origin", "http://localhost:28059"),
        ("origin", "http://127.0.0.1:28059/"),
        ("origin", "https://127.0.0.1:28059"),
        ("origin", "http://127.0.0.1:28059?x=1"),
        ("schema_revision", "0045_stock_cash_evidence"),
        ("schema_revision", "0047_calendar_receipts"),
        ("preview_id", "B" * 32),
        ("created_at", "2026-10-25T10:00:00.1234567Z"),
        ("created_at", "2026-10-25T08:59:59Z"),
        ("source_fingerprint", "wrong"),
    ],
)
def test_descriptor_invalid_origin_clock_or_contract_rejects(key, value):
    raw = descriptor()
    raw[key] = value
    with pytest.raises(contract.PreviewRejected):
        contract.admit_descriptor(raw)


@pytest.mark.parametrize(
    "key,value",
    [
        ("oid", True),
        ("owner_oid", 2**32),
        ("system_identifier", "18446744073709551616"),
        ("marker", "test-owned-something"),
        ("database", "personal_daily"),
        ("owner", "laicai;DROP"),
    ],
)
def test_target_identity_is_not_an_arbitrary_database_selector(key, value):
    raw = descriptor()
    raw["identity"][key] = value
    with pytest.raises(contract.PreviewRejected):
        contract.admit_descriptor(raw)


def test_outer_and_nested_copied_models_cannot_wash_unknown_fields():
    parsed = contract.admit_descriptor(descriptor())
    for value in (
        parsed.model_copy(update={"secret": "not-public"}),
        parsed.model_copy(
            update={"identity": parsed.identity.model_copy(update={"password": "x"})}
        ),
        descriptor() | {"identity": parsed.identity.model_copy(update={"password": "x"})},
    ):
        with pytest.raises(contract.PreviewRejected):
            contract.admit_descriptor(value)


def test_future_descriptor_and_future_start_do_not_get_a_status():
    with pytest.raises(contract.PreviewRejected):
        contract.admit_descriptor(descriptor(), now=datetime(2026, 10, 25, 9, tzinfo=UTC))
    with pytest.raises(contract.PreviewRejected):
        contract.public_status(
            descriptor(),
            started_at="2026-10-25T10:00:02Z",
            checked_at=datetime(2026, 10, 25, 10, 0, 1, tzinfo=UTC),
        )


def test_mode_policy_changes_without_putting_password_verifier_in_public_hash(monkeypatch):
    parsed = contract.admit_descriptor(descriptor())
    monkeypatch.setattr(contract, "load_descriptor", lambda _: parsed)
    monkeypatch.setattr(
        restore_preview.tools,
        "describe_release",
        lambda _: {
            "backend_fingerprint": parsed.backend_fingerprint,
            "frontend_fingerprint": parsed.frontend_fingerprint,
        },
    )
    settings = SimpleNamespace(
        auth_enabled=False,
        auth_origin=None,
        auth_password_hash=None,
        restore_preview_descriptor=None,
    )
    ordinary = access_control.access_policy_fingerprint(settings)
    settings.restore_preview_descriptor = Path("descriptor.json")
    settings.static_dir = contract.WORKSPACE / "frontend/dist"
    preview = access_control.access_policy_fingerprint(settings)
    assert ordinary != preview and len(preview) == 64
    assert access_control.AccessRuntime(settings).cookie_name.endswith(
        "-restore-" + parsed.preview_id
    )
    settings.auth_password_hash = SecretStr("invalid unused verifier")
    assert access_control.access_policy_fingerprint(settings) == preview
    monkeypatch.setattr(
        restore_preview.tools,
        "describe_release",
        lambda _: {
            "backend_fingerprint": "0" * 64,
            "frontend_fingerprint": parsed.frontend_fingerprint,
        },
    )
    with pytest.raises(contract.PreviewRejected):
        access_control.access_policy_fingerprint(settings)


@pytest.mark.parametrize("gate", restore_preview.GATES)
def test_preview_configuration_never_inherits_a_writer_or_monitor(monkeypatch, gate):
    monkeypatch.setattr(
        contract, "load_descriptor", lambda _: contract.admit_descriptor(descriptor())
    )
    with pytest.raises(ValidationError):
        Settings(
            database_url=SecretStr(
                "postgresql+psycopg://laicai:secret@127.0.0.1:15432/"
                + descriptor()["identity"]["database"]
            ),
            restore_preview_descriptor=Path("descriptor.json"),
            **{gate: True},
        )


def test_environment_is_closed_and_never_includes_daily_approvals_or_backup_admin(monkeypatch):
    monkeypatch.setenv("LAICAI_BACKUP_RESTORE_ADMIN_URL", "secret admin URL")
    monkeypatch.setenv("PGOPTIONS", "unsafe")
    monkeypatch.setenv("LAICAI_E2E_DATABASE_ISOLATED", "1")
    config = SimpleNamespace(
        require_database_url=lambda: "target credential",
        static_dir=Path("dist"),
        restore_preview_descriptor=Path("descriptor.json"),
        auth_enabled=False,
    )
    environment = restore_preview._environment(config)
    assert environment["LAICAI_DATABASE_URL"] == "target credential"
    assert set(environment) <= set(restore_preview.OS_ENV) | {
        "LAICAI_DATABASE_URL",
        "LAICAI_STATIC_DIR",
        "LAICAI_RESTORE_PREVIEW_DESCRIPTOR",
        "LAICAI_AUTH_ENABLED",
    } | {"LAICAI_" + x.upper() for x in restore_preview.GATES}
    assert all(environment["LAICAI_" + name.upper()] == "false" for name in restore_preview.GATES)


def test_frontend_requires_explicit_build_support_and_does_not_enable_ordinary_html():
    parsed = contract.admit_descriptor(descriptor())
    supported = (
        '<html><head><meta name="laicai-restore-preview-client" '
        'content="restore-preview/v1"></head><body></body></html>'
    )
    result = freeze_preview_frontend(supported, parsed)
    assert 'name="laicai-restore-preview"' in result and parsed.preview_id in result
    for html in ("<html><head></head></html>", supported + supported, result):
        with pytest.raises(contract.PreviewRejected):
            freeze_preview_frontend(html, parsed)


def test_cli_help_and_bad_arguments_do_not_import_runtime_or_probe(monkeypatch, capsys):
    monkeypatch.setattr(restore_preview, "start", lambda *_a, **_k: pytest.fail("resource call"))
    assert main(["--help"]) == 0
    assert main(["start", "--backup-id", "a" * 32, "--port", "08000"]) == 2
    assert "secret" not in capsys.readouterr().out
    assert arguments(["start", "--backup-id", "a" * 32, "--port", "28059"])[1]["port"] == 28059


def test_wrong_admin_target_rejected_before_any_restore(monkeypatch):
    monkeypatch.setattr(restore_preview.control, "_listeners", lambda _: set())
    monkeypatch.setattr(restore_preview.backup, "restore", lambda *_a, **_k: pytest.fail("restore"))
    with pytest.raises(contract.PreviewRejected):
        restore_preview.start(
            SimpleNamespace(
                enabled=True,
                restore_admin_url=SecretStr(
                    "postgresql+psycopg://laicai:secret@remote.example:15432/postgres"
                ),
            ),
            backup_id="a" * 32,
            port=28059,
            workspace=Path.cwd(),
            settings=SimpleNamespace(restore_preview_descriptor=None),
        )


def test_native_uint64_evidence_preserves_exact_integer_domain(monkeypatch):
    saved = []
    monkeypatch.setattr(
        restore_preview.control, "_write", lambda path, value: saved.append(deepcopy(value))
    )
    value = {"launcher": {"created_at_ticks": 18446744073709551614}}
    restore_preview._save(Path("x.json"), value)
    assert saved == [value] and type(saved[0]["launcher"]["created_at_ticks"]) is int


def test_admin_role_need_not_own_postgres_but_restored_target_must_match_connected_owner():
    url = make_url("postgresql+psycopg://laicai:secret@127.0.0.1:15432/postgres")
    admin = ("postgres", 5, "postgres", 11, None, "7700496648866530768", "laicai", 10)
    assert restore_preview._observed_identity(admin, url, database="postgres")["owner_oid"] == 10
    raw = descriptor()["identity"]
    row = (
        raw["database"],
        raw["oid"],
        raw["owner"],
        raw["owner_oid"],
        raw["marker"],
        raw["system_identifier"],
        "laicai",
        10,
    )
    assert restore_preview._observed_identity(row, url, database=raw["database"]) == raw
    with pytest.raises(contract.PreviewRejected):
        restore_preview._observed_identity(
            row[:2] + ("other", 11) + row[4:], url, database=raw["database"]
        )


def test_descriptor_private_path_is_workspace_bound_and_unknown_json_is_not_washed(
    monkeypatch, tmp_path
):
    raw = descriptor()
    path = tmp_path / ".local" / ("restore-preview-" + raw["preview_id"]) / "descriptor.json"
    monkeypatch.setattr(contract, "WORKSPACE", tmp_path)
    monkeypatch.setattr(restore_preview.files, "_inspect", lambda *a, **k: None)
    monkeypatch.setattr(restore_preview.files, "_read", lambda *a, **k: contract.canonical(raw))
    assert contract.load_descriptor(path).preview_id == raw["preview_id"]
    with pytest.raises(contract.PreviewRejected):
        contract.load_descriptor(tmp_path / "copied" / path.parent.name / "descriptor.json")
    monkeypatch.setattr(
        restore_preview.files,
        "_read",
        lambda *a, **k: b'{"contract":"wrong","contract":"duplicate"}',
    )
    with pytest.raises(contract.PreviewRejected):
        contract.load_descriptor(path)


def test_create_app_revalidates_copied_preview_settings_before_access_or_engine(monkeypatch):
    import ast

    monkeypatch.setattr(
        contract, "load_descriptor", lambda _: contract.admit_descriptor(descriptor())
    )
    config = Settings(
        database_url=SecretStr(
            "postgresql+psycopg://laicai:secret@127.0.0.1:15432/"
            + descriptor()["identity"]["database"]
        ),
        restore_preview_descriptor=Path("descriptor.json"),
    )
    path = Path(contract.__file__).parents[1] / "main.py"
    original = next(
        node
        for node in ast.parse(path.read_text(encoding="utf-8")).body
        if isinstance(node, ast.FunctionDef) and node.name == "create_app"
    )
    # Run the actual factory admission prefix without importing/mounting every
    # router or entering lifespan. The appended return is the only test seam.
    prefix = original.body[:2]
    node = ast.FunctionDef(
        name="admit",
        args=original.args,
        body=prefix + [ast.Return(ast.Name("config", ast.Load()))],
        decorator_list=[],
        returns=None,
        type_params=[],
    )
    namespace = {"Settings": Settings}
    exec(compile(ast.fix_missing_locations(ast.Module([node], [])), str(path), "exec"), namespace)
    with pytest.raises(ValidationError):
        namespace["admit"](config.model_copy(update={"incident_monitor_enabled": True}))
