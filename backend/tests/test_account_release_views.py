"""Offline detail projection from a genuinely reconstructed, frozen opening."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.sql.elements import TextClause

from laicai.execution import account_views as views
from laicai.execution import accounts, kernel, replay
from laicai.execution.models import (
    SimulationAccount,
    SimulationCommand,
    SimulationConfirmationRun,
    SimulationFact,
)
from laicai.market.models import Instrument
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.registry import CODE_HASH
from laicai.research.strategies.service import templates

AT = datetime(2026, 10, 1, 8, tzinfo=UTC)


@pytest.fixture
def opening(monkeypatch):
    config = {**templates()[0]["default_config"], "instrument_ids": ["TEST:RELEASE"]}
    config["note"] = "PRIVATE_CONFIG_NOTE"
    release = StrategyRelease(
        id="frozen-release",
        version=7,
        draft_id="PRIVATE_DRAFT_ID",
        draft_revision=19,
        strategy_version_id="PRIVATE_STRATEGY_VERSION_ID",
        config=config,
        config_hash=accounts.config_digest(config),
        code_hash=CODE_HASH,
        published_at=AT - timedelta(seconds=1),
    )
    account = kernel.Account("account-one", "CNY", Decimal("100000"), AT)
    binding = {
        "role": "strategy",
        "name": config["name"],
        "data_mode": "fixture",
        "initial_state": "running",
        "subject": {
            "id": "TEST:RELEASE",
            "venue": "TEST",
            "currency": "CNY",
            "timezone": "UTC",
            "data_mode": "fixture",
        },
        "pair_id": None,
        "release_id": release.id,
        "config": deepcopy(config),
        "config_hash": release.config_hash,
        "strategy_code_hash": release.code_hash,
        "instrument_id": "TEST:RELEASE",
        "currency": "CNY",
        "initial_cash": replay.encode(account.initial_cash),
        "created_at": replay.encode(AT),
        "rules": {"currency": "CNY"},
        "environment": accounts.environment_manifest(),
        "benchmark": {"kind": "buy_and_hold", "status": "not_configured"},
        "private_input": {"provider_token": "PRIVATE_PROVIDER_TOKEN"},
    }
    row = SimulationAccount(
        id=account.account_id,
        release_id=release.id,
        instrument_id="TEST:RELEASE",
        currency="CNY",
        data_mode="fixture",
        role="strategy",
        initial_cash=account.initial_cash,
        created_at=AT,
        binding=binding,
        binding_hash=replay.digest(binding),
        revision=0,
        state_hash=replay.account_hash(account),
        projection=accounts._cache(account, False),
        archived=False,
    )
    command = SimpleNamespace(
        response={
            "id": row.id,
            "revision": 0,
            "state_hash": row.state_hash,
            "binding_hash": row.binding_hash,
            "processed_at": replay.encode(AT),
            "initial_cash": replay.encode(account.initial_cash),
        }
    )

    class Session:
        def __init__(self):
            self.release = release
            self.gets = []
            self.identity_gets = []

        def get_bind(self):
            return SimpleNamespace(
                engine=SimpleNamespace(url=make_url("postgresql://localhost/laicai_test_release"))
            )

        def get(self, model, identifier):
            if model is Instrument:
                self.identity_gets.append(identifier)
                return Instrument(
                    id="TEST:RELEASE",
                    symbol="RELEASE",
                    venue="TEST",
                    currency="CNY",
                    timezone="UTC",
                    verification_status="fixture",
                    asset_type="etf",
                )
            self.gets.append((model, identifier))
            assert model is StrategyRelease and identifier == row.release_id
            return self.release

        def scalar(self, query):
            if isinstance(query, TextClause):
                assert str(query) == "SELECT current_database()"
                return "laicai_test_release"
            model = query.column_descriptions[0]["entity"]
            if model is SimulationAccount:
                return row
            assert model is SimulationFact  # no resume epoch on an empty opening
            return None

        def scalars(self, query):
            model = query.column_descriptions[0]["entity"]
            if model is SimulationCommand:
                return [command]
            assert model in (SimulationFact, SimulationConfirmationRun)
            return []

    monkeypatch.setattr(accounts, "utc_now", lambda: AT + timedelta(days=1))
    return SimpleNamespace(row=row, release=release, session=Session(), command=command)


def detail(opening, *, scope="fixture"):
    return views.detail(opening.session, opening.row.id, scope=scope)


def reseal_config(opening):
    release, row = opening.release, opening.row
    release.config_hash = accounts.config_digest(release.config)
    row.binding["config"] = deepcopy(release.config)
    row.binding["config_hash"] = release.config_hash
    row.binding_hash = replay.digest(row.binding)
    opening.command.response["binding_hash"] = row.binding_hash


@pytest.mark.parametrize("algorithm_id", ["dual-ma", "price-momentum"])
def test_detail_exposes_only_bound_release_metadata_after_real_reconstruction(
    opening, algorithm_id
):
    opening.release.config["algorithm_id"] = algorithm_id
    reseal_config(opening)
    before = deepcopy(opening.row.binding), deepcopy(opening.release.config)
    output = detail(opening)
    assert output["strategy_release"] == {
        "id": output["release_id"],
        "version": 7,
        "algorithm_id": algorithm_id,
        "published_at": replay.encode(AT - timedelta(seconds=1)),
        "config_hash": opening.release.config_hash,
        "code_hash": CODE_HASH,
    }
    assert output["revision"] == 0  # not release version or draft revision
    assert output["cash"] == "100000" and output["events"] == output["orders"] == []
    assert "PRIVATE_" not in str(output)
    assert "binding" not in output and "config" not in output
    assert (opening.row.binding, opening.release.config) == before
    assert opening.session.gets == [(StrategyRelease, opening.row.release_id)] * 2
    assert opening.session.identity_gets == ["TEST:RELEASE"]


def test_detail_normalizes_release_time_to_utc_and_accepts_exact_opening_boundary(opening):
    opening.release.published_at = AT.astimezone(timezone(timedelta(hours=8)))
    assert detail(opening)["strategy_release"]["published_at"] == replay.encode(AT)


@pytest.mark.parametrize("version", [None, True, False, 0, -1, "7", 7.0])
def test_invalid_release_version_never_substitutes_account_revision(opening, version):
    opening.release.version = version
    with pytest.raises(accounts.AccountConflict, match="^FROZEN_RELEASE_MISMATCH$") as error:
        detail(opening)
    assert error.value.status == 409


@pytest.mark.parametrize("algorithm_id", [None, "", "current-draft", ["dual-ma"]])
def test_unknown_or_malformed_algorithm_is_not_rendered_as_a_supported_strategy(
    opening, algorithm_id
):
    opening.release.config["algorithm_id"] = algorithm_id
    reseal_config(opening)
    with pytest.raises(accounts.AccountConflict, match="^FROZEN_RELEASE_MISMATCH$"):
        detail(opening)


@pytest.mark.parametrize("code_hash", [None, "", "a" * 63, "g" * 64, "A" * 64, 42])
def test_noncanonical_code_hash_is_rejected_even_when_binding_matches(opening, code_hash):
    opening.release.code_hash = code_hash
    opening.row.binding["strategy_code_hash"] = code_hash
    opening.row.binding_hash = replay.digest(opening.row.binding)
    opening.command.response["binding_hash"] = opening.row.binding_hash
    with pytest.raises(accounts.AccountConflict, match="^FROZEN_RELEASE_MISMATCH$"):
        detail(opening)


@pytest.mark.parametrize(
    "published_at", [None, "2026-10-01", AT.replace(tzinfo=None), AT + timedelta(microseconds=1)]
)
def test_invalid_or_post_opening_publication_time_fails_closed(opening, published_at):
    opening.release.published_at = published_at
    with pytest.raises(accounts.AccountConflict, match="^FROZEN_RELEASE_MISMATCH$"):
        detail(opening)


@pytest.mark.parametrize(
    "change", ["missing", "wrong-id", "wrong-code-hash", "wrong-config-hash", "wrong-config"]
)
def test_missing_or_changed_frozen_release_is_never_replaced_by_current_strategy(opening, change):
    if change == "missing":
        opening.session.release = None
    elif change == "wrong-id":
        opening.release.id = "different-release"
    elif change == "wrong-code-hash":
        opening.release.code_hash = "e" * 64
    elif change == "wrong-config-hash":
        opening.release.config_hash = "f" * 64
    else:
        opening.release.config["name"] = "changed release"
    with pytest.raises(accounts.AccountConflict, match="^FROZEN_RELEASE_MISMATCH$"):
        detail(opening)


@pytest.mark.parametrize(
    "code", ["FROZEN_BINDING_MISMATCH", "PROJECTION_MISMATCH", "ACCOUNT_HISTORY_INVALID"]
)
def test_reconstruction_failure_precedes_release_projection(opening, monkeypatch, code):
    def reject(*_args):
        raise accounts.AccountConflict(code)

    monkeypatch.setattr(accounts, "_reconstruct", reject)
    with pytest.raises(accounts.AccountConflict, match=f"^{code}$"):
        detail(opening)
    assert opening.session.gets == []


@pytest.mark.parametrize(
    "scope,data_mode,role,code,status",
    [
        ("unknown", "fixture", "strategy", "INVALID_ACCOUNT_SCOPE", 422),
        ("real", "fixture", "strategy", "ACCOUNT_SCOPE_MISMATCH", 403),
        ("real", "real", "strategy", "SIMULATION_MODE_IDENTITY_MISMATCH", 403),
        ("fixture", "fixture", "benchmark", "BENCHMARK_ACCOUNT_READ_ONLY", 403),
    ],
)
def test_scope_and_role_guards_precede_release_projection(
    opening, scope, data_mode, role, code, status
):
    opening.row.data_mode, opening.row.role = data_mode, role
    with pytest.raises(accounts.AccountConflict, match=f"^{code}$") as error:
        detail(opening, scope=scope)
    assert error.value.status == status and opening.session.gets == []


def test_list_item_contract_is_unchanged(opening):
    account, facts, _ = accounts._reconstruct(opening.session, opening.row)
    assert facts == []
    summary = accounts._summary(opening.row, account, opening.row.created_at)
    item = views._list_item(opening.session, opening.row, summary)
    assert "strategy_release" not in item
    assert item["release_id"] == opening.release.id and item["revision"] == 0
