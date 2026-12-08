"""Reuse schema machinery, never a prior snapshot or admission result."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest
from pydantic import ValidationError
from test_incident_store import scan_finding

from laicai.platform import incident_schemas as schemas


def raw_snapshot():
    return scan_finding().snapshot.model_dump(mode="json")


def test_adapter_is_not_rebuilt_per_snapshot_read(monkeypatch):
    raw = raw_snapshot()

    def forbidden(*args, **kwargs):
        raise AssertionError("Schema construction is not snapshot verification")

    monkeypatch.setattr(schemas, "TypeAdapter", forbidden)
    assert schemas.parse_snapshot(raw).model_dump(mode="json") == raw
    assert schemas.parse_snapshot(deepcopy(raw)).model_dump(mode="json") == raw


def test_same_payload_identity_is_revalidated_after_nested_mutation():
    raw = raw_snapshot()
    original = schemas.parse_snapshot(raw)
    raw["scan"]["item"]["reason_code"] = "PRIVATE invalid reason"
    with pytest.raises(ValidationError):
        schemas.parse_snapshot(raw)
    assert original.model_dump(mode="json") == raw_snapshot()


def test_parallel_reads_do_not_share_snapshot_results_or_skip_admission():
    original = raw_snapshot()
    cases = [deepcopy(original) for _ in range(20)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(schemas.parse_snapshot, cases))
    assert len({id(result) for result in results}) == 20
    assert all(result.model_dump(mode="json") == original for result in results)
