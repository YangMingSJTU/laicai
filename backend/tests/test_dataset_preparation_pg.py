"""Opt-in empty-input normal API test; it does not invent approved real source data."""

import copy
import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_release_results_pg import FLAGS, CleanupUnconfirmed, fingerprint, readonly_sql
from test_release_results_pg import owned as owned

from laicai.main import create_app
from laicai.market.models import Instrument
from laicai.research.backtests import baostock_review as review
from laicai.research.strategies import service
from laicai.research.strategies.schemas import CreateDraft, RevisionCommand, StrategyConfig

FLAG = "LAICAI_DATASET_PREPARATION_PG_ACCEPTANCE"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in (*FLAGS, FLAG)),
        reason="Explicit fresh-owned preparation PG and isolation opt-ins required",
    ),
]


IDENTITY_FIELDS = ("id", "venue", "symbol", "asset_type", "currency", "timezone")
BOOTSTRAP_IDENTITY = ("XSHG:510300", "XSHG", "510300", "etf", "CNY", "Asia/Shanghai")


def _bootstrap_candidate(session):
    candidate = session.get(Instrument, "XSHG:510300", populate_existing=True)
    assert candidate is not None
    assert tuple(getattr(candidate, field) for field in IDENTITY_FIELDS) == BOOTSTRAP_IDENTITY
    assert candidate.verification_status == "unverified"
    capabilities = candidate.capabilities
    assert type(capabilities) is dict
    assert capabilities["research"]["status"] == "not_connected"
    assert capabilities["research"]["reason_code"] == "SOURCE_NOT_VERIFIED"
    assert capabilities["simulation"]["status"] == "disabled"
    assert capabilities["simulation"]["reason_code"] == "SIMULATION_NOT_IMPLEMENTED"
    return candidate


def seed_empty_preparation(owned):
    """Reuse the untouched migration candidate; publishing grants no source or execution rights."""
    with Session(owned.engine) as session, session.begin():
        candidate = _bootstrap_candidate(session)
        original_capabilities = copy.deepcopy(candidate.capabilities)
        config = copy.deepcopy(service.templates()[0]["default_config"])
        config["instrument_ids"] = ["XSHG:510300"]
        config["timing"]["delay_minutes"] = 180
        draft = service.create_draft(
            session,
            CreateDraft(config=StrategyConfig.model_validate(config), idempotency_key=uuid4().hex),
        )
        service.validate_draft(
            session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=uuid4().hex)
        )
        result = service.publish_draft(
            session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=uuid4().hex)
        )
        assert tuple(getattr(candidate, field) for field in IDENTITY_FIELDS) == BOOTSTRAP_IDENTITY
        assert candidate.verification_status == "unverified"
        assert candidate.capabilities == original_capabilities
    return result


def test_empty_preparation_is_readonly_and_registration_refuses_missing_original_context(
    owned,
    record_property,
):
    owned.outcome_unconfirmed = True
    try:
        release = seed_empty_preparation(owned)
        before = fingerprint(owned.engine)
        with TestClient(create_app(owned.settings), base_url="http://127.0.0.1:8053") as client:
            with readonly_sql(client.app.state.engine) as queries:
                response = client.get(
                    "/api/v1/backtests/dataset-preparation", params={"release_id": release["id"]}
                )
                assert response.status_code == 200
                assert response.headers["cache-control"] == "no-store"
                assert response.headers["x-content-type-options"] == "nosniff"
                result = response.json()
                assert (
                    result["state"] == "no_input"
                    and result["reason_code"] == "SEALED_INPUT_REQUIRED"
                )
                assert (
                    result["candidate"] is result["dataset_id"] is result["view_context_id"] is None
                )
                assert result["review_hash"] == review.EVIDENCE_HASH
                assert all(
                    "FOR SHARE" not in query and "FOR UPDATE" not in query for query in queries
                )
                assert "SET TRANSACTION READ ONLY" in queries
            failed = client.post(
                "/api/v1/backtests/datasets/reviewed-registration",
                json={
                    "release_id": release["id"],
                    "review_hash": review.EVIDENCE_HASH,
                    "view_context_id": "v1:" + "f" * 64 + ":none:1",
                    "expected_dataset_id": "a" * 64,
                },
            )
            # The untouched bootstrap identity is unverified. The real converter
            # refuses that prerequisite before attempting the missing context.
            assert failed.status_code == 422
            assert failed.json()["detail"]["code"] == "IDENTITY_NOT_VERIFIED"
            assert failed.headers["cache-control"] == "no-store"
            assert failed.headers["x-content-type-options"] == "nosniff"
        assert fingerprint(owned.engine) == before
        record_property("empty_preparation_no_price_or_queue_fabrication", True)
        record_property("preparation_unchanged_69_tables_106_protections_13_sequences", True)
        owned.outcome_unconfirmed = False
    except BaseException as error:
        raise CleanupUnconfirmed() from error
