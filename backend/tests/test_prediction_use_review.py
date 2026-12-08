"""Pure review/subject metadata; no quotes, database, source IO or actual issuance."""

from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from laicai.market import baostock_prediction_review as original
from laicai.market import source_policy
from laicai.research.predictions import use_review as review


def envelope():
    return {"review_hash": original.REVIEW_EVIDENCE_HASH, "payload": original.review_payload()}


def context():
    # Historical targets are deliberate. A present backfill use is reviewed at
    # generation, independently of the original market information boundary.
    return {
        "instrument_id": "XSHG:510300",
        "calendar": SimpleNamespace(covered_start=date(2026, 1, 1), covered_end=date(2026, 12, 31)),
        "resolved_target": SimpleNamespace(
            start_date=date(2026, 10, 9), end_date=date(2026, 10, 12)
        ),
        "bars": [
            SimpleNamespace(
                instrument_id="XSHG:510300",
                data_mode="real",
                source_id=original.SOURCE_ID,
                source_evidence={"evidence_hash": original.SOURCE_EVIDENCE_HASH},
                trading_date=date(2026, 10, 9),
            )
        ],
        "generated_at": datetime(2026, 10, 26, 7, tzinfo=UTC),
    }


def frozen_arguments(case):
    return {key: case[key] for key in ("instrument_id", "generated_at", "resolved_target")}


def test_original_payload_and_timestamp_spelling_survive_typed_json_round_trip():
    parsed = review.PredictionUseReview.model_validate(envelope())
    assert parsed.model_dump(mode="json") == envelope()
    assert review.digest(parsed.payload.model_dump(mode="json")) == review.ORIGINAL_REVIEW_HASH
    assert parsed.payload.reviewed_at == "2026-10-25T06:01:02.601608+00:00"
    assert all(item.received_at.endswith("+00:00") for item in parsed.payload.documents)
    assert review.PredictionUseReview.model_validate_json(parsed.model_dump_json()) == parsed
    with pytest.raises(ValidationError):
        parsed.payload.documents[0].sha256 = "f" * 64


@pytest.mark.parametrize(
    "part", ["receipt", "scope", "clock", "source", "subject", "year", "extra", "missing"]
)
@pytest.mark.parametrize("rehash", [False, True])
def test_changed_original_facts_never_become_a_new_supported_review(part, rehash):
    raw = envelope()
    payload = raw["payload"]
    if part == "receipt":
        payload["documents"][0]["sha256"] = "f" * 64
    elif part == "scope":
        payload["scope"]["derived_export"] = True
    elif part == "clock":
        payload["reviewed_at"] = "2026-10-24T06:01:02.601608+00:00"
    elif part == "source":
        payload["source_evidence_hash"] = "f" * 64
    elif part == "subject":
        payload["instrument_id"] = "XSHG:600519"
    elif part == "year":
        payload["calendar_year"] = 2027
    elif part == "extra":
        payload["approved"] = True
    else:
        del payload["remaining_ambiguity"]
    if rehash:
        raw["review_hash"] = review.digest(payload)
    with pytest.raises(ValidationError):
        review.PredictionUseReview.model_validate(raw)


@pytest.mark.parametrize("part", ["boolean", "integer", "naive-clock", "short-documents"])
def test_closed_types_do_not_coerce_authority_or_receipt_fields(part):
    raw = envelope()
    if part == "boolean":
        raw["payload"]["scope"]["personal_local_only"] = 1
    elif part == "integer":
        raw["payload"]["documents"][0]["byte_length"] = True
    elif part == "naive-clock":
        raw["payload"]["documents"][0]["received_at"] = "2026-10-25T05:59:17.012280"
    else:
        raw["payload"]["documents"].pop()
    with pytest.raises(ValidationError):
        review.PredictionUseReview.model_validate(raw)


def test_new_current_use_can_follow_old_data_and_targets_without_backdating_the_review():
    case = context()
    parsed = review.current_review(**case)
    assert parsed.model_dump(mode="json") == envelope()
    assert (
        case["resolved_target"].end_date < datetime.fromisoformat(parsed.payload.reviewed_at).date()
    )
    assert review.validate_prediction_review(parsed, **frozen_arguments(case)) == parsed


def test_current_use_without_a_prediction_target_still_checks_current_source_and_subject():
    case = context()
    case["resolved_target"] = None
    assert review.current_review(**case).model_dump(mode="json") == envelope()


def test_generation_before_review_is_rejected_but_equality_is_admitted():
    case = context()
    at = datetime.fromisoformat(original.REVIEWED_AT)
    case["generated_at"] = at - timedelta(microseconds=1)
    with pytest.raises(review.UseReviewRejected, match="REAL_PREDICTION_NOT_APPROVED"):
        review.current_review(**case)
    case["generated_at"] = at
    assert review.current_review(**case).review_hash == review.ORIGINAL_REVIEW_HASH


@pytest.mark.parametrize(
    "part", ["withdrawn", "source", "evidence", "subject", "year", "empty", "mixed"]
)
def test_every_new_current_use_requires_the_complete_exact_pair_and_scope(monkeypatch, part):
    case = context()
    bar = case["bars"][0]
    if part == "withdrawn":
        monkeypatch.setattr(source_policy, "REAL_PREDICTION_APPROVALS", {})
    elif part == "source":
        bar.source_id = "another"
        monkeypatch.setattr(
            source_policy, "REAL_PREDICTION_APPROVALS", {"another": original.SOURCE_EVIDENCE_HASH}
        )
    elif part == "evidence":
        bar.source_evidence["evidence_hash"] = "f" * 64
    elif part == "subject":
        case["instrument_id"] = bar.instrument_id = "XSHG:600519"
    elif part == "year":
        case["calendar"].covered_end = date(2027, 1, 1)
    elif part == "empty":
        case["bars"] = []
    else:
        other = deepcopy(bar)
        other.source_id = "another"
        case["bars"].append(other)
        monkeypatch.setattr(
            source_policy,
            "REAL_PREDICTION_APPROVALS",
            {
                original.SOURCE_ID: original.SOURCE_EVIDENCE_HASH,
                "another": original.SOURCE_EVIDENCE_HASH,
            },
        )
    with pytest.raises(review.UseReviewRejected, match="REAL_PREDICTION_NOT_APPROVED"):
        review.current_review(**case)


@pytest.mark.parametrize("part", ["subject", "target-year", "before-review", "naive-clock"])
def test_frozen_context_must_match_its_original_review(part):
    case = context()
    if part == "subject":
        case["instrument_id"] = "XSHG:600519"
    elif part == "target-year":
        case["resolved_target"].end_date = date(2027, 1, 4)
    elif part == "before-review":
        case["generated_at"] = datetime(2026, 10, 24, tzinfo=UTC)
    else:
        case["generated_at"] = datetime(2026, 10, 26)
    with pytest.raises(review.UseReviewRejected):
        review.validate_prediction_review(envelope(), **frozen_arguments(case))


def test_frozen_validation_never_looks_up_current_approval_or_review(monkeypatch):
    parsed = review.PredictionUseReview.model_validate(envelope())
    monkeypatch.setattr(source_policy, "REAL_PREDICTION_APPROVALS", {})
    monkeypatch.setattr(original, "REVIEW_EVIDENCE_HASH", "f" * 64)

    def unexpected():
        pytest.fail("Historical frozen review must not read today's payload")

    monkeypatch.setattr(original, "review_payload", unexpected)
    assert review.validate_prediction_review(parsed, **frozen_arguments(context())) == parsed


def test_nested_model_copy_cannot_bypass_frozen_revalidation():
    parsed = review.PredictionUseReview.model_validate(envelope())
    bad_scope = parsed.payload.scope.model_copy(update={"simulation": True})
    bad_payload = parsed.payload.model_copy(update={"scope": bad_scope})
    bypassed = parsed.model_copy(update={"payload": bad_payload})
    with pytest.raises(review.UseReviewRejected):
        review.validate_prediction_review(bypassed, **frozen_arguments(context()))


@pytest.mark.parametrize("level", ["envelope", "payload", "scope", "document"])
@pytest.mark.parametrize("channel", ["model-copy", "extra-storage", "private-storage"])
def test_hidden_instance_fields_are_rejected_before_any_serialization(level, channel):
    parsed = review.PredictionUseReview.model_validate(envelope())
    objects = {
        "envelope": parsed,
        "payload": parsed.payload,
        "scope": parsed.payload.scope,
        "document": parsed.payload.documents[0],
    }
    target = objects[level]
    if channel == "model-copy":
        # The enclosing object still holds this exact instance; mimic the
        # unknown dictionary entry produced by model_copy(update=...).
        target.__dict__["unreviewed_permission"] = True
    else:
        attribute = "__pydantic_extra__" if channel == "extra-storage" else "__pydantic_private__"
        object.__setattr__(target, attribute, {"unreviewed_permission": True})
    with pytest.raises(review.UseReviewRejected):
        review.validate_prediction_review(parsed, **frozen_arguments(context()))
    # Direct parser calls must close the same nested-instance boundary.
    with pytest.raises((ValidationError, review.UseReviewRejected)):
        review.PredictionUseReview.model_validate(parsed)


def test_model_instances_nested_in_raw_dicts_cannot_hide_extra_fields():
    parsed = review.PredictionUseReview.model_validate(envelope())
    scope = parsed.payload.scope.model_copy(update={"unreviewed_permission": True})
    raw = envelope()
    raw["payload"]["scope"] = scope
    with pytest.raises(review.UseReviewRejected):
        review.validate_prediction_review(raw, **frozen_arguments(context()))


def test_cycles_in_arbitrary_review_containers_are_rejected_without_recursing_forever():
    raw = envelope()
    raw["payload"]["loop"] = raw
    with pytest.raises(review.UseReviewRejected):
        review.validate_prediction_review(raw, **frozen_arguments(context()))


@pytest.mark.parametrize(
    "part", [None, "another-source", "hash", "subject", "year", "date", "fixture"]
)
def test_maturity_source_binds_the_original_pair_subject_year_and_exact_date(part):
    case = context()
    bar = case["bars"][0]
    expected = case["resolved_target"].end_date
    bar.trading_date = expected
    if part == "another-source":
        bar.source_id = "another-generally-approved-source"
    elif part == "hash":
        bar.source_evidence["evidence_hash"] = "f" * 64
    elif part == "subject":
        bar.instrument_id = "XSHG:600519"
    elif part == "year":
        expected = bar.trading_date = date(2027, 1, 4)
    elif part == "date":
        bar.trading_date += timedelta(days=1)
    elif part == "fixture":
        bar.data_mode = "fixture"
    arguments = {"instrument_id": case["instrument_id"], "trading_date": expected}
    if part is None:
        review.validate_maturity_source(envelope(), bar, **arguments)
    else:
        with pytest.raises(review.UseReviewRejected, match="REAL_PREDICTION_NOT_APPROVED"):
            review.validate_maturity_source(envelope(), bar, **arguments)
