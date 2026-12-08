"""Pure stage amendment: no restore, engine, subprocess or service resource."""

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from starlette.responses import HTMLResponse
from test_restore_preview_service import seams as seams

from laicai.platform import access_frontend, restore_preview
from laicai.platform import restore_preview_frontend as frontend
from laicai.platform import restore_preview_readonly as readonly
from laicai.platform.restore_preview_contract import PreviewRejected, admit_descriptor
from laicai.platform.restore_preview_http import allowed_request

CLIENT = '<meta name="laicai-restore-preview-client" content="restore-preview/v1">'
ACCESS = '<meta name="laicai-access-client" content="single-user-session/v1">'
SOURCE = (
    "<!doctype html><html><head>"
    + ACCESS
    + CLIENT
    + '<title>恢复阅读</title></head><body><div id="root"></div></body></html>'
)
PATH = "/api/v1/instruments/XSHG:510300/fund-cash-refresh"


def descriptor():
    return admit_descriptor(
        {
            "contract": "restore-preview-descriptor/v1",
            "preview_id": "a" * 32,
            "restore_id": "b" * 32,
            "backup_id": "c" * 32,
            "schema_revision": "0051_intraday_monitor",
            "created_at": "2026-10-25T10:00:00Z",
            "archive_completed_at": "2026-10-25T09:00:00Z",
            "origin": "http://127.0.0.1:28059",
            "identity": {
                "database": "laicai_test_restore_" + "b" * 32,
                "oid": 16384,
                "owner": "laicai",
                "owner_oid": 10,
                "marker": "laicai-local-backup-restore:" + "b" * 32,
                "system_identifier": "7700496648866530768",
            },
            "source_fingerprint": "d" * 64,
            "backend_fingerprint": "e" * 64,
            "frontend_fingerprint": "f" * 64,
        }
    )


def test_only_existing_fund_cash_refresh_get_without_query_is_admitted():
    assert allowed_request("GET", PATH)
    for method in ("POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
        assert not allowed_request(method, PATH)
    for query in (b"refresh=1", b"limit=20", b"x=1&x=2", b"snapshot_id=" + b"a" * 64):
        assert not allowed_request("GET", PATH, query)
    assert not allowed_request("GET", PATH.replace("510300", "600519"))
    assert not allowed_request("GET", PATH.replace("XSHG", "TEST"))
    assert not allowed_request("GET", PATH + "/run")


def test_fund_cash_refresh_original_identity_select_is_exactly_admitted():
    query = "SELECT current_database(), oid FROM pg_database WHERE datname=current_database()"
    readonly._admit(text(query))
    for invalid in (
        query + " FOR UPDATE",
        query + "; SELECT pg_sleep(1)",
        query.replace("oid", "datacl"),
        query + " OR true",
    ):
        with pytest.raises(readonly.PreviewDatabaseError):
            readonly._admit(text(invalid))


@pytest.mark.parametrize(
    "unsupported",
    [
        SOURCE.replace(CLIENT, ""),
        SOURCE.replace(CLIENT, CLIENT + CLIENT),
        SOURCE.replace("restore-preview/v1", "restore-preview/v2"),
        SOURCE.replace(CLIENT, "").replace("</body>", CLIENT + "</body>"),
        SOURCE.replace(
            "</head>", '<meta name="laicai-restore-preview" content="' + "a" * 32 + '"></head>'
        ),
        SOURCE.replace(CLIENT, "<template>" + CLIENT + "</template>"),
        SOURCE.replace(CLIENT, "<div>" + CLIENT + "</div>"),
        SOURCE.replace(CLIENT, "<title>" + CLIENT + "</title>"),
        SOURCE.replace(CLIENT, "<!--" + CLIENT + "-->"),
        SOURCE.replace(
            CLIENT,
            CLIENT.replace(
                'content="restore-preview/v1"',
                'content="restore-preview/v1" content="restore-preview/v1"',
            ),
        ),
        SOURCE.replace("</head>", '<meta name="laicai-access" content="password"></head>'),
    ],
)
def test_unsupported_build_is_rejected_before_db_target_port_or_process(
    tmp_path, monkeypatch, unsupported
):
    directory = tmp_path / "frontend/dist"
    directory.mkdir(parents=True)
    (directory / "index.html").write_text(unsupported, encoding="utf-8")
    for target, member in (
        (restore_preview.control, "_listeners"),
        (restore_preview, "_identity"),
        (restore_preview.backup, "restore"),
        (restore_preview, "_command"),
        (restore_preview.subprocess, "Popen"),
    ):
        monkeypatch.setattr(target, member, lambda *_a, **_k: pytest.fail("resource phase reached"))
    with pytest.raises(PreviewRejected, match="RESTORE_PREVIEW_CONFIGURATION_INVALID"):
        restore_preview.start(
            object(),
            backup_id="c" * 32,
            port=28059,
            workspace=tmp_path,
            settings=SimpleNamespace(restore_preview_descriptor=None),
        )
    assert not (tmp_path / ".local").exists()


def test_preflight_is_exact_original_utf8_metadata_not_derived_html(tmp_path):
    index = tmp_path / "index.html"
    raw = SOURCE.encode("utf-8")
    index.write_bytes(raw)
    value = frontend.preflight_preview_frontend(index)
    assert value == {
        "contract": "restore-preview-build/v1",
        "capability": "restore-preview/v1",
        "source_index_bytes": len(raw),
        "source_index_sha256": hashlib.sha256(raw).hexdigest(),
    }


def test_password_mode_requires_access_capability_before_any_restore_phase(tmp_path, monkeypatch):
    directory = tmp_path / "frontend/dist"
    directory.mkdir(parents=True)
    index = directory / "index.html"
    index.write_text(SOURCE.replace(ACCESS, ""), encoding="utf-8")
    assert frontend.preflight_preview_frontend(index)["capability"] == "restore-preview/v1"
    monkeypatch.setattr(restore_preview.control, "_listeners", lambda *_: pytest.fail("port probe"))
    monkeypatch.setattr(restore_preview.backup, "restore", lambda *_a, **_k: pytest.fail("restore"))
    with pytest.raises(PreviewRejected, match="RESTORE_PREVIEW_CONFIGURATION_INVALID"):
        restore_preview.start(
            object(),
            backup_id="c" * 32,
            port=28059,
            workspace=tmp_path,
            settings=SimpleNamespace(restore_preview_descriptor=None, auth_enabled=True),
        )
    assert not (tmp_path / ".local").exists()


def test_windows_creation_time_representation_does_not_replace_file_identity(tmp_path, monkeypatch):
    index = tmp_path / "index.html"
    index.write_text(SOURCE, encoding="utf-8")
    original = frontend.os.fstat

    def different_creation(fd):
        value = original(fd)
        return SimpleNamespace(
            st_dev=value.st_dev,
            st_ino=value.st_ino,
            st_size=value.st_size,
            st_mtime_ns=value.st_mtime_ns,
            st_ctime_ns=value.st_ctime_ns + 1_000_000_000,
        )

    monkeypatch.setattr(frontend.os, "fstat", different_creation)
    assert (
        frontend.preflight_preview_frontend(index)["source_index_sha256"]
        == hashlib.sha256(SOURCE.encode()).hexdigest()
    )


@pytest.mark.parametrize("field", ["st_dev", "st_ino", "st_size", "st_mtime_ns"])
def test_every_stable_opened_file_identity_field_must_still_match(tmp_path, monkeypatch, field):
    index = tmp_path / "index.html"
    index.write_text(SOURCE, encoding="utf-8")
    original = frontend.os.fstat

    def different_field(fd):
        value = original(fd)
        fields = {
            key: getattr(value, key) for key in ("st_dev", "st_ino", "st_size", "st_mtime_ns")
        }
        fields[field] += 1
        return SimpleNamespace(**fields)

    monkeypatch.setattr(frontend.os, "fstat", different_field)
    with pytest.raises(PreviewRejected):
        frontend.preflight_preview_frontend(index)


def test_changed_index_after_restore_is_retained_but_never_reaches_prepare(seams, monkeypatch):
    original = restore_preview.backup.restore

    def changed(*args, **kwargs):
        value = original(*args, **kwargs)
        index = seams.root / "frontend/dist/index.html"
        index.write_bytes(index.read_bytes() + b"<!-- changed build -->")
        return value

    monkeypatch.setattr(restore_preview.backup, "restore", changed)
    with pytest.raises(PreviewRejected):
        restore_preview.start(
            seams.options,
            backup_id="9" * 32,
            port=28059,
            workspace=seams.root,
            settings=seams.settings,
        )
    assert "restore" in [row[0] for row in seams.observed]
    assert not any(row[0] in {"prepare", "server"} for row in seams.observed)


@pytest.mark.parametrize("authentication", [False, True])
def test_served_double_injection_has_its_own_exact_bytes_and_sha(tmp_path, authentication):
    index = tmp_path / "index.html"
    original = SOURCE.encode("utf-8")
    index.write_bytes(original)
    source_proof = frontend.preflight_preview_frontend(index)
    accessed = access_frontend.freeze_frontend(index) if authentication else SOURCE
    rendered = frontend.freeze_preview_frontend(accessed, descriptor())
    body = HTMLResponse(rendered).body
    access_marker = '<meta name="laicai-access" content="password">'
    preview_marker = (
        '<meta name="laicai-restore-preview" content="' + descriptor().preview_id + '">'
    )
    expected_access = (
        SOURCE.replace("</head>", access_marker + "</head>", 1) if authentication else SOURCE
    )
    assert accessed == expected_access
    expected = expected_access.replace("</head>", preview_marker + "</head>", 1).encode("utf-8")
    assert body == expected
    assert hashlib.sha256(body).hexdigest() != source_proof["source_index_sha256"]
    assert body.count(b'name="laicai-restore-preview"') == 1
    assert body.count(b'name="laicai-access"') == int(authentication)
    assert body.count(b'name="laicai-access-client"') == 1
    assert body.count(b'name="laicai-restore-preview-client"') == 1
    assert index.read_bytes() == original
    other = descriptor().model_copy(update={"preview_id": "0" * 32})
    another = frontend.freeze_preview_frontend(accessed, other).encode("utf-8")
    assert hashlib.sha256(another).hexdigest() != hashlib.sha256(body).hexdigest()


def test_repeated_or_wrong_server_injection_is_rejected_without_changing_original_index():
    rendered = frontend.freeze_preview_frontend(SOURCE, descriptor())
    bad_auth = SOURCE.replace(
        "</head>", '<meta name="laicai-access" content="password">' * 2 + "</head>"
    )
    wrong_auth = SOURCE.replace("</head>", '<meta name="laicai-access" content="bypass"></head>')
    for invalid in (rendered, bad_auth, wrong_auth):
        with pytest.raises(PreviewRejected):
            frontend.freeze_preview_frontend(invalid, descriptor())


@pytest.mark.parametrize("separator", ["\n", "\r\n", "\u2028", "\u0085"])
def test_injection_uses_original_lf_positions_and_retains_non_ascii_source(separator):
    source = SOURCE.replace("<title>恢复阅读</title>", "<title>原" + separator + "文</title>")
    value = frontend.freeze_preview_frontend(source, descriptor())
    marker = '<meta name="laicai-restore-preview" content="' + descriptor().preview_id + '">'
    assert value == source.replace("</head>", marker + "</head>", 1)
    assert value.encode("utf-8").replace(marker.encode("utf-8"), b"", 1) == source.encode("utf-8")


@pytest.mark.parametrize(
    "case", ["invalid_utf8", "too_large", "empty", "changed_stat", "hardlink", "reparse"]
)
def test_unstable_or_unsupported_index_never_becomes_a_capability(tmp_path, monkeypatch, case):
    index = tmp_path / "index.html"
    index.write_bytes(SOURCE.encode("utf-8"))
    if case == "invalid_utf8":
        index.write_bytes(b"\xff")
    elif case == "too_large":
        index.write_bytes(b"x" * (frontend.MAX_DOCUMENT_BYTES + 1))
    elif case == "empty":
        index.write_bytes(b"")
    elif case == "changed_stat":
        real = frontend.os.fstat

        def changed(fd):
            value = real(fd)
            return SimpleNamespace(
                st_dev=value.st_dev,
                st_ino=value.st_ino,
                st_size=value.st_size,
                st_mtime_ns=value.st_mtime_ns + 1,
                st_ctime_ns=value.st_ctime_ns,
            )

        monkeypatch.setattr(frontend.os, "fstat", changed)
    elif case == "hardlink":
        real = Path.stat

        def linked(self, *a, **kw):
            value = real(self, *a, **kw)
            if self == index:
                return SimpleNamespace(st_mode=value.st_mode, st_nlink=2, st_size=value.st_size)
            return value

        monkeypatch.setattr(Path, "stat", linked)
    else:
        real = Path.is_junction
        monkeypatch.setattr(Path, "is_junction", lambda self: self == index.parent or real(self))
    with pytest.raises(PreviewRejected):
        frontend.preflight_preview_frontend(index)
