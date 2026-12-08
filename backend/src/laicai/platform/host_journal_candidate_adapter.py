"""Observe one confirmed private writer result; never read candidate payload data."""

import hashlib
import json
import os
import re
from pathlib import Path

from laicai.platform import host_journal_contract as c
from laicai.platform import host_journal_files as files

_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_NAMES = frozenset(("candidate.json", "review.md", "receipt.json"))
_CLOCKS = (
    "read_started_at",
    "read_completed_at",
    "write_started_at",
    "files_verified_at",
    "receipt_prepared_at",
)
_FIXED = {
    "contract": "real-finance-review-files/v1",
    "status": "candidate_only",
    "scope": "private_engineering_review_only",
    "financial_use": "not_approved_by_packet",
    "derived_business_export": "not_granted_by_packet",
    "read_clock_origin": "caller_supplied_reader_result",
}


def _require(value):
    c.require(value)


def _hash(value):
    _require(type(value) is str and _HASH.fullmatch(value) is not None)
    return value


def _size(value, maximum):
    _require(type(value) is int and 0 < value <= maximum)
    return value


def _output(value):
    _require(isinstance(value, Path) and value.is_absolute() and ".." not in value.parts)
    _require(value != Path(value.anchor) and not str(value).startswith(("\\\\", "//")))
    _require(value.resolve(strict=False) == value.absolute())
    return value


def _file(value, filename, maximum):
    _require(type(value) is dict and set(value) == {"file", "bytes", "sha256"})
    _require(type(value["file"]) is str and value["file"] == filename)
    _size(value["bytes"], maximum)
    _hash(value["sha256"])
    return value


def _receipt(raw):
    _require(type(raw) is bytes and 0 < len(raw) <= c.MAX_FILE_BYTES)

    def pairs(items):
        value = {}
        for name, item in items:
            _require(name not in value)
            value[name] = item
        return value

    def invalid(_):
        _require(False)

    value = json.loads(
        raw.decode("ascii"), object_pairs_hook=pairs, parse_float=invalid, parse_constant=invalid
    )
    _require(
        type(value) is dict and set(value) == set(_FIXED) | set(_CLOCKS) | {"candidate_id", "files"}
    )
    _require(all(type(value[k]) is str and value[k] == v for k, v in _FIXED.items()))
    _hash(value["candidate_id"])
    canonical = json.dumps(
        value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    ).encode("ascii")
    _require(raw == canonical)
    clocks = []
    for name in _CLOCKS:
        _require(type(value[name]) is str)
        clock = c.utc_clock(value[name])
        _require(c.utc_text(clock) == value[name])
        clocks.append(clock)
    _require(clocks[0] <= clocks[1] <= clocks[2] <= clocks[3] == clocks[4])
    _require(type(value["files"]) is dict and set(value["files"]) == {"candidate", "review"})
    candidate = _file(value["files"]["candidate"], "candidate.json", c.MAX_CANDIDATE_BYTES)
    review = _file(value["files"]["review"], "review.md", c.MAX_CANDIDATE_BYTES)
    _require(candidate["sha256"] == value["candidate_id"])
    _require(candidate["bytes"] + review["bytes"] + len(raw) <= c.MAX_CANDIDATE_BYTES)
    return value


def _members(operation, output):
    names = set()
    with operation.stream(os.scandir(output)) as entries:
        for entry in entries:
            # At most a fourth entry is observed, then fail without truncating.
            _require(len(names) < 3 and entry.name in _NAMES and entry.name not in names)
            names.add(entry.name)
    _require(names == _NAMES)
    return names


@files._checked
def read_candidate_receipt(operation, output):
    """One bounded rooted metadata window, with operation-local close witnesses.

    Directory identities and all three member identities/metadata are stable in
    this window. This does not re-hash payloads or recover writer-time file IDs.
    """
    output = _output(output)
    parent_id = files._identity(operation, output.parent, directory=True)
    output_id = files._identity(operation, output, directory=True)
    _members(operation, output)
    originals = {
        name: (
            files._identity(operation, output / name),
            files._metadata((output / name).stat(follow_symlinks=False)),
        )
        for name in sorted(_NAMES)
    }
    raw, identity = files._read(operation, output / "receipt.json")
    _require(identity == originals["receipt.json"][0])
    receipt = _receipt(raw)
    sizes = {
        "candidate.json": receipt["files"]["candidate"]["bytes"],
        "review.md": receipt["files"]["review"]["bytes"],
        "receipt.json": len(raw),
    }
    _require(all(originals[name][1][0] == size for name, size in sizes.items()))
    _require(files._read(operation, output / "receipt.json") == (raw, identity))
    _members(operation, output)
    for name, original in originals.items():
        actual = (
            files._identity(operation, output / name),
            files._metadata((output / name).stat(follow_symlinks=False)),
        )
        _require(actual == original)
    _require(files._identity(operation, output.parent, directory=True) == parent_id)
    _require(files._identity(operation, output, directory=True) == output_id)
    return raw


def candidate_result(written, *, output, read_receipt=None):
    """Build only typed observed metadata; coordinator chooses its own clocks."""
    output = _output(output)
    _require(
        type(written) is dict and set(written) == {"status", "candidate_id", "output", "receipt"}
    )
    _require(written["status"] == "candidate_only" and type(written["status"]) is str)
    _hash(written["candidate_id"])
    _require(type(written["output"]) is str and written["output"] == str(output))
    descriptor = _file(written["receipt"], "receipt.json", c.MAX_FILE_BYTES)
    reader = read_candidate_receipt if read_receipt is None else read_receipt
    raw = reader(output)
    value = _receipt(raw)
    digest = hashlib.sha256(raw).hexdigest()
    _require(len(raw) == descriptor["bytes"] and digest == descriptor["sha256"])
    _require(value["candidate_id"] == written["candidate_id"])
    observed_files = c.CandidateFiles(
        candidate={k: value["files"]["candidate"][k] for k in ("sha256", "bytes")},
        review={k: value["files"]["review"][k] for k in ("sha256", "bytes")},
        receipt={"sha256": digest, "bytes": len(raw)},
    )
    reference = c.CandidateReceiptSourceRef(
        kind="review_candidate_receipt", id=written["candidate_id"], sha256=digest, bytes=len(raw)
    ).model_dump(mode="json")
    details = c.CandidateWriteDetails(
        kind="review_candidate_written",
        **{
            k: value[k]
            for k in ("scope", "financial_use", "derived_business_export", "read_clock_origin")
        },
        **{k: value[k] for k in _CLOCKS[:4]},
        files=observed_files,
    )
    return {
        "object": c.CandidateObject(
            kind="private_review_candidate", id=written["candidate_id"]
        ).model_dump(mode="json"),
        "outcome": "candidate_only",
        "reason": "SOURCE_RESULT_OBSERVED",
        "after_version": {k: reference[k] for k in ("kind", "id", "sha256")},
        "source_refs": [reference],
        "details": details.model_dump(mode="json"),
    }
