"""Synthetic pure admission/clock/selection tests: no archive, process or database IO."""

import hashlib
import itertools
import json
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import BaseModel, ValidationError

from laicai.platform.local_backup_contract import (
    BACKUP_CONTRACT,
    MAX_FILE_BYTES,
    MAX_SAFE,
    RETENTION_DAYS,
    ROOT_CONTRACT,
    SCHEMA_REVISION,
    BackupFiles,
    BackupManifest,
    FileInfo,
    LocalBackupRejected,
    ReleaseInfo,
    RootDescriptor,
    SourceInfo,
    canonical,
    daily_due,
    digest,
    next_due,
    retention_candidates,
    utc_clock,
    utc_text,
)

NOW = datetime(2026, 10, 24, 19, tzinfo=UTC)
PRIVATE = "PRIVATE_PASSWORD_DSN_OWNER_PATH"


def root_data():
    return {"contract": ROOT_CONTRACT, "root_id": "a" * 32, "created_at": NOW}


def file_data():
    return {"bytes": 123, "sha256": "b" * 64}


def source_data():
    return {
        "database_identity": "c" * 64,
        "role_identity": "d" * 64,
        "schema_revision": SCHEMA_REVISION,
        "pg_server_version": 170007,
    }


def release_data():
    return {
        "manifest_sha256": "e" * 64,
        "backend_fingerprint": "f" * 64,
        "locks_fingerprint": "1" * 64,
        "frontend_fingerprint": None,
    }


def files_data():
    return {name: file_data() for name in ("database", "application", "configuration", "logical")}


def manifest_data(ordinal=1, completed_at=NOW, **updates):
    started_at = (
        updates["started_at"] if "started_at" in updates else completed_at - timedelta(seconds=10)
    )
    return {
        "contract": BACKUP_CONTRACT,
        "backup_id": f"{ordinal:032x}",
        "root_id": "a" * 32,
        "reason": "daily",
        "started_at": started_at,
        "completed_at": completed_at,
        "source": source_data(),
        "files": files_data(),
        "release": release_data(),
        "archive_verification": "toc_only",
        **updates,
    }


def manifest(ordinal=1, completed_at=NOW, **updates):
    return BackupManifest.model_validate(manifest_data(ordinal, completed_at, **updates))


MODEL_DATA = [
    (RootDescriptor, root_data),
    (FileInfo, file_data),
    (SourceInfo, source_data),
    (ReleaseInfo, release_data),
    (BackupFiles, files_data),
    (BackupManifest, manifest_data),
]


@pytest.mark.parametrize("model,data", MODEL_DATA)
def test_closed_frozen_models_admit_revalidated_json_and_forbid_mutation(model, data):
    value = model.model_validate(data())
    assert model.model_config["strict"] is True
    assert model.model_config["frozen"] is True
    assert model.model_config["extra"] == "forbid"
    assert model.model_config["revalidate_instances"] == "always"
    assert model.model_config["validate_default"] is True
    assert model.model_validate(value).model_dump() == value.model_dump()
    assert model.model_validate_json(canonical(value)).model_dump() == value.model_dump()
    first_field = next(iter(model.model_fields))
    with pytest.raises(ValidationError):
        setattr(value, first_field, PRIVATE)


@pytest.mark.parametrize("model,data", MODEL_DATA)
def test_models_reject_extra_fields_and_do_not_render_their_private_values(model, data):
    payload = data()
    payload["private_path"] = PRIVATE
    with pytest.raises(ValidationError) as rejected:
        model.model_validate(payload)
    assert PRIVATE not in str(rejected.value)


@pytest.mark.parametrize("model,data", MODEL_DATA)
def test_model_copy_unknown_attributes_and_extra_storage_are_read_again(model, data):
    value = model.model_validate(data())
    copied = value.model_copy(update={"secret": PRIVATE})
    assert "secret" in copied.__dict__
    with pytest.raises(ValidationError):
        model.model_validate(copied)
    with pytest.raises(LocalBackupRejected):
        canonical(copied)
    second = model.model_validate(data())
    object.__setattr__(second, "__pydantic_extra__", {"secret": PRIVATE})
    with pytest.raises(ValidationError):
        model.model_validate(second)


@pytest.mark.parametrize("model,data", MODEL_DATA)
def test_model_construct_missing_required_member_is_not_admitted(model, data):
    payload = data()
    required = next(name for name, field in model.model_fields.items() if field.is_required())
    payload.pop(required)
    forged = model.model_construct(**payload)
    with pytest.raises(ValidationError):
        model.model_validate(forged)
    with pytest.raises(LocalBackupRejected):
        digest(forged)


def test_only_two_contracts_have_validated_literal_defaults():
    root = root_data()
    root.pop("contract")
    backup = manifest_data()
    backup.pop("contract")
    assert RootDescriptor.model_validate(root).contract == ROOT_CONTRACT
    assert BackupManifest.model_validate(backup).contract == BACKUP_CONTRACT
    assert set(BackupFiles.model_fields) == {"database", "application", "configuration", "logical"}
    assert set(ReleaseInfo.model_fields) == {
        "manifest_sha256",
        "backend_fingerprint",
        "locks_fingerprint",
        "frontend_fingerprint",
    }
    assert set(SourceInfo.model_fields) == {
        "database_identity",
        "role_identity",
        "schema_revision",
        "pg_server_version",
    }


@pytest.mark.parametrize(
    "value",
    [
        "",
        "A" * 32,
        "a" * 31,
        "a" * 33,
        "a" * 31 + "\n",
        123,
        True,
        None,
        b"a" * 32,
    ],
)
@pytest.mark.parametrize("field", ["backup_id", "root_id"])
def test_manifest_identities_are_exact_lowercase_hex(field, value):
    with pytest.raises(ValidationError):
        BackupManifest.model_validate(manifest_data(**{field: value}))


@pytest.mark.parametrize("value", ["", "a" * 63, "A" * 64, "g" * 64, "a" * 65, b"a" * 64, None, 1])
def test_file_digest_is_strict_hex(value):
    with pytest.raises(ValidationError):
        FileInfo.model_validate({**file_data(), "sha256": value})


@pytest.mark.parametrize(
    "value", [0, -1, MAX_FILE_BYTES + 1, True, False, 1.0, "1", Decimal(1), None]
)
def test_file_sizes_reject_coercion_zero_and_oversize(value):
    with pytest.raises(ValidationError):
        FileInfo.model_validate({**file_data(), "bytes": value})


@pytest.mark.parametrize("value", [1, MAX_FILE_BYTES])
def test_file_size_inclusive_limits(value):
    assert FileInfo(bytes=value, sha256="a" * 64).bytes == value


@pytest.mark.parametrize("value", [169999, 180000, 17, True, 170000.0, "170000", None])
def test_only_strict_postgresql17_server_version(value):
    with pytest.raises(ValidationError):
        SourceInfo.model_validate({**source_data(), "pg_server_version": value})


@pytest.mark.parametrize("value", [170000, 179999])
def test_pg17_boundary_values(value):
    assert (
        SourceInfo.model_validate({**source_data(), "pg_server_version": value}).pg_server_version
        == value
    )


@pytest.mark.parametrize("field", ["database_identity", "role_identity"])
def test_source_hashes_not_raw_names_or_dsn(field):
    with pytest.raises(ValidationError):
        SourceInfo.model_validate({**source_data(), field: PRIVATE})


@pytest.mark.parametrize(
    "field", ["manifest_sha256", "backend_fingerprint", "locks_fingerprint", "frontend_fingerprint"]
)
def test_release_hash_members_are_not_paths(field):
    with pytest.raises(ValidationError):
        ReleaseInfo.model_validate({**release_data(), field: PRIVATE})
    payload = {**release_data(), field: "a" * 64}
    assert getattr(ReleaseInfo.model_validate(payload), field) == "a" * 64


@pytest.mark.parametrize(
    "field,value",
    [
        ("contract", "backup/v0"),
        ("reason", "restore"),
        ("archive_verification", "restored"),
    ],
)
def test_manifest_literals_do_not_expand_claims(field, value):
    with pytest.raises(ValidationError):
        BackupManifest.model_validate(manifest_data(**{field: value}))


def test_prior_schema_is_archive_metadata_not_an_execution_permission():
    payload = manifest_data()
    payload["source"]["schema_revision"] = "0042_fund_cash_recovery"
    assert (
        BackupManifest.model_validate(payload).source.schema_revision == "0042_fund_cash_recovery"
    )
    assert (
        SourceInfo.model_validate(
            {**source_data(), "schema_revision": "0017_history"}
        ).schema_revision
        == "0017_history"
    )


@pytest.mark.parametrize(
    "revision",
    [
        "0043",
        "0043_",
        "0043_A",
        "0043_aa-",
        "0043_aa\n",
        " 0043_aa",
        "0043_a" + "a" * 81,
        None,
        43,
        True,
    ],
)
def test_schema_revision_is_a_complete_strict_normal_revision(revision):
    with pytest.raises(ValidationError):
        SourceInfo.model_validate({**source_data(), "schema_revision": revision})


def test_missing_logical_or_verification_are_rejected():
    payload = manifest_data()
    del payload["files"]["logical"]
    with pytest.raises(ValidationError):
        BackupManifest.model_validate(payload)
    payload = manifest_data()
    del payload["archive_verification"]
    with pytest.raises(ValidationError):
        BackupManifest.model_validate(payload)


@pytest.mark.parametrize(
    "text,canonical_text",
    [
        ("2026-10-24T19:00:00Z", "2026-10-24T19:00:00+00:00"),
        ("2026-10-24T19:00:00.1Z", "2026-10-24T19:00:00.100000+00:00"),
        ("2026-10-24T19:00:00.000001+00:00", "2026-10-24T19:00:00.000001+00:00"),
        ("2026-10-24T19:00:00.000000Z", "2026-10-24T19:00:00+00:00"),
        ("2024-02-29T00:00:00.999999Z", "2024-02-29T00:00:00.999999+00:00"),
        ("0001-01-01T00:00:00Z", "0001-01-01T00:00:00+00:00"),
        ("9999-12-31T23:59:59.999999Z", "9999-12-31T23:59:59.999999+00:00"),
    ],
)
def test_utc_text_preserves_exact_microseconds_and_calendar(text, canonical_text):
    assert utc_text(text) == canonical_text
    assert utc_clock(text).tzinfo is UTC
    assert (
        RootDescriptor(root_id="a" * 32, created_at=text).model_dump(mode="json")["created_at"]
        == canonical_text
    )


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        0,
        1792858800,
        1.25,
        Decimal(1),
        date(2026, 10, 24),
        datetime(2026, 10, 24),
        datetime(2026, 10, 24, tzinfo=timezone(timedelta(hours=8))),
        "2026-10-24",
        "2026-10-24 19:00:00Z",
        "2026-10-24T19:00Z",
        "2026-10-24T19:00:00",
        "2026-10-24T19:00:00+08:00",
        "2026-10-24T19:00:00-00:00",
        "2026-10-24T19:00:00z",
        "2026-10-24T19:00:00.0000001Z",
        "2026-10-24T19:00:00.Z",
        "2026-10-24T24:00:00Z",
        "2026-10-24T19:60:00Z",
        "2026-10-24T19:00:60Z",
        "2026-02-29T00:00:00Z",
        "2026-04-31T00:00:00Z",
        "0000-01-01T00:00:00Z",
        "2026-10-24T19:00:00Z\n",
        " 2026-10-24T19:00:00Z",
        b"2026-10-24T19:00:00Z",
        PRIVATE,
    ],
)
def test_non_utc_non_clocks_and_seven_digits_are_rejected(value):
    with pytest.raises(LocalBackupRejected) as rejected:
        utc_clock(value)
    assert str(rejected.value) == "LOCAL_BACKUP_CONTRACT_INVALID"
    assert PRIVATE not in str(rejected.value)


def test_manifest_clock_order_equality_and_one_microsecond_inversion():
    assert manifest(started_at=NOW).completed_at == NOW
    with pytest.raises(ValidationError):
        manifest(started_at=NOW + timedelta(microseconds=1))
    exact = manifest(completed_at=NOW.replace(microsecond=2), started_at=NOW.replace(microsecond=1))
    assert exact.completed_at - exact.started_at == timedelta(microseconds=1)


def test_nested_copied_models_revalidate_at_every_layer():
    value = manifest()
    corruptions = [
        value.model_copy(update={"started_at": NOW + timedelta(microseconds=1)}),
        value.model_copy(update={"completed_at": PRIVATE}),
        value.model_copy(
            update={"source": value.source.model_copy(update={"pg_server_version": True})}
        ),
        value.model_copy(
            update={"release": value.release.model_copy(update={"frontend_fingerprint": PRIVATE})}
        ),
        value.model_copy(
            update={"files": value.files.model_copy(update={"private_path": PRIVATE})}
        ),
    ]
    for name in BackupFiles.model_fields:
        bad_file = getattr(value.files, name).model_copy(update={"bytes": True})
        corruptions.append(
            value.model_copy(update={"files": value.files.model_copy(update={name: bad_file})})
        )
    for bad in corruptions:
        with pytest.raises(ValidationError):
            BackupManifest.model_validate(bad)
        with pytest.raises(LocalBackupRejected):
            canonical(bad)
        for selector in (daily_due, retention_candidates):
            with pytest.raises(LocalBackupRejected):
                selector([bad], NOW)


def test_canonical_bytes_are_utf8_sorted_compact_and_digest_is_exact():
    value = {"z": [True, None, 3], "a": "备份", "clock": NOW.replace(microsecond=1)}
    expected = '{"a":"备份","clock":"2026-10-24T19:00:00.000001+00:00","z":[true,null,3]}'.encode()
    assert canonical(value) == expected
    assert digest(value) == hashlib.sha256(expected).hexdigest()
    assert canonical({"b": 2, "a": 1}) == canonical({"a": 1, "b": 2})
    assert canonical([manifest()]) == b"[" + canonical(manifest()) + b"]"
    wire = json.loads(canonical(manifest()))
    assert wire["archive_verification"] == "toc_only"
    assert wire["started_at"].endswith("+00:00")
    assert wire["release"]["frontend_fingerprint"] is None


@pytest.mark.parametrize(
    "value",
    [
        1.0,
        float("nan"),
        float("inf"),
        Decimal(1),
        b"x",
        {1: "x"},
        {"x": object()},
        {"x": "\ud800"},
        MAX_SAFE + 1,
        -MAX_SAFE - 1,
    ],
)
def test_canonical_rejects_lossy_or_non_json_values(value):
    with pytest.raises(LocalBackupRejected):
        canonical(value)


def test_canonical_rejects_cycles_and_unrelated_models_without_an_audit_dependency():
    class OtherModel(BaseModel):
        value: str

    cycle = []
    cycle.append(cycle)
    for value in (cycle, OtherModel(value=PRIVATE)):
        with pytest.raises(LocalBackupRejected):
            canonical(value)


@pytest.mark.parametrize(
    "now,expected",
    [
        ("2026-10-24T18:59:59.999999Z", "2026-10-24T19:00:00+00:00"),
        ("2026-10-24T19:00:00Z", "2026-10-25T19:00:00+00:00"),
        ("2026-10-24T19:00:00.000001Z", "2026-10-25T19:00:00+00:00"),
        ("2026-10-24T00:00:00Z", "2026-10-24T19:00:00+00:00"),
        ("2026-12-31T23:59:59Z", "2027-01-01T19:00:00+00:00"),
        ("2024-02-28T19:00:00Z", "2024-02-29T19:00:00+00:00"),
    ],
)
def test_next_due_is_strictly_next_1900_utc_not_current_boundary(now, expected):
    result = next_due(now)
    assert utc_text(result) == expected
    assert result > utc_clock(now)
    assert result.astimezone(timezone(timedelta(hours=8))).hour == 3


def test_next_due_rejects_unrepresentable_future_not_a_saturated_current_time():
    with pytest.raises(LocalBackupRejected):
        next_due(datetime.max.replace(tzinfo=UTC))


@pytest.mark.parametrize(
    "now,completed,is_due",
    [
        ("2026-10-24T18:00:00Z", "2026-10-23T18:59:59.999999Z", True),
        ("2026-10-24T18:00:00Z", "2026-10-23T19:00:00Z", False),
        ("2026-10-24T18:00:00Z", "2026-10-23T19:00:00.000001Z", False),
        ("2026-10-24T19:00:00Z", "2026-10-24T18:59:59.999999Z", True),
        ("2026-10-24T19:00:00Z", "2026-10-24T19:00:00Z", False),
        ("2026-10-24T23:00:00Z", "2026-10-24T19:00:00.000001Z", False),
    ],
)
@pytest.mark.parametrize("reason", ["daily", "manual", "pre_upgrade"])
def test_daily_due_uses_latest_completed_full_backup_and_exact_beijing_day(
    now, completed, is_due, reason
):
    assert daily_due([manifest(completed_at=utc_clock(completed), reason=reason)], now) is is_due


def test_empty_collection_is_immediately_due_but_never_a_retention_candidate():
    assert daily_due([], NOW) is True
    assert daily_due((), NOW) is True
    assert retention_candidates([], NOW) == ()
    assert retention_candidates((), NOW) == ()
    minimum = datetime.min.replace(tzinfo=UTC)
    first = manifest(completed_at=minimum, started_at=minimum)
    assert daily_due([first], minimum) is False
    assert retention_candidates([first], minimum) == ()


def test_retention_is_strictly_older_than_30_days_to_the_microsecond():
    boundary = NOW - timedelta(days=RETENTION_DAYS)
    entries = [
        manifest(1, boundary - timedelta(microseconds=1)),
        manifest(2, boundary),
        manifest(3, boundary + timedelta(microseconds=1)),
        manifest(4, NOW),
    ]
    assert retention_candidates(entries, NOW) == (entries[0].backup_id,)
    assert retention_candidates([entries[0]], NOW) == ()
    assert retention_candidates(entries[:2], NOW) == (entries[0].backup_id,)


def test_latest_is_kept_even_if_all_are_old_and_ties_are_deterministic():
    old = NOW - timedelta(days=31)
    entries = [manifest(1, old), manifest(3, old), manifest(2, old)]
    for permutation in itertools.permutations(entries):
        assert retention_candidates(permutation, NOW) == (
            entries[0].backup_id,
            entries[2].backup_id,
        )
        assert daily_due(permutation, NOW) is True


def test_selection_is_order_independent_and_does_not_mutate_inputs():
    entries = [
        manifest(1, NOW - timedelta(days=60)),
        manifest(2, NOW - timedelta(days=31)),
        manifest(3, NOW - timedelta(days=30)),
        manifest(4),
    ]
    original = [value.model_dump(mode="json") for value in entries]
    for permutation in itertools.permutations(entries):
        assert retention_candidates(list(permutation), NOW) == (
            entries[0].backup_id,
            entries[1].backup_id,
        )
        assert daily_due(permutation, NOW) is False
    assert [value.model_dump(mode="json") for value in entries] == original
    assert retention_candidates(deepcopy(original), NOW) == (
        entries[0].backup_id,
        entries[1].backup_id,
    )


@pytest.mark.parametrize("selector", [daily_due, retention_candidates])
@pytest.mark.parametrize(
    "kind",
    [
        "duplicate",
        "same_duplicate",
        "mixed_root",
        "mixed_database",
        "future_us",
        "incomplete",
        "old_bad",
        "new_bad",
        "generator",
        "mapping",
        "none",
    ],
)
def test_selectors_reject_all_invalid_inputs_before_any_selection(selector, kind):
    old = manifest(1, NOW - timedelta(days=31))
    current = manifest(2)
    values = [old, current]
    if kind == "duplicate":
        values.append(manifest(1, NOW - timedelta(days=32)))
    elif kind == "same_duplicate":
        values.append(current)
    elif kind == "mixed_root":
        values.append(manifest(3, root_id="b" * 32))
    elif kind == "mixed_database":
        values.append(manifest(3, source={**source_data(), "database_identity": "0" * 64}))
    elif kind == "future_us":
        values.append(manifest(3, NOW + timedelta(microseconds=1)))
    elif kind == "incomplete":
        values.append({"backup_id": "c" * 32, "completed_at": NOW})
    elif kind == "old_bad":
        values[0] = old.model_copy(update={"reason": PRIVATE})
    elif kind == "new_bad":
        values[1] = current.model_copy(update={"private_path": PRIVATE})
    elif kind == "generator":
        values = iter(values)
    elif kind == "mapping":
        values = {value.backup_id: value for value in values}
    elif kind == "none":
        values = None
    with pytest.raises(LocalBackupRejected) as rejected:
        selector(values, NOW)
    assert str(rejected.value) == "LOCAL_BACKUP_CONTRACT_INVALID"


@pytest.mark.parametrize(
    "operation",
    [next_due, lambda now: daily_due([], now), lambda now: retention_candidates([], now)],
)
@pytest.mark.parametrize(
    "now",
    [
        True,
        1,
        1.25,
        datetime(2026, 10, 24),
        "2026-10-24T19:00:00.0000001Z",
        "2026-10-24T19:00:00+08:00",
        PRIVATE,
    ],
)
def test_all_schedulers_admit_their_original_clock(operation, now):
    with pytest.raises(LocalBackupRejected):
        operation(now)


def test_contract_operations_do_not_consult_wall_clock_settings_or_external_io(monkeypatch):
    import builtins
    import socket
    import subprocess

    def forbidden(*args, **kwargs):
        raise AssertionError("No IO belongs in pure backup contracts")

    monkeypatch.setattr(builtins, "open", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    value = manifest()
    assert digest(value)
    assert next_due(NOW) == NOW + timedelta(days=1)
    assert daily_due([value], NOW) is False
    assert retention_candidates([value], NOW) == ()
