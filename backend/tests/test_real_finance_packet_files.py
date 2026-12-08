"""In-memory fake private FS; no ACL, source, DB, process or actual review export."""

import copy
import io
import json
import os
from datetime import timedelta
from pathlib import Path

import pytest
from real_finance_packet_test_inputs import RECEIVED
from test_real_finance_packet_contract import inputs as inputs

from laicai.execution import real_finance_packet_contract as contract
from laicai.execution import real_finance_packet_files as writer


class MemoryPath(type(Path())):
    storage = None

    def exists(self):
        return str(self) in self.storage.nodes

    def resolve(self, strict=False):
        if strict and not self.exists():
            raise FileNotFoundError
        return self

    def absolute(self):
        return self

    def iterdir(self):
        return iter(p for p in self.storage.paths() if p.parent == self)


class MemoryFS:
    def __init__(self):
        MemoryPath.storage = self
        self.parent = MemoryPath(Path.cwd().anchor) / "private-review-parent"
        self.output = self.parent / "new-review"
        self.nodes = {str(self.parent): {"kind": "dir", "identity": 1, "private": True}}
        self.created = []
        self.writes = []
        self.reads = {}
        self.fail_write = None
        self.tamper = None
        self.reparse = False
        self.change_parent = False
        self.replace_identical = None

    def paths(self):
        return [MemoryPath(name) for name in self.nodes]

    def path(self, value):
        if self.reparse or not value.is_absolute() or ".." in value.parts:
            raise ValueError("private path rejected")
        return value

    def inspect(self, value, *, directory=False, protected=False):
        self.path(value)
        row = self.nodes[str(value)]
        if row["kind"] != ("dir" if directory else "file") or not row["private"]:
            raise ValueError("private ACL rejected")
        if self.change_parent and value == self.parent and self.writes:
            return 999
        return row["identity"]

    def mkdir(self, value):
        assert not value.exists()
        self.inspect(value.parent, directory=True, protected=True)
        self.nodes[str(value)] = {"kind": "dir", "identity": 2, "private": True}
        self.created.append(value)
        return self.inspect(value, directory=True, protected=True)

    def write(self, value, raw):
        if value.exists():
            raise FileExistsError
        self.nodes[str(value)] = {
            "kind": "file",
            "identity": len(self.nodes) + 1,
            "private": True,
            "raw": raw[:1] if value.name == self.fail_write else raw,
        }
        self.writes.append(value.name)
        if value.name == self.fail_write:
            raise OSError("synthetic private write detail")
        return self.nodes[str(value)]["identity"]

    def read(self, value, *, maximum):
        if value.name == self.replace_identical and self.reads.get(str(value), 0) == 1:
            # A different private file can be stable throughout this read and
            # byte-identical; it still is not the exclusive original we wrote.
            self.nodes[str(value)]["identity"] += 1000
        self.inspect(value)
        self.reads[str(value)] = self.reads.get(str(value), 0) + 1
        raw = self.nodes[str(value)]["raw"]
        if value.name == self.tamper and self.reads[str(value)] > 1:
            raw += b"changed"
        if len(raw) > maximum:
            raise ValueError("bounded read rejected")
        return raw

    def raw(self, name, output=None):
        return self.nodes[str((output or self.output) / name)]["raw"]


@pytest.fixture
def fs(monkeypatch):
    memory = MemoryFS()
    monkeypatch.setattr(writer.private, "_path", memory.path)
    monkeypatch.setattr(writer.private, "_inspect", memory.inspect)
    monkeypatch.setattr(writer.private, "_mkdir", memory.mkdir)
    monkeypatch.setattr(writer.private, "_sync", lambda _: None)
    monkeypatch.setattr(writer.private, "_read", memory.read)
    monkeypatch.setattr(writer, "_write_bytes", memory.write)
    monkeypatch.setattr(writer, "_now", lambda: RECEIVED + timedelta(seconds=10))
    return memory


def write(inputs, fs, *, output=None, offset=0):
    return writer.write_review(
        contract.build_candidate(**inputs),
        output=output or fs.output,
        read_started_at=RECEIVED + timedelta(seconds=2 + offset),
        read_completed_at=RECEIVED + timedelta(seconds=3 + offset),
    )


def test_all_three_private_originals_reopen_without_changing_source_clocks(inputs, fs):
    packet = contract.build_candidate(**inputs)
    result = write(inputs, fs)
    assert result["status"] == "candidate_only"
    assert result["candidate_id"] == contract.candidate_id(packet)
    assert fs.raw("candidate.json") == contract.candidate_bytes(packet)
    receipt = json.loads(fs.raw("receipt.json"))
    assert receipt["read_clock_origin"] == "caller_supplied_reader_result"
    assert receipt["financial_use"] == "not_approved_by_packet"
    assert receipt["derived_business_export"] == "not_granted_by_packet"
    assert receipt["read_completed_at"] < receipt["write_started_at"]
    assert set(receipt["files"]) == {"candidate", "review"}
    assert all(count >= 2 for count in fs.reads.values())
    assert len(fs.raw("review.md")) < len(fs.raw("candidate.json"))
    assert all(code.encode() in fs.raw("review.md") for code in contract.BLOCKERS)


def test_v2_keeps_complete_original_calendar_capture_and_five_remaining_blockers(inputs, fs):
    packet = contract.build_candidate(**inputs)
    write(inputs, fs)
    retained = json.loads(fs.raw("candidate.json"))
    original = packet.calendar_receipt
    assert retained["contract"] == "real-finance-review-candidate/v2"
    assert retained["calendar_receipt"]["id"] == original.id
    assert (
        retained["calendar_receipt"]["calendar_snapshot_id"] == packet.close_projection.calendar.id
    )
    assert retained["calendar_receipt"]["payload"] == original.payload
    assert (
        retained["original_availability"]["calendar_source_receipt"]
        == "included_exact_original_receipt"
    )
    assert len(retained["blockers"]) == 5
    assert "CALENDAR_SOURCE_RECEIPT_NOT_ESTABLISHED" not in retained["blockers"]
    markdown = fs.raw("review.md").decode("utf-8")
    for value in (
        original.id,
        original.calendar_snapshot_id,
        original.registered_at.isoformat(),
        original.payload["evidence_level"],
        original.payload["request_started_at"],
        original.payload["received_at"],
        original.payload["stdout_sha256"],
        original.payload["metadata_sha256"],
        str(original.payload["stdout_bytes"]),
    ):
        assert value in markdown
    assert "不是commit" in markdown and "不是上游网络wire原文" in markdown
    assert "行情raw response未装入或定位" in markdown
    assert "原始响应未装入；" not in markdown


def test_same_payload_keeps_content_id_when_only_read_and_write_clocks_change(
    inputs, fs, monkeypatch
):
    first = write(inputs, fs)
    original = {name: fs.raw(name) for name in ("candidate.json", "review.md", "receipt.json")}
    second_path = fs.parent / "another-new-review"
    monkeypatch.setattr(writer, "_now", lambda: RECEIVED + timedelta(seconds=20))
    second = write(inputs, fs, output=second_path, offset=10)
    assert first["candidate_id"] == second["candidate_id"]
    assert original["candidate.json"] == fs.raw("candidate.json", second_path)
    assert original["review.md"] == fs.raw("review.md", second_path)
    assert original["receipt.json"] != fs.raw("receipt.json", second_path)


@pytest.mark.parametrize("unsafe", ["acl", "reparse"])
def test_unsafe_parent_rejects_before_any_new_child(inputs, fs, unsafe):
    if unsafe == "acl":
        fs.nodes[str(fs.parent)]["private"] = False
    else:
        fs.reparse = True
    with pytest.raises(writer.FilesRejected):
        write(inputs, fs)
    assert fs.created == fs.writes == []


def test_existing_leaf_is_not_adopted_or_overwritten(inputs, fs):
    write(inputs, fs)
    original = copy.deepcopy(fs.nodes)
    with pytest.raises(writer.FilesRejected):
        write(inputs, fs)
    assert fs.nodes == original


@pytest.mark.parametrize("name", ["candidate.json", "review.md", "receipt.json"])
def test_partial_failure_retains_owned_directory_and_refuses_reuse(inputs, fs, name):
    fs.fail_write = name
    with pytest.raises(writer.FilesRejected):
        write(inputs, fs)
    assert fs.output.exists() and fs.nodes[str(fs.output / name)]["raw"]
    retained = copy.deepcopy(fs.nodes)
    fs.fail_write = None
    with pytest.raises(writer.FilesRejected):
        write(inputs, fs)
    assert fs.nodes == retained


@pytest.mark.parametrize("name", ["candidate.json", "review.md", "receipt.json"])
def test_changed_final_reopen_never_returns_candidate_id(inputs, fs, name):
    fs.tamper = name
    with pytest.raises(writer.FilesRejected):
        write(inputs, fs)
    assert fs.output.exists()


def test_parent_identity_change_after_write_retains_unknown_child(inputs, fs):
    fs.change_parent = True
    with pytest.raises(writer.FilesRejected):
        write(inputs, fs)
    assert fs.output.exists() and fs.writes == ["candidate.json"]


@pytest.mark.parametrize("name", ["candidate.json", "review.md", "receipt.json"])
def test_identical_bytes_replacement_is_not_the_exclusive_original(inputs, fs, name):
    fs.replace_identical = name
    with pytest.raises(writer.FilesRejected):
        write(inputs, fs)
    assert fs.output.exists()
    assert fs.nodes[str(fs.output / name)]["identity"] >= 1000
    assert fs.nodes[str(fs.output / name)]["raw"]


def test_aggregate_cap_includes_markdown_and_receipt(inputs, fs, monkeypatch):
    packet = contract.build_candidate(**inputs)
    raw = contract.candidate_bytes(packet)
    markdown = writer.review_bytes(packet, contract.candidate_id(packet))
    monkeypatch.setattr(writer, "MAX_BYTES", len(raw) + len(markdown))
    with pytest.raises(writer.FilesRejected):
        write(inputs, fs)
    assert fs.output.exists() and fs.writes == ["candidate.json", "review.md"]
    assert not (fs.output / "receipt.json").exists()


def test_backwards_reader_clocks_reject_before_any_directory(inputs, fs):
    with pytest.raises(writer.FilesRejected):
        writer.write_review(
            contract.build_candidate(**inputs),
            output=fs.output,
            read_started_at=RECEIVED + timedelta(seconds=5),
            read_completed_at=RECEIVED + timedelta(seconds=2),
        )
    assert fs.created == []


def test_low_level_writer_uses_exclusive_private_mode_and_fsync(monkeypatch):
    calls = []

    class Stream(io.BytesIO):
        def fileno(self):
            return 123

    def open_file(path, flags, mode):
        calls.append((flags, mode))
        return 123

    monkeypatch.setattr(writer.os, "open", open_file)
    monkeypatch.setattr(writer.os, "fdopen", lambda *_: Stream())
    monkeypatch.setattr(writer.os, "fsync", lambda fd: calls.append(("fsync", fd)))
    monkeypatch.setattr(writer.private, "_opened_identity", lambda _: (1, "file-original"))

    def inspect(_):
        calls.append(("inspect", True))
        return 1, "file-original"

    monkeypatch.setattr(writer.private, "_inspect", inspect)
    assert writer._write_bytes(Path("candidate.json"), b"verified bytes") == (1, "file-original")
    flags, mode = calls[0]
    assert flags & os.O_CREAT and flags & os.O_EXCL and mode == 0o600
    assert ("fsync", 123) in calls and calls[-1] == ("inspect", True)


def test_low_level_fsync_failure_closes_stream_without_reporting_verified(monkeypatch):
    observed = {"closed": False, "inspected": False}

    class Stream(io.BytesIO):
        def fileno(self):
            return 123

        def close(self):
            observed["closed"] = True
            super().close()

    def failed_sync(_):
        raise OSError("synthetic fsync detail")

    monkeypatch.setattr(writer.os, "open", lambda *_: 123)
    monkeypatch.setattr(writer.os, "fdopen", lambda *_: Stream())
    monkeypatch.setattr(writer.os, "fsync", failed_sync)
    monkeypatch.setattr(writer.private, "_opened_identity", lambda _: (1, "file-original"))
    monkeypatch.setattr(writer.private, "_inspect", lambda _: observed.update(inspected=True))
    with pytest.raises(OSError):
        writer._write_bytes(Path("candidate.json"), b"unconfirmed bytes")
    assert observed == {"closed": True, "inspected": False}


def test_low_level_close_failure_cannot_report_the_file_verified(monkeypatch):
    observed = {"close_attempted": False, "inspected": False}

    class Stream(io.BytesIO):
        def fileno(self):
            return 123

        def close(self):
            observed["close_attempted"] = True
            super().close()
            raise OSError("synthetic close unconfirmed")

    monkeypatch.setattr(writer.os, "open", lambda *_: 123)
    monkeypatch.setattr(writer.os, "fdopen", lambda *_: Stream())
    monkeypatch.setattr(writer.os, "fsync", lambda _: None)
    monkeypatch.setattr(writer.private, "_opened_identity", lambda _: (1, "file-original"))
    monkeypatch.setattr(writer.private, "_inspect", lambda _: observed.update(inspected=True))
    with pytest.raises(
        writer.private.LocalBackupFilesError, match="LOCAL_BACKUP_FILES_UNCONFIRMED"
    ):
        writer._write_bytes(Path("candidate.json"), b"complete bytes but unconfirmed close")
    assert observed == {"close_attempted": True, "inspected": False}


@pytest.mark.parametrize("changed_at", ["opened", "path"])
def test_low_level_writer_binds_opened_file_through_close(monkeypatch, changed_at):
    class Stream(io.BytesIO):
        def fileno(self):
            return 123

    opened = iter([1, 2 if changed_at == "opened" else 1])
    monkeypatch.setattr(writer.os, "open", lambda *_: 123)
    monkeypatch.setattr(writer.os, "fdopen", lambda *_: Stream())
    monkeypatch.setattr(writer.os, "fsync", lambda _: None)
    monkeypatch.setattr(writer.private, "_opened_identity", lambda _: next(opened))
    monkeypatch.setattr(writer.private, "_inspect", lambda _: 2 if changed_at == "path" else 1)
    with pytest.raises(writer.FilesRejected):
        writer._write_bytes(Path("candidate.json"), b"same bytes")
