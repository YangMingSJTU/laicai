"""Closed metadata and new pytest-owned files only; no candidate source or SQL."""

import copy
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta

import pytest

from laicai.platform import host_journal_candidate_adapter as adapter
from laicai.platform import host_journal_contract as c
from laicai.platform import host_journal_files as files

NOW = datetime(2026, 10, 27, 1, 2, 3, tzinfo=UTC)
CANDIDATE = b"closed candidate metadata unit input"
REVIEW = b"closed review metadata unit input"


def encode(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    ).encode("ascii")


def receipt():
    return {
        "contract": "real-finance-review-files/v1",
        "status": "candidate_only",
        "candidate_id": hashlib.sha256(CANDIDATE).hexdigest(),
        "scope": "private_engineering_review_only",
        "financial_use": "not_approved_by_packet",
        "derived_business_export": "not_granted_by_packet",
        "read_clock_origin": "caller_supplied_reader_result",
        **{
            key: c.utc_text(NOW + timedelta(seconds=index))
            for index, key in enumerate(
                ("read_started_at", "read_completed_at", "write_started_at", "files_verified_at")
            )
        },
        "receipt_prepared_at": c.utc_text(NOW + timedelta(seconds=3)),
        "files": {
            "candidate": {
                "file": "candidate.json",
                "bytes": len(CANDIDATE),
                "sha256": hashlib.sha256(CANDIDATE).hexdigest(),
            },
            "review": {
                "file": "review.md",
                "bytes": len(REVIEW),
                "sha256": hashlib.sha256(REVIEW).hexdigest(),
            },
        },
    }


def written(output, raw):
    return {
        "status": "candidate_only",
        "candidate_id": receipt()["candidate_id"],
        "output": str(output),
        "receipt": {
            "file": "receipt.json",
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        },
    }


@pytest.fixture
def storage(tmp_path):
    parent = files.open_root(tmp_path / "private-parent", create=True, now=NOW).path
    output = parent / "new-output"
    operation = files._Operation()
    files._mkdir(operation, output)
    raw = encode(receipt())
    for name, body in (("candidate.json", CANDIDATE), ("review.md", REVIEW), ("receipt.json", raw)):
        files._write_new(operation, output / name, body)
    assert operation.cleanup_confirmed is True
    return output, written(output, raw), raw


def test_rooted_observation_reads_only_receipt_and_binds_original_four_clocks(storage, monkeypatch):
    output, result, raw = storage
    seen, read = [], files._read

    def metadata_only(operation, path, **kwargs):
        seen.append(path.name)
        assert path.name == "receipt.json"
        return read(operation, path, **kwargs)

    monkeypatch.setattr(files, "_read", metadata_only)
    value = adapter.candidate_result(result, output=output)
    assert seen == ["receipt.json", "receipt.json"]
    assert set(value) == {"object", "outcome", "reason", "after_version", "source_refs", "details"}
    assert value["object"] == {"kind": "private_review_candidate", "id": result["candidate_id"]}
    assert value["after_version"]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert value["details"]["files"]["candidate"]["sha256"] == result["candidate_id"]
    assert value["details"]["files"]["receipt"]["bytes"] == len(raw)
    assert set(value["details"]) == {
        "kind",
        "scope",
        "financial_use",
        "derived_business_export",
        "read_clock_origin",
        "read_started_at",
        "read_completed_at",
        "write_started_at",
        "files_verified_at",
        "files",
    }
    assert value["details"]["files_verified_at"] == receipt()["files_verified_at"]
    assert "receipt_prepared_at" not in value["details"]
    assert "write_completed_at" not in value["details"]


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "extra",
        "output",
        "receipt_name",
        "receipt_bool",
        "receipt_hash",
        "receipt_size",
        "candidate_id",
    ],
)
def test_writer_result_is_exact_and_never_guesses_missing_metadata(storage, fault):
    output, result, raw = storage
    value = copy.deepcopy(result)
    if fault == "missing":
        del value["receipt"]
    elif fault == "extra":
        value["private"] = "not public"
    elif fault == "output":
        value["output"] = str(output.parent / "foreign")
    elif fault == "receipt_name":
        value["receipt"]["file"] = "candidate.json"
    elif fault == "receipt_bool":
        value["receipt"]["bytes"] = True
    elif fault == "receipt_hash":
        value["receipt"]["sha256"] = "0" * 64
    elif fault == "receipt_size":
        value["receipt"]["bytes"] += 1
    else:
        value["candidate_id"] = "f" * 64
    with pytest.raises(ValueError):
        adapter.candidate_result(value, output=output, read_receipt=lambda _: raw)


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "extra",
        "nested_extra",
        "wrong_id",
        "bool_bytes",
        "float_bytes",
        "oversize",
        "aggregate",
        "name",
        "scope",
        "fifth_clock",
        "clock_order",
        "clock_precision",
        "clock_zone",
    ],
)
def test_complete_resealed_receipt_still_requires_original_source_shape(storage, fault):
    output, _, _ = storage
    value = receipt()
    if fault == "missing":
        del value["receipt_prepared_at"]
    elif fault == "extra":
        value["write_completed_at"] = value["files_verified_at"]
    elif fault == "nested_extra":
        value["files"]["review"]["secret"] = "not public"
    elif fault == "wrong_id":
        value["candidate_id"] = "f" * 64
    elif fault == "bool_bytes":
        value["files"]["review"]["bytes"] = True
    elif fault == "float_bytes":
        value["files"]["review"]["bytes"] = 2.0
    elif fault == "oversize":
        value["files"]["review"]["bytes"] = c.MAX_CANDIDATE_BYTES + 1
    elif fault == "aggregate":
        value["files"]["candidate"]["bytes"] = c.MAX_CANDIDATE_BYTES - 1
    elif fault == "name":
        value["files"]["review"]["file"] = "other.md"
    elif fault == "scope":
        value["financial_use"] = "approved"
    elif fault == "fifth_clock":
        value["receipt_prepared_at"] = c.utc_text(NOW + timedelta(seconds=4))
    elif fault == "clock_order":
        value["read_completed_at"] = c.utc_text(NOW + timedelta(seconds=5))
    elif fault == "clock_precision":
        value["read_started_at"] = NOW.isoformat()
    else:
        value["read_started_at"] = NOW.isoformat().replace("+00:00", "Z")
    raw = encode(value)
    with pytest.raises(ValueError):
        adapter.candidate_result(written(output, raw), output=output, read_receipt=lambda _: raw)


@pytest.mark.parametrize(
    "fault", ["duplicate", "newline", "spaces", "nonfinite", "too_large", "dict"]
)
def test_raw_receipt_is_bounded_exact_ascii_not_a_trusted_cached_dict(storage, fault):
    output, _, original = storage
    if fault == "duplicate":
        raw = original[:-1] + b',"status":"candidate_only"}'
    elif fault == "newline":
        raw = original + b"\n"
    elif fault == "spaces":
        raw = json.dumps(receipt()).encode()
    elif fault == "nonfinite":
        raw = original.replace(b'"bytes":', b'"bytes":NaN,"discarded":', 1)
    elif fault == "too_large":
        raw = b" " * 65537
    else:
        raw = receipt()
    value = written(output, original)
    with pytest.raises(ValueError):
        adapter.candidate_result(value, output=output, read_receipt=lambda _: raw)


def test_actual_file_size_change_is_unknown_and_originals_are_not_repaired(storage, monkeypatch):
    output, result, raw = storage
    original = files._read
    count = 0

    def changed(operation, path, **kwargs):
        nonlocal count
        count += 1
        if count == 2:
            (output / "candidate.json").write_bytes(b"changed by another owner operation")
        return original(operation, path, **kwargs)

    monkeypatch.setattr(files, "_read", changed)
    with pytest.raises(files.HostJournalFilesError):
        adapter.candidate_result(result, output=output)
    assert (output / "receipt.json").read_bytes() == raw
    assert (output / "candidate.json").read_bytes() != CANDIDATE


def test_second_member_scan_rejects_concurrent_addition_and_retains_all_files(storage, monkeypatch):
    output, result, raw = storage
    read, count = files._read, 0

    def addition(operation, path, **kwargs):
        nonlocal count
        count += 1
        if count == 2:
            (output / "concurrent").write_bytes(b"retained unknown")
        return read(operation, path, **kwargs)

    monkeypatch.setattr(files, "_read", addition)
    with pytest.raises(files.HostJournalFilesError):
        adapter.candidate_result(result, output=output)
    assert len(list(output.iterdir())) == 4
    assert (output / "receipt.json").read_bytes() == raw


@pytest.mark.parametrize("kind", ["parent", "output", "member"])
def test_identical_bytes_cannot_replace_original_directory_or_member_identity(
    storage, monkeypatch, kind
):
    output, result, _ = storage
    original, counts = files._identity, {}
    selected = {"parent": output.parent, "output": output, "member": output / "candidate.json"}[
        kind
    ]

    def identity(operation, path, **kwargs):
        counts[path] = counts.get(path, 0) + 1
        value = original(operation, path, **kwargs)
        return (0, 0) if path == selected and counts[path] > 1 else value

    monkeypatch.setattr(files, "_identity", identity)
    with pytest.raises(files.HostJournalFilesError):
        adapter.candidate_result(result, output=output)


def test_extra_members_fail_on_at_most_four_enumerated_entries(storage, monkeypatch):
    output, result, _ = storage
    for index in range(20):
        (output / ("extra" + str(index))).write_bytes(b"retained")
    original, counts = os.scandir, []

    class Scan:
        closed = False

        def __init__(self, path):
            self.inner = original(path)

        def __iter__(self):
            return self

        def __next__(self):
            item = next(self.inner)
            counts.append(item.name)
            return item

        def close(self):
            self.inner.close()
            self.closed = True

    with monkeypatch.context() as scoped:
        scoped.setattr(adapter.os, "scandir", Scan)
        with pytest.raises(files.HostJournalFilesError):
            adapter.candidate_result(result, output=output)
    assert len(counts) <= 4 and len(list(output.iterdir())) == 23


def test_hardlinked_member_is_rejected_without_reading_payload(storage):
    output, result, _ = storage
    os.link(output / "candidate.json", output.parent / "retained-hardlink")
    with pytest.raises(files.HostJournalFilesError):
        adapter.candidate_result(result, output=output)
    assert (output / "candidate.json").read_bytes() == CANDIDATE


def test_receipt_stream_close_unknown_cannot_release_registration_metadata(storage, monkeypatch):
    output, result, _ = storage
    original = files._fd_stream

    class UnknownClose:
        def __init__(self, inner):
            self.inner = inner

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def close(self):
            self.inner.close()
            raise OSError("private controlled close diagnostic")

    monkeypatch.setattr(files, "_fd_stream", lambda *a, **k: UnknownClose(original(*a, **k)))
    with pytest.raises(files.HostJournalFilesError) as error:
        adapter.candidate_result(result, output=output)
    assert error.value.cleanup_confirmed is False and error.value._operation.retained
