"""Pure startup identity and safe expected-identity CLI; no service or database."""

import hashlib
import json
import os
import sys
from copy import deepcopy
from datetime import timedelta

import pytest
from pydantic import SecretStr

from laicai.platform import runtime_identity as runtime
from laicai.platform.config import Settings


@pytest.fixture(autouse=True)
def no_pg_environment(monkeypatch):
    for key in os.environ:
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)


@pytest.fixture
def source_tree(tmp_path):
    package = tmp_path / "src/laicai"
    package.mkdir(parents=True)
    (package / "__init__.py").write_bytes(b"# package\r\n")
    (package / "main.py").write_bytes(b"# application\n")
    (tmp_path / "pyproject.toml").write_bytes(b"[project]\nname='test'\n")
    (tmp_path / "uv.lock").write_bytes(b"version = 1\n")
    return tmp_path


def config(
    url="postgresql+psycopg://runtime_user:PRIVATE_PASSWORD@127.0.0.1:15432/laicai_test_runtime",
):
    return Settings(database_url=SecretStr(url), incident_monitor_enabled=False)


def test_source_fingerprint_uses_explicit_domain_sorted_names_sizes_and_raw_hashes(source_tree):
    rows = []
    for path in sorted(source_tree.rglob("*"), key=lambda p: p.relative_to(source_tree).as_posix()):
        if path.is_file():
            raw = path.read_bytes()
            rows.append(
                (
                    path.relative_to(source_tree).as_posix(),
                    len(raw),
                    hashlib.sha256(raw).hexdigest(),
                )
            )
    expected = hashlib.sha256(
        b"laicai-backend-startup-source/v1\0"
        + json.dumps(rows, ensure_ascii=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert runtime.source_fingerprint(backend_root=source_tree) == expected
    assert runtime.source_fingerprint(backend_root=source_tree) == expected


@pytest.mark.parametrize("changed", ["src/laicai/main.py", "pyproject.toml", "uv.lock"])
def test_source_change_or_line_endings_change_identity(source_tree, changed):
    before = runtime.source_fingerprint(backend_root=source_tree)
    path = source_tree / changed
    path.write_bytes(path.read_bytes() + b"\r\n")
    assert runtime.source_fingerprint(backend_root=source_tree) != before


def test_added_and_removed_python_files_change_catalog_but_caches_and_other_files_do_not(
    source_tree,
):
    before = runtime.source_fingerprint(backend_root=source_tree)
    cache = source_tree / "src/laicai/__pycache__"
    cache.mkdir()
    (cache / "ignored.py").write_bytes(b"# not imported source\n")
    (source_tree / "src/laicai/ignored.txt").write_bytes(b"not a source")
    assert runtime.source_fingerprint(backend_root=source_tree) == before
    added = source_tree / "src/laicai/new_module.py"
    added.write_bytes(b"# new source\n")
    assert runtime.source_fingerprint(backend_root=source_tree) != before
    added.unlink()
    assert runtime.source_fingerprint(backend_root=source_tree) == before


@pytest.mark.parametrize("missing", ["pyproject.toml", "uv.lock"])
def test_missing_metadata_is_unavailable_not_an_empty_fingerprint(source_tree, missing):
    (source_tree / missing).unlink()
    with pytest.raises(runtime.IdentityUnavailable, match="^RUNTIME_IDENTITY_UNAVAILABLE$"):
        runtime.source_fingerprint(backend_root=source_tree)


def test_two_different_scans_are_rejected_without_retry_or_partial_success(
    monkeypatch, source_tree
):
    calls = []
    original = runtime._source_catalog

    def scan(root):
        catalog = original(root)
        calls.append(True)
        if len(calls) == 2:
            catalog = deepcopy(catalog)
            catalog[0] = (catalog[0][0], catalog[0][1], "0" * 64)
        return catalog

    monkeypatch.setattr(runtime, "_source_catalog", scan)
    with pytest.raises(runtime.IdentityUnavailable):
        runtime.source_fingerprint(backend_root=source_tree)
    assert len(calls) == 2


def test_link_and_oversize_source_is_rejected(source_tree, monkeypatch):
    original = runtime._unlinked

    def link_check(path):
        original(path)
        if path.name == "main.py":
            raise OSError("PRIVATE_PATH")

    monkeypatch.setattr(runtime, "_unlinked", link_check)
    with pytest.raises(runtime.IdentityUnavailable) as captured:
        runtime.source_fingerprint(backend_root=source_tree)
    assert "PRIVATE" not in str(captured.value)
    monkeypatch.setattr(runtime, "_unlinked", original)
    monkeypatch.setattr(runtime, "MAX_FILE_BYTES", 1)
    with pytest.raises(runtime.IdentityUnavailable):
        runtime.source_fingerprint(backend_root=source_tree)


def test_database_target_domain_excludes_password_but_includes_each_explicit_target_field():
    url = "postgresql+psycopg://runtime_user:PRIVATE_PASSWORD@127.0.0.1:15432/laicai_test_runtime"
    raw = json.dumps(
        ["postgresql+psycopg", "127.0.0.1", 15432, "runtime_user", "laicai_test_runtime"],
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode()
    expected = hashlib.sha256(b"laicai-configured-database-target/v1\0" + raw).hexdigest()
    assert runtime.database_target_fingerprint(config(url)) == expected
    assert (
        runtime.database_target_fingerprint(config(url.replace("PRIVATE_PASSWORD", "ROTATED")))
        == expected
    )
    for old, new in (
        ("runtime_user", "other_user"),
        ("127.0.0.1", "localhost"),
        ("15432", "15433"),
        ("laicai_test_runtime", "laicai_test_other"),
    ):
        assert runtime.database_target_fingerprint(config(url.replace(old, new))) != expected


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://u:p@localhost/db",  # No implicit libpq/default port.
        "postgresql+psycopg://u:p@:15432/db",
        "postgresql+psycopg://:p@localhost:15432/db",
        "postgresql+psycopg://u:p@localhost:15432/",
        "postgresql+psycopg://u@localhost:15432/db",
        "postgresql+psycopg://u:p@localhost:15432/db?host=other",
        "postgresql+psycopg://u:p@localhost:15432/db?dbname=other",
        "postgresql+psycopg://u:p@localhost:15432/db?service=other",
        "postgresql+psycopg://u:p@localhost:15432/db?sslmode=require",
    ],
)
def test_ambiguous_target_is_not_compared(url):
    with pytest.raises(runtime.IdentityUnavailable):
        runtime.database_target_fingerprint(config(url))


@pytest.mark.parametrize(
    "key", ["PGHOST", "PGDATABASE", "PGUSER", "PGPORT", "PGSERVICE", "PGPASSWORD", "pgHost"]
)
def test_pg_environment_cannot_silently_override_or_complete_identity(monkeypatch, key):
    monkeypatch.setenv(key, "PRIVATE_ENV_VALUE")
    with pytest.raises(runtime.IdentityUnavailable) as captured:
        runtime.database_target_fingerprint(config())
    assert "PRIVATE" not in str(captured.value)


def test_freeze_is_per_call_and_model_is_immutable(monkeypatch):
    calls = []
    monkeypatch.setattr(runtime, "source_fingerprint", lambda **_: calls.append(True) or "a" * 64)
    first, second = runtime.freeze_identity(config()), runtime.freeze_identity(config())
    assert first.api_instance_id != second.api_instance_id
    assert first.started_at <= second.started_at
    assert first.started_at.utcoffset() == timedelta(0)
    assert calls == [True, True]
    with pytest.raises(ValueError):
        first.source_fingerprint = "b" * 64


def test_missing_target_does_not_scan_sources_or_make_a_partial_identity(monkeypatch):
    monkeypatch.setattr(runtime, "source_fingerprint", lambda **_: pytest.fail("unneeded scan"))
    assert runtime.freeze_identity(Settings(database_url=None)) is None


def test_expected_cli_has_only_safe_fixed_fields_and_no_application_import(monkeypatch, capsys):
    monkeypatch.setattr(runtime, "Settings", config)
    monkeypatch.setattr(runtime, "source_fingerprint", lambda **_: "a" * 64)
    before = set(sys.modules)
    assert runtime.main(["--expected"]) == 0
    captured = capsys.readouterr()
    value = json.loads(captured.out)
    assert set(value) == {
        "contract",
        "schema_revision",
        "source_fingerprint",
        "database_target_fingerprint",
        "access_policy_fingerprint",
    }
    assert value["contract"] == "local-runtime-expected/v2"
    assert value["schema_revision"] == "0051_intraday_monitor"
    assert captured.err == "" and "PRIVATE" not in captured.out
    assert set(sys.modules) - before == set()


@pytest.mark.parametrize("argv", [[], ["--help"], ["--expected", "PRIVATE_ARG"], ["PRIVATE_ARG"]])
def test_cli_rejects_unknown_arguments_without_echoing_values(argv, capsys):
    assert runtime.main(argv) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == "RUNTIME_IDENTITY_UNAVAILABLE\n"


def test_cli_hides_configuration_and_source_diagnostics(monkeypatch, capsys):
    def invalid():
        raise ValueError("PRIVATE_DSN_PASSWORD_PATH")

    monkeypatch.setattr(runtime, "Settings", invalid)
    assert runtime.main(["--expected"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == "RUNTIME_IDENTITY_UNAVAILABLE\n"
