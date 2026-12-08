"""Default-off finite backup coordinator; no scheduler, Worker or browser writes.

Only a sealed package is retention-eligible. A TOC-readable archive is not a
successful restore; restore keeps its newly created database on every outcome.
"""

import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from laicai.platform import local_backup_database as database
from laicai.platform import local_backup_files as files
from laicai.platform import local_backup_tools as tools
from laicai.platform.config import Settings
from laicai.platform.local_backup_contract import (
    MAX_FILE_BYTES,
    SCHEMA_REVISION,
    BackupManifest,
    FileInfo,
    ReleaseInfo,
    SourceInfo,
    canonical,
    daily_due,
    retention_candidates,
    utc_clock,
    utc_text,
)

_ID = re.compile(r"[0-9a-f]{32}\Z", re.ASCII)
_REASONS = frozenset({"daily", "manual", "pre_upgrade"})
_GATES = (
    "market_collection_enabled",
    "fund_distributions_enabled",
    "fund_profiles_enabled",
    "fund_cash_sources_enabled",
    "stock_profiles_enabled",
    "stock_daily_display_enabled",
    "incident_monitor_enabled",
)
_CODES = frozenset(
    "LOCAL_BACKUP_" + name
    for name in (
        "CONFIGURATION_INVALID",
        "PENDING_UNCONFIRMED",
        "SOURCE_MISMATCH",
        "CLOCK_INVALID",
        "RESOURCE_INVALID",
        "RELEASE_MISMATCH",
        "ARCHIVE_NOT_FOUND",
        "RESULT_INVALID",
        "OUTCOME_UNCONFIRMED",
    )
)


class BackupSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LAICAI_BACKUP_",
        extra="ignore",
        hide_input_in_errors=True,
    )
    enabled: bool = False
    root: Path | None = None
    pg_bin_dir: Path | None = None
    restore_admin_url: SecretStr | None = None


class LocalBackupError(ValueError):
    def __init__(self, code="LOCAL_BACKUP_OUTCOME_UNCONFIRMED"):
        self.code = (
            code if type(code) is str and code in _CODES else "LOCAL_BACKUP_OUTCOME_UNCONFIRMED"
        )
        super().__init__(self.code)


def utc_now():
    return datetime.now(UTC)


def new_id():
    return uuid4().hex


def _reject(name):
    raise LocalBackupError("LOCAL_BACKUP_" + name) from None


def _options(options):
    if not isinstance(options, BackupSettings) or options.enabled is not True:
        _reject("CONFIGURATION_INVALID")
    for value in (options.root, options.pg_bin_dir):
        if not isinstance(value, Path) or not value.is_absolute() or ".." in value.parts:
            _reject("CONFIGURATION_INVALID")


def _clock(now):
    try:
        return utc_clock(now())
    except Exception:
        _reject("CLOCK_INVALID")


def _identifier(value):
    if type(value) is not str or _ID.fullmatch(value) is None:
        _reject("RESOURCE_INVALID")
    return value


@contextmanager
def _closing(stream):
    try:
        yield stream
    except BaseException:
        try:
            stream.close()
        except BaseException:
            pass
        raise
    else:
        stream.close()


def _write(path, value):
    raw = canonical(value)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with _closing(os.fdopen(descriptor, "wb")) as stream:
        if stream.write(raw) != len(raw):
            _reject("OUTCOME_UNCONFIRMED")
        stream.flush()
        os.fsync(stream.fileno())


def _info(path):
    before = path.stat(follow_symlinks=False)
    if path.is_symlink() or path.is_junction() or before.st_nlink != 1:
        _reject("RESOURCE_INVALID")
    count, digest = 0, hashlib.sha256()
    with _closing(path.open("rb")) as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) != (
            before.st_dev,
            before.st_ino,
            before.st_size,
            before.st_mtime_ns,
        ):
            _reject("RESOURCE_INVALID")
        while block := stream.read(65536):
            count += len(block)
            if count > MAX_FILE_BYTES:
                _reject("RESOURCE_INVALID")
            digest.update(block)
    after = path.stat(follow_symlinks=False)
    if tuple(
        getattr(before, key) for key in ("st_ino", "st_dev", "st_size", "st_mtime_ns")
    ) != tuple(getattr(after, key) for key in ("st_ino", "st_dev", "st_size", "st_mtime_ns")):
        _reject("RESOURCE_INVALID")
    return FileInfo(bytes=count, sha256=digest.hexdigest())


def _configuration(settings, versions):
    if (
        type(versions) is not dict
        or set(versions) != {"pg_dump", "pg_restore"}
        or any(
            type(value) is not str or re.fullmatch(r"17\.[0-9]{1,3}", value) is None
            for value in versions.values()
        )
    ):
        _reject("RESOURCE_INVALID")
    gates = {name: getattr(settings, name) for name in _GATES}
    if any(type(value) is not bool for value in gates.values()):
        _reject("CONFIGURATION_INVALID")
    return {
        "contract": "local-backup-configuration/v1",
        "schema_revision": SCHEMA_REVISION,
        "source_gates": gates,
        "restore_gates": "all_disabled_until_separately_configured",
        "required_secrets": ["LAICAI_DATABASE_URL"],
        "secrets_included": False,
        "native_tools": versions,
        "os_schedule_installed": False,
        "images_included": False,
        "database_global_roles_included": False,
    }


def _uncertain(error, seen=None, depth=0):
    """Unexpected or nested unknown outcomes never become a confirmed failed attempt."""
    seen = set() if seen is None else seen
    if id(error) in seen or depth >= 16 or len(seen) >= 64:
        return True
    seen.add(id(error))
    if vars(error).get("backup_cleanup_unconfirmed") is True:
        return True
    if not isinstance(
        error,
        (
            LocalBackupError,
            files.LocalBackupFilesError,
            tools.LocalBackupToolError,
            database.LocalBackupDatabaseError,
        ),
    ):
        return True
    code = vars(error).get("code")
    if type(code) is not str or any(
        word in code for word in ("UNCONFIRMED", "OWNERSHIP", "CLEANUP")
    ):
        return True
    return any(
        _uncertain(child, seen, depth + 1)
        for child in (error.__cause__, error.__context__)
        if child is not None
    )


def _failed(root, stage, error):
    if stage is None:
        return
    try:
        unknown = _uncertain(error)
        files.fail_stage(
            root,
            stage,
            code=("LOCAL_BACKUP_OUTCOME_UNCONFIRMED" if unknown else "LOCAL_BACKUP_STAGE_FAILED"),
            confirmed=not unknown,
        )
    except BaseException:
        # The unclosed partial remains blocking; do not erase the original interruption.
        pass


def initialize(options, *, now=utc_now):
    if options.enabled is not True:
        return {"status": "disabled"}
    _options(options)
    root = files.open_root(options.root, create=True, now=_clock(now))
    with files.locked(root):
        files.check_root(root)
        result = {"status": "initialized", "root_id": root.descriptor.root_id}
    return result


def create(settings, options, *, workspace, reason="daily", expected_source=None, now=utc_now):
    if options.enabled is not True:
        return {"status": "disabled"}
    _options(options)
    if type(reason) is not str or reason not in _REASONS:
        _reject("CONFIGURATION_INVALID")
    if expected_source is not None:
        try:
            expected_source = SourceInfo.model_validate(expected_source)
        except Exception:
            _reject("CONFIGURATION_INVALID")
    started = _clock(now)
    root = files.open_root(options.root, create=False, now=started)
    result = None
    with files.locked(root):
        archives = files.list_archives(root)
        if files.has_unconfirmed(root):
            _reject("PENDING_UNCONFIRMED")
        stage = None
        try:
            with database.source_snapshot(settings, deadline=time.monotonic() + 120) as source:
                if expected_source is not None:
                    try:
                        matches = SourceInfo.model_validate(source.source) == expected_source
                    except Exception:
                        matches = False
                    if not matches:
                        _reject("SOURCE_MISMATCH")
                if source.source.schema_revision != SCHEMA_REVISION or any(
                    value.source.database_identity != source.source.database_identity
                    for value in archives
                ):
                    _reject("SOURCE_MISMATCH")
                # Validate clocks/duplicates even for a manual/pre-upgrade attempt.
                due = daily_due(archives, started)
                if reason == "daily" and not due:
                    result = {"status": "not_due"}
                else:
                    versions = tools.verify_toolchain(
                        options.pg_bin_dir,
                        server_version=source.source.pg_server_version,
                    )
                    identity = _identifier(new_id())
                    stage = files.begin(root, identity, reason=reason, now=started)
                    _write(stage / "logical.json", source.logical)
                    tools.dump_database(
                        options.pg_bin_dir,
                        settings,
                        stage / "database.dump",
                        snapshot=source.snapshot_id,
                    )
            # The exported snapshot and source connection must have closed successfully.
            if result is None:
                release = tools.build_release_bundle(workspace, stage / "application.zip")
                _write(stage / "configuration.json", _configuration(settings, versions))
                tools.inspect_archive(options.pg_bin_dir, stage / "database.dump")
                completed = _clock(now)
                if completed < started:
                    _reject("CLOCK_INVALID")
                manifest = BackupManifest(
                    backup_id=identity,
                    root_id=root.descriptor.root_id,
                    reason=reason,
                    started_at=started,
                    completed_at=completed,
                    source=source.source,
                    files={key: _info(stage / name) for key, name in files.FILES.items()},
                    release=ReleaseInfo(**{key: getattr(release, key) for key in RELEASE_FIELDS}),
                    archive_verification="toc_only",
                )
                files.publish(root, stage, manifest)
                result = {
                    "status": "created",
                    "backup_id": identity,
                    "archive_verification": "toc_only",
                    "retention": "unconfirmed",
                    "removed_count": None,
                }
                # Cleanup is a separate result; an error cannot turn a sealed archive into failure.
                try:
                    retained = files.list_archives(root)
                    removed = files.prune(root, retention_candidates(retained, completed))
                    result.update(retention="confirmed", removed_count=len(removed))
                except Exception:
                    pass
        except BaseException as error:
            _failed(root, stage, error)
            raise
    return result


RELEASE_FIELDS = (
    "manifest_sha256",
    "backend_fingerprint",
    "locks_fingerprint",
    "frontend_fingerprint",
)


def _archive(root, identity):
    identity = _identifier(identity)
    path = files.read_archive(root, identity)
    manifests = files.list_archives(root)
    matches = [value for value in manifests if value.backup_id == identity]
    if len(matches) != 1:
        _reject("ARCHIVE_NOT_FOUND")
    return path, matches[0]


def inspect(options, *, backup_id, now=utc_now):
    if options.enabled is not True:
        return {"status": "disabled"}
    _options(options)
    root = files.open_root(options.root, create=False, now=_clock(now))
    with files.locked(root):
        _, manifest = _archive(root, backup_id)
        result = {
            "status": "archive_verified",
            "backup_id": manifest.backup_id,
            "completed_at": utc_text(manifest.completed_at),
            "archive_verification": "toc_only",
        }
    return result


def _logical(path, expected):
    if expected.bytes > 4 * 1024 * 1024:
        _reject("RESOURCE_INVALID")
    with _closing(path.open("rb")) as stream:
        raw = stream.read(expected.bytes + 1)
    if len(raw) != expected.bytes or hashlib.sha256(raw).hexdigest() != expected.sha256:
        _reject("RESOURCE_INVALID")
    # Canonical comparison also rejects duplicate keys/whitespace/non-finite numbers.
    try:
        value = json.loads(raw)
        if canonical(value) != raw:
            _reject("RESOURCE_INVALID")
        return database.admit_logical(value)
    except Exception:
        _reject("RESOURCE_INVALID")


def restore(options, *, backup_id, workspace, now=utc_now):
    if options.enabled is not True:
        return {"status": "disabled"}
    _options(options)
    if options.restore_admin_url is None:
        _reject("CONFIGURATION_INVALID")
    started = _clock(now)
    root = files.open_root(options.root, create=False, now=started)
    with files.locked(root):
        path, manifest = _archive(root, backup_id)
        if manifest.source.schema_revision != SCHEMA_REVISION:
            _reject("RELEASE_MISMATCH")
        current = ReleaseInfo(**tools.describe_release(workspace))
        if any(
            getattr(current, name) != getattr(manifest.release, name)
            for name in ("backend_fingerprint", "locks_fingerprint")
        ):
            _reject("RELEASE_MISMATCH")
        logical = _logical(path / "logical.json", manifest.files.logical)
        tools.verify_toolchain(options.pg_bin_dir, server_version=manifest.source.pg_server_version)
        tools.inspect_archive(options.pg_bin_dir, path / "database.dump")
        restore_id = _identifier(new_id())
        record = files.begin_restore(root, restore_id, backup_id=manifest.backup_id, now=started)
        target = None
        try:
            admin = Settings(database_url=options.restore_admin_url)
            target = database.create_restore_target(
                admin,
                source=manifest.source,
                test_scope=logical["test_scope"],
                restore_id=restore_id,
                deadline=time.monotonic() + 30,
            )
            # Re-admit the whole archive immediately before native execution.
            files.read_archive(root, manifest.backup_id)
            with database.restore_target_guard(
                target, expected_source=manifest.source, deadline=time.monotonic() + 90
            ):
                rechecked = ReleaseInfo(**tools.describe_release(workspace))
                if any(
                    getattr(rechecked, name) != getattr(manifest.release, name)
                    for name in ("backend_fingerprint", "locks_fingerprint")
                ):
                    _reject("RELEASE_MISMATCH")
                tools.restore_database(options.pg_bin_dir, target.settings, path / "database.dump")
            verified = database.verify_restore_target(
                target,
                expected_source=manifest.source,
                expected_logical=logical,
                deadline=time.monotonic() + 120,
            )
            _verification(verified)
            if verified["logical_sha256"] != manifest.files.logical.sha256:
                _reject("RESULT_INVALID")
            completed = _clock(now)
            if completed < started:
                _reject("CLOCK_INVALID")
            result = {
                "contract": "local-backup-restore/v1",
                "status": "restored_verified",
                "root_id": root.descriptor.root_id,
                "restore_id": restore_id,
                "backup_id": manifest.backup_id,
                "started_at": utc_text(started),
                "completed_at": utc_text(completed),
                "database": target.name,
                "database_oid": target.oid,
                "marker": target.marker,
                "target_retained": True,
                "services_started": False,
                "verification": verified,
            }
            files.finish_restore(root, record, result)
        except BaseException:
            # An unfinished start record is unknown, never permission to retry on that target.
            # Product restore does not DROP even a known empty/failed newly created database.
            raise
    return result


def _verification(value):
    expected = {"verified", "table_count", "protection_count", "sequence_count", "logical_sha256"}
    if type(value) is not dict or set(value) != expected or value["verified"] is not True:
        _reject("RESULT_INVALID")
    if (
        any(
            type(value[key]) is not int or value[key] != count
            for key, count in (
                ("table_count", database.TABLE_COUNT),
                ("protection_count", database.PROTECTION_COUNT),
                ("sequence_count", database.SEQUENCE_COUNT),
            )
        )
        or type(value["logical_sha256"]) is not str
        or re.fullmatch(
            r"[0-9a-f]{64}",
            value["logical_sha256"],
            re.ASCII,
        )
        is None
    ):
        _reject("RESULT_INVALID")
