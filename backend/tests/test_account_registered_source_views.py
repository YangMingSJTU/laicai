"""Pure account source projections validate frozen receipts without latest lookups."""

import csv
import io
import json
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_account_exports import statement
from test_registered_signal_contract import published_values, sealed

from laicai.execution import account_exports as exports
from laicai.execution import account_views as views
from laicai.execution import accounts, replay


def submission():
    env = published_values()
    receipt = sealed(env)
    provenance = {
        "kind": "registered_formal_fixture_submission",
        "release_id": env.release.id,
        "snapshot_id": env.snapshot.id,
        "calendar_id": env.calendar.id,
        "observation_id": env.source.id,
        "source_observed_at": replay.encode(env.source.observed_at),
        "decision_generated_at": replay.encode(env.submitted),
        "decision_close_at": replay.encode(env.close),
        "input_cutoff": replay.encode(env.snapshot.cutoff),
        "target_weight": receipt["target_weight"],
        "decision_window_id": "window-one",
        "registered_observation": receipt,
    }
    return env, SimpleNamespace(
        id="a" * 64,
        sequence=1,
        operation="submit",
        processed_at=env.submitted,
        event_id="submit-command",
        payload_hash="b" * 64,
        previous_hash="c" * 64,
        result_hash="d" * 64,
        payload={
            "request": {"order_id": "order-one", "submitted_at": replay.encode(env.submitted)},
            "provenance": provenance,
        },
    )


def reseal(receipt):
    receipt["result_hash"] = replay.digest(
        {key: value for key, value in receipt.items() if key != "result_hash"}
    )


def test_source_is_an_allowlisted_copy_of_the_actual_frozen_fact_not_current_instance():
    _, fact = submission()
    proof = fact.payload["provenance"]["registered_observation"]
    proof["explanation"] = "PRIVATE_FULL_RESEARCH_EXPLANATION"
    proof["limitations"].append("PRIVATE_SOURCE_LICENSE_NOTE")
    reseal(proof)
    before = deepcopy(fact)
    output = views._source_context(fact)
    assert output["registered_observation"] == {
        name: proof[name] for name in views.REGISTERED_OBSERVATION_FIELDS
    }
    assert set(output) == {
        "order_id",
        "snapshot_id",
        "calendar_id",
        "observation_id",
        "source_observed_at",
        "decision_generated_at",
        "input_cutoff",
        "target_weight",
        "registered_observation",
    }
    assert "PRIVATE_" not in str(output)
    assert not {"publication", "input_refs", "metrics", "explanation"} & set(
        output["registered_observation"]
    )
    assert fact == before
    output["registered_observation"]["id"] = "changed-output-only"
    assert fact.payload == before.payload


def test_manual_fixture_has_no_fabricated_registered_source_or_relabelled_market_time():
    _, fact = submission()
    provenance = fact.payload["provenance"]
    del provenance["registered_observation"], provenance["decision_window_id"]
    provenance["kind"] = "formal_fixture_submission"
    output = views._source_context(fact)
    assert output["registered_observation"] is None
    for name in ("observation_id", "source_observed_at", "decision_generated_at", "input_cutoff"):
        assert output[name] == provenance[name]
    reference = exports._reference(fact)
    assert all(reference[name] is None for name in exports.REGISTERED_REF_FIELDS)
    assert reference["observation_id"] == provenance["observation_id"]
    assert reference["received_at"] is None  # market observation is not a provider receipt


@pytest.mark.parametrize("mode", ["window", "kind", "explicit-null", "empty", "list", "text"])
def test_missing_or_nonobject_automatic_source_cannot_be_rendered_as_manual(mode):
    _, fact = submission()
    provenance = fact.payload["provenance"]
    if mode == "window":
        del provenance["registered_observation"]
        provenance["kind"] = "formal_fixture_submission"
    elif mode == "kind":
        del provenance["registered_observation"], provenance["decision_window_id"]
    else:
        del provenance["decision_window_id"]
        provenance["kind"] = "formal_fixture_submission"
        provenance["registered_observation"] = {
            "explicit-null": None,
            "empty": {},
            "list": [],
            "text": "PRIVATE_UNTRUSTED_SOURCE",
        }[mode]
    for project in (views._source_context, exports._reference):
        with pytest.raises(
            accounts.AccountConflict, match="^ACCOUNT_REGISTERED_OBSERVATION_MISMATCH$"
        ) as error:
            project(fact)
        assert error.value.status == 409


@pytest.mark.parametrize(
    "change",
    [
        "id",
        "run",
        "attempt",
        "revision",
        "input",
        "result",
        "contract",
        "release",
        "snapshot",
        "market-source",
        "close",
        "generation",
        "recording",
        "expiry",
        "publication",
        "unreviewed-proof",
    ],
)
def test_corrupt_frozen_registered_proof_fails_closed_before_detail_or_export(change):
    env, fact = submission()
    provenance = fact.payload["provenance"]
    proof = provenance["registered_observation"]
    if change in {"id", "input", "result", "contract"}:
        field = {"input": "input_hash", "result": "result_hash", "contract": "contract_hash"}.get(
            change, change
        )
        proof[field] = "f" * 64
    elif change == "run":
        proof["run_id"] = "not-a-run"
    elif change in {"attempt", "revision"}:
        proof["attempt" if change == "attempt" else "instance_revision"] = True
    elif change in {"release", "snapshot", "market-source", "close"}:
        field = {
            "release": "release_id",
            "snapshot": "snapshot_id",
            "market-source": "observation_id",
            "close": "decision_close_at",
        }[change]
        provenance[field] = (
            replay.encode(env.close + timedelta(seconds=1)) if change == "close" else "foreign"
        )
    elif change == "generation":
        proof["generated_at"] = replay.encode(env.created)
    elif change == "recording":
        proof["recorded_at"] = replay.encode(env.submitted + timedelta(microseconds=1))
    elif change == "expiry":
        proof["valid_until"] = replay.encode(env.submitted)
    elif change == "publication":
        proof["publication"]["receipt"]["status"] = "failed"
    else:
        proof["provider_payload"] = {"credentials": "PRIVATE_NOT_ALLOWED"}
    if change != "result":
        reseal(proof)  # full semantic proof must hold even with a freshly computed digest
    for project in (views._source_context, exports._reference):
        with pytest.raises(
            accounts.AccountConflict, match="^ACCOUNT_REGISTERED_OBSERVATION_MISMATCH$"
        ):
            project(fact)


def test_json_and_csv_export_only_stable_registered_source_columns_without_full_proof():
    _, fact = submission()
    proof = fact.payload["provenance"]["registered_observation"]
    proof["explanation"] = "PRIVATE_FULL_EXPLANATION"
    proof["limitations"].append("PRIVATE_LICENSE_DETAILS")
    reseal(proof)
    summary, account, _ = statement()
    before = deepcopy(fact)
    output = exports.document(summary, account, [fact])
    reference = output["source_refs"][0]
    assert set(reference) == set(exports.REF_FIELDS)
    assert all(
        reference[field] == proof[key] for field, key in exports.REGISTERED_REF_FIELDS.items()
    )
    assert reference["received_at"] is None
    assert reference["observation_id"] == fact.payload["provenance"]["observation_id"]
    assert fact == before
    encoded = exports.render(output, "json").content
    assert json.loads(encoded) == output
    csv_text = exports.render(output, "csv").content.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    source = next(row for row in rows if row["record_type"] == "source_ref")
    assert all(
        source[field] == str(proof[key]) for field, key in exports.REGISTERED_REF_FIELDS.items()
    )
    assert "PRIVATE_" not in csv_text and b"PRIVATE_" not in encoded
    assert "publication" not in csv_text and "input_refs" not in csv_text
    assert exports.render(output, "json").content == encoded
    assert exports.document(summary, account, [fact]) == output
