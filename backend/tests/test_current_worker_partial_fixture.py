"""Offline current partial post-split checks: never connect or launch a Worker/source."""

import ast
import inspect
import json
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import current_worker_partial_fixture as fixture
import pytest
import test_current_worker_partial_chain_fixture as previous

from laicai.execution import (
    accounts,
    comparison_sources,
    corporate_actions,
    corporate_sources,
    kernel,
    replay,
    resume_gate,
    valuation,
    valuation_sources,
)
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    StrategyVersion,
)

ANCHOR = previous.ANCHOR
RECEIVED = ANCHOR + timedelta(seconds=2)
OBSERVED = ANCHOR + timedelta(seconds=3)
SEALED = ANCHOR + timedelta(seconds=4)
NOW = ANCHOR + timedelta(seconds=5)


@pytest.fixture(autouse=True)
def frozen_unit_schema(monkeypatch):
    monkeypatch.setattr(fixture.chain, "SCHEMA_REVISION", fixture.HEAD)
    monkeypatch.setattr(fixture.chain.confirmation, "SCHEMA_REVISION", fixture.HEAD)


def signed(value):
    value["context_hash"] = replay.digest({k: v for k, v in value.items() if k != "context_hash"})
    return value


def descriptor(variant="priced"):
    original = previous.descriptor()
    frame = fixture.scenario(ANCHOR, previous.TOKEN)
    publication, price = None, None
    if variant == "priced":
        batch = fixture.price_batch(frame, RECEIVED)
        _, publication, input_hash = fixture._price_identifiers(batch)
        price = valuation.PriceReceipt(
            batch.source.source_id,
            publication["snapshot_id"],
            publication["bar_id"],
            input_hash,
            kernel.Price(
                frame.identity.id,
                "CNY",
                Decimal("50.5"),
                batch.bars[0].completed_at,
                RECEIVED,
                "raw",
            ),
            RECEIVED,
        )
    supplied, registry = fixture._source_inputs(frame, SEALED, price)
    return signed(
        {
            "contract": fixture.CONTRACT,
            "schema_revision": fixture.HEAD,
            "database": original["database"],
            "chain": original,
            "variant": variant,
            "valuation": {
                "supplied": replay.encode(supplied),
                "registry": resume_gate.registry_payload(registry),
                "price_publication": publication,
            },
            "corporate": fixture._corporate_payload(*fixture.corporate_for(frame, SEALED)),
        }
    )


def persisted(monkeypatch, value):
    session, frame, _, bundles = previous.persisted(monkeypatch, value["chain"])
    original_get, original_scalar = session.get, session.scalar
    original_identity = Instrument(**frame.identity.model_dump(mode="json"))
    session.rows[(Instrument, frame.identity.id)] = original_identity
    # These are new detached TEST rows, not edits to retained database records.
    for (model, _), row in session.rows.items():
        if model is fixture.chain.SimulationAccount:
            row.binding = {
                **row.binding,
                "data_mode": row.data_mode,
                "instrument_id": row.instrument_id,
                "currency": row.currency,
                "initial_state": "running",
                "subject": {
                    "id": frame.identity.id,
                    "venue": frame.identity.venue,
                    "currency": frame.identity.currency,
                    "timezone": frame.identity.timezone,
                    "data_mode": row.data_mode,
                },
            }
    session.members = []
    if value["variant"] == "priced":
        supplied, _ = fixture.frozen_inputs(value)
        batch = fixture.price_batch(frame, supplied.prices[0].recorded_at)
        prepared, ids, input_hash = fixture._price_identifiers(batch)
        session.rows[(BarRevision, ids["bar_id"])] = BarRevision(
            **batch.bars[0].model_dump(exclude={"is_complete"}),
            id=ids["bar_id"],
            instrument_id=frame.identity.id,
            data_mode="fixture",
            source_id=batch.source.source_id,
            source_evidence=batch.source.model_dump(mode="json"),
            normalization_version=batch.source.normalization_version,
            price_basis="unadjusted",
            currency="CNY",
            volume_unit="share",
            content_hash=prepared.bar_hashes[0],
            revises_id=None,
        )
        session.rows[(DataSnapshot, ids["snapshot_id"])] = DataSnapshot(
            id=ids["snapshot_id"],
            instrument_id=frame.identity.id,
            data_mode="fixture",
            calendar_id=prepared.calendar_hash,
            decision_date=batch.decision_date,
            cutoff=RECEIVED,
            input_hash=input_hash,
            quality={"status": "valid", "sample_count": 1, "price_basis": "unadjusted"},
        )
        session.rows[(Observation, ids["observation_id"])] = Observation(
            id=ids["observation_id"],
            instrument_id=frame.identity.id,
            strategy_version_id=fixture.pipeline.STRATEGY_ID,
            snapshot_id=ids["snapshot_id"],
            input_hash=input_hash,
            decision_date=batch.decision_date,
            observed_at=OBSERVED,
            kind="backfill",
            status="unavailable",
            reason_code="INSUFFICIENT_SAMPLES",
            ma5=None,
            ma20=None,
        )
        raw = batch.calendar
        session.rows[(CalendarSnapshot, prepared.calendar_hash)] = CalendarSnapshot(
            id=prepared.calendar_hash,
            venue="TEST",
            timezone="UTC",
            data_mode="fixture",
            covered_start=raw.covered_start,
            covered_end=raw.covered_end,
            as_of=raw.as_of,
            verified=True,
            sessions=[s.model_dump(mode="json") for s in raw.sessions],
            evidence=raw.model_dump(mode="json", exclude={"sessions"}),
        )
        session.rows[(StrategyVersion, fixture.pipeline.STRATEGY_ID)] = StrategyVersion(
            id=fixture.pipeline.STRATEGY_ID,
            code_hash=fixture.pipeline.STRATEGY_CODE_HASH,
            parameters=fixture.pipeline.STRATEGY_PARAMETERS,
            output_type="trend_observation",
        )
        session.members = [(0, ids["bar_id"])]

    def scalar(statement):
        text = str(statement)
        if "count(" in text:
            return 0
        if "FROM snapshot_bars" in text:
            return session.members[0][1] if session.members else None
        if "FROM observations" in text:
            return value["valuation"]["price_publication"]["observation_id"]
        return original_scalar(statement)

    def execute(statement):
        assert not session.closed
        text = str(statement)
        session.calls.append(text)
        assert "FROM snapshot_bars" in text and "FOR UPDATE" not in text
        return SimpleNamespace(all=lambda: session.members)

    session.scalar, session.execute, session.get = scalar, execute, original_get
    return session, frame, bundles


@pytest.mark.parametrize("variant", fixture.VARIANTS)
def test_descriptor_is_sealed_json_and_original_b_descriptor_is_unchanged(variant):
    value = descriptor(variant)
    copy = json.loads(json.dumps(value))
    assert fixture.validate_descriptor(copy) == value
    assert value["chain"] == previous.descriptor()
    supplied, approvals = fixture.frozen_inputs(copy)
    assert supplied.as_of == fixture.chain._stamp(
        value["chain"]["synthetic_times"]["last_completed_close"]
    )
    assert supplied.actions.events == fixture.chain.actions_for(fixture._frame(value))
    assert supplied.calendar.recorded_at == supplied.actions.recorded_at == SEALED
    assert len(approvals) == 3
    assert "postgresql" not in json.dumps(value).lower()
    assert len(json.dumps(value).encode()) < 100000


def test_one_new_c_raw_sample_does_not_fill_gaps_or_turn_into_formal_strategy_output():
    value, frame = descriptor(), fixture.scenario(ANCHOR, previous.TOKEN)
    batch = fixture.price_batch(frame, RECEIVED)
    prepared, ids, _ = fixture._price_identifiers(batch)
    assert len(batch.bars) == 1 and batch.kind == "backfill"
    assert batch.bars[0].completed_at == fixture.chain._stamp(
        value["chain"]["synthetic_times"]["last_completed_close"]
    )
    assert batch.bars[0].completed_at > frame.initial_batch.bars[-1].completed_at
    assert batch.bars[0].raw_hash not in {b.raw_hash for b in frame.initial_batch.bars}
    assert batch.bars[0].received_at == batch.cutoff == RECEIVED
    assert batch.bars[0].source_published_at is None
    assert prepared.result.status == "unavailable"
    assert prepared.result.reason_code == "INSUFFICIENT_SAMPLES"
    assert set(ids) == {"snapshot_id", "bar_id", "observation_id"}
    assert all(len(identifier) == 64 for identifier in ids.values())
    assert all(
        getattr(batch.bars[0], name) == Decimal("50.5") for name in ("open", "high", "low", "close")
    )
    assert not batch.source.identity_verified and not batch.source.usage_verified
    assert batch.calendar == frame.initial_batch.calendar


@pytest.mark.parametrize("variant", fixture.VARIANTS)
def test_prepare_uses_actual_receipt_and_observation_clock_and_never_values(monkeypatch, variant):
    expected, session, calls = descriptor(variant), previous.FakeSession(), []
    original = deepcopy(expected["chain"])
    times = iter((RECEIVED, OBSERVED, SEALED) if variant == "priced" else (SEALED,))
    monkeypatch.setattr(fixture, "utc_now", lambda: next(times))
    monkeypatch.setattr(fixture, "Session", lambda *_: session)

    def prepare(connection, anchor, token):
        calls.append(("F-chain", connection, anchor, token))
        return original

    monkeypatch.setattr(fixture.chain, "prepare_submitted", prepare)

    def publish(_session, prepared, **kwargs):
        assert kwargs["observed_at"] == OBSERVED
        assert prepared.batch.cutoff == RECEIVED <= OBSERVED
        assert len(prepared.batch.bars) == 1
        assert prepared.result.reason_code == "INSUFFICIENT_SAMPLES"
        calls.append("C")
        ids = expected["valuation"]["price_publication"]
        return SimpleNamespace(
            snapshot_id=ids["snapshot_id"],
            observation_id=ids["observation_id"],
            kind="backfill",
            reused=False,
            status="unavailable",
        )

    monkeypatch.setattr(fixture.pipeline, "commit_observation", publish)
    actual = fixture.prepare_submitted("synthetic-connection", ANCHOR, previous.TOKEN, variant)
    assert actual == expected and original == expected["chain"]
    assert calls[0] == ("F-chain", "synthetic-connection", ANCHOR, previous.TOKEN)
    assert calls[1:] == (["C"] if variant == "priced" else [])
    assert session.closed


@pytest.mark.parametrize("variant", [None, True, "complete", "real", "PRICED"])
def test_unknown_variant_fails_before_preparation(monkeypatch, variant):
    monkeypatch.setattr(
        fixture.chain, "prepare_submitted", lambda *_: pytest.fail("F-chain prepared")
    )
    with pytest.raises(RuntimeError, match="VARIANT_INVALID"):
        fixture.prepare_submitted(object(), ANCHOR, previous.TOKEN, variant)


@pytest.mark.parametrize(
    "change",
    [
        lambda v: v.update(contract="current-worker-dividend-fixture/v1"),
        lambda v: v.update(schema_revision="0033_stock_profiles"),
        lambda v: v.update(database="laicai_local_20261020"),
        lambda v: v.update(variant="complete"),
        lambda v: v.update(extra=True),
        lambda v: v["chain"].update(worker_started=True),
        lambda v: v["valuation"]["supplied"].update(as_of=v["chain"]["synthetic_times"]["formal"]),
        lambda v: v["valuation"]["supplied"]["prices"][0]["price"].update(amount="100"),
        lambda v: v["valuation"]["supplied"]["prices"][0]["price"].update(amount="101"),
        lambda v: v["valuation"]["supplied"]["prices"][0].update(bar_id="f" * 64),
        lambda v: v["valuation"]["price_publication"].update(snapshot_id="f" * 64),
        lambda v: v["valuation"]["price_publication"].update(extra=True),
        lambda v: v["valuation"]["supplied"]["actions"].update(events=[]),
        lambda v: v["valuation"]["supplied"]["actions"].update(complete=1),
        lambda v: v["valuation"]["supplied"]["actions"]["events"][0].update(gross_per_share="2"),
        lambda v: v["valuation"]["registry"][0].update(normalized_hash="f" * 64),
        lambda v: v["valuation"]["registry"][0].update(data_mode="real"),
        lambda v: v["valuation"]["registry"][0]["max_age"].update(microseconds=True),
        lambda v: v["valuation"]["registry"].reverse(),
        lambda v: v["valuation"]["supplied"]["calendar"].update(
            recorded_at=v["chain"]["synthetic_times"]["formal"]
        ),
    ],
)
def test_resigning_cannot_change_price_action_authority_or_original_context(change):
    value = descriptor()
    change(value)
    with pytest.raises(RuntimeError, match="CURRENT_"):
        fixture.validate_descriptor(signed(value))


@pytest.mark.parametrize("variant", fixture.VARIANTS)
def test_raw_retained_inputs_and_normal_source_gates_accept_priced_split(monkeypatch, variant):
    value = descriptor(variant)
    session, frame, _ = persisted(monkeypatch, value)
    supplied, registry = fixture.retained(session, value, NOW)
    original = (
        valuation_sources.PROVIDERS,
        valuation_sources.TRUSTED_REGISTRY,
        corporate_sources.PROVIDERS,
        accounts.utc_now,
        fixture.pipeline.commit_observation,
    )
    # Only the DB connection boundary is mocked here; production load/approval,
    # snapshot matching and comparison-calendar validators execute unchanged.
    monkeypatch.setattr(
        valuation_sources, "_load", lambda _s, row, now, provider: provider(None, row, now)
    )
    with fixture.provide_inputs(session, value, NOW):
        first = valuation_sources.PROVIDERS[frame.identity.id](None, None, NOW)
        assert first == supplied
        for role in fixture.chain.EXPECTED:
            row = session.rows[
                (fixture.chain.SimulationAccount, value["chain"][f"{role}_account_id"])
            ]
            at, prices, actions, reasons, raw = valuation_sources.load(session, row, now=NOW)
            assert at == supplied.as_of and prices == supplied.prices
            assert actions == supplied.actions and not reasons
            assert raw["supplied"] == value["valuation"]["supplied"]
            proof = comparison_sources.load(session, row, NOW)
            assert proof["as_of"] == replay.encode(supplied.as_of)
        session.closed = True  # Both provider closures must survive released DB reads.
        assert (
            valuation_sources.PROVIDERS[frame.identity.id](None, None, NOW + timedelta(seconds=1))
            == supplied
        )
        assert (
            accounts.utc_now is original[3] and fixture.pipeline.commit_observation is original[4]
        )
    assert (
        valuation_sources.PROVIDERS,
        valuation_sources.TRUSTED_REGISTRY,
        corporate_sources.PROVIDERS,
    ) == original[:3]
    assert registry == fixture.frozen_inputs(value)[1]


@pytest.mark.parametrize("variant", fixture.VARIANTS)
def test_reentering_provider_does_not_redate_inputs_or_approvals(monkeypatch, variant):
    value = descriptor(variant)
    original = deepcopy(value)
    inputs = []
    for now in (NOW, NOW + timedelta(seconds=20)):
        session, frame, _ = persisted(monkeypatch, value)
        with fixture.provide_inputs(session, value, now):
            supplied = valuation_sources.PROVIDERS[frame.identity.id](None, None, now)
            inputs.append(
                (
                    replay.encode(supplied),
                    resume_gate.registry_payload(valuation_sources.TRUSTED_REGISTRY),
                )
            )
    assert (
        inputs[0] == inputs[1] == (value["valuation"]["supplied"], value["valuation"]["registry"])
    )
    assert value == original


@pytest.mark.parametrize(
    "field,change",
    [
        (BarRevision, lambda row: setattr(row, "close", Decimal("100"))),
        (
            BarRevision,
            lambda row: setattr(row, "completed_at", row.completed_at - timedelta(days=1)),
        ),
        (BarRevision, lambda row: setattr(row, "raw_hash", "f" * 64)),
        (BarRevision, lambda row: row.source_evidence.update(usage_verified=0)),
        (DataSnapshot, lambda row: row.quality.update(sample_count=True)),
        (DataSnapshot, lambda row: setattr(row, "input_hash", "f" * 64)),
        (Observation, lambda row: setattr(row, "status", "bullish")),
        (Observation, lambda row: setattr(row, "kind", "formal")),
        (Observation, lambda row: setattr(row, "observed_at", RECEIVED - timedelta(seconds=1))),
        (Observation, lambda row: setattr(row, "observed_at", SEALED + timedelta(seconds=1))),
        (CalendarSnapshot, lambda row: row.sessions.pop()),
        (CalendarSnapshot, lambda row: setattr(row, "verified", 1)),
        (StrategyVersion, lambda row: setattr(row, "code_hash", "f" * 64)),
    ],
)
def test_raw_publication_tampering_is_not_hidden_by_a_signed_dto(monkeypatch, field, change):
    value = descriptor()
    session, _, _ = persisted(monkeypatch, value)
    row = next(row for (kind, _), row in session.rows.items() if kind is field)
    change(row)
    with pytest.raises(RuntimeError, match="PERSISTED_PRICE_INVALID"):
        fixture.retained(session, value, NOW)


@pytest.mark.parametrize(
    "members", [[], [(1, "f" * 64)], [(0, "f" * 64)], [(0, "f" * 64), (1, "e" * 64)]]
)
def test_exact_single_snapshot_member_is_required(monkeypatch, members):
    value = descriptor()
    session, _, _ = persisted(monkeypatch, value)
    session.members = members
    with pytest.raises(RuntimeError, match="PERSISTED_PRICE_MEMBERS_INVALID"):
        fixture.retained(session, value, NOW)


def test_missing_variant_is_not_part_of_the_split_contract():
    value = descriptor()
    value["variant"] = "missing"
    with pytest.raises(RuntimeError, match="DESCRIPTOR_INVALID"):
        fixture.validate_descriptor(signed(value))


@pytest.mark.parametrize("variant", fixture.VARIANTS)
def test_seal_reads_without_changing_original_receipts_or_inputs(monkeypatch, variant):
    value = descriptor(variant)
    session, _, _ = persisted(monkeypatch, value)
    monkeypatch.setattr(
        accounts,
        "_summary",
        lambda row, _account, _now: previous.summary(
            value["chain"],
            row.role,
            value["chain"]["prepared_accounts"][row.role]["revision"],
        ),
    )
    before = deepcopy(value)
    assert fixture.seal_after_commit(session, value, NOW) is value
    assert value == before
    assert not any(isinstance(item, tuple) or item == "flush" for item in session.calls)


def settled_account(value, role):
    original = value["chain"]
    frame = fixture._frame(value)
    times = original["synthetic_times"]
    formal = fixture.chain._stamp(times["formal"])
    quantity, budget = ("300", "40000") if role == "strategy" else ("900", "100000")
    account = kernel.Account(
        original[f"{role}_account_id"], "CNY", Decimal("100000"), formal - timedelta(hours=3)
    )
    request = kernel.Request(
        original[f"{role}_order_id"],
        previous.hashed(901),
        frame.identity.id,
        "buy",
        Decimal(quantity),
        Decimal(budget),
        formal + timedelta(minutes=1),
        formal + timedelta(minutes=1),
        fixture.chain._stamp(times["submitted_at"]),
        Decimal("5000"),
        formal,
        formal + timedelta(minutes=1),
    )
    account = kernel.submit_order(account, request, frame.rules, frame.calendar)
    opening = kernel.OpenEvidence(
        "synthetic-original-opening",
        frame.identity.id,
        fixture.chain._stamp(times["opens_at"]),
        fixture.chain._stamp(times["execution_close"]),
        "tradable",
        Decimal("100"),
    )
    account = kernel.confirm_open(account, request.order_id, opening, NOW)
    event = fixture.chain.dividend_for(frame)
    receipt = replay.encode(
        {
            "id": previous.hashed(910),
            "input_hash": previous.hashed(911),
            "source_id": "synthetic-test-only",
            "available_at": NOW,
            "recorded_at": NOW,
            "finalized_at": event.available_at,
            "payment_confirmed_at": event.pay_at,
        }
    )
    for phase in ("record", "accrue", "pay"):
        account = corporate_actions.apply(
            account,
            {
                "action_key": event.action_id,
                "phase": phase,
                "terms_hash": original["action_terms_hash"],
                "action": original["action_terms"],
                "receipt": receipt,
            },
            NOW,
        )
    split = fixture.chain.split_for(frame)
    account = corporate_actions.apply(
        account,
        {
            "action_key": split.action_id,
            "phase": "split",
            "terms_hash": original["split_terms_hash"],
            "action": original["split_terms"],
            "receipt": {
                **receipt,
                "finalized_at": replay.encode(split.available_at),
                "payment_confirmed_at": None,
            },
        },
        NOW,
    )
    return account


@pytest.mark.parametrize("variant", fixture.VARIANTS)
@pytest.mark.parametrize("role", ["strategy", "benchmark"])
def test_independent_money_oracle_proves_priced_complete_and_missing_not_zero(variant, role):
    value = descriptor(variant)
    supplied, _ = fixture.frozen_inputs(value)
    account = settled_account(value, role)
    result = valuation.evaluate(
        account,
        instrument_id=value["chain"]["instrument_id"],
        revision=9 if role == "strategy" else 6,
        state_hash=replay.account_hash(account),
        binding_hash=value["chain"]["prepared_accounts"][role]["binding_hash"],
        last_fact_at=NOW,
        as_of=supplied.as_of,
        known_at=NOW,
        prices=supplied.prices,
        actions=supplied.actions,
    )
    cash, quantity, fees, market, equity = (
        ("70240", "600", "30", "30300", "100540")
        if role == "strategy"
        else ("50400", "1000", "50", "50500", "100900")
    )
    assert result["components"]["cash"] == cash and result["components"]["fees"] == fees
    assert result["positions"][0]["quantity"] == quantity
    assert result["components"]["receivables"] == result["components"]["payables"] == "0"
    if variant == "priced":
        assert result["status"] == "complete" and not result["reasons"]
        assert result["components"]["held_market_value"] == market
        assert result["components"]["equity"] == equity
        assert result["positions"][0]["unit_price"] == "50.5"
    else:
        assert result["status"] == "incomplete"
        assert [item["code"] for item in result["reasons"]] == ["PRICE_MISSING"]
        assert result["components"]["held_market_value"] is None
        assert result["components"]["equity"] is None
        assert result["positions"][0]["unit_price"] is None


def test_fixture_has_no_financial_execution_clock_patch_or_resource_entry_point():
    source = inspect.getsource(fixture)
    tree = ast.parse(source)
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert not imported & {"subprocess", "socket", "httpx", "psycopg", "laicai.worker"}
    called = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert not called & {
        "confirm_order",
        "confirm_open",
        "apply",
        "refresh",
        "Popen",
        "create_engine",
        "historical_clock",
    }
    assert "historical_clock" not in inspect.getsource(fixture.provide_inputs)
    assert '"load"' not in inspect.getsource(fixture.provide_inputs)
    assert "CREATE DATABASE" not in source and "DROP DATABASE" not in source


def test_corporate_receipts_and_ids_are_fixed_across_normal_restart_and_natural_recheck():
    from laicai.execution import corporate_service

    value, payloads, identifiers = descriptor(), [], []
    frame = fixture._frame(value)
    supplied, registry, finals = fixture.frozen_corporate_inputs(value)
    assert supplied.evidence.proof.recorded_at == SEALED
    assert supplied.evidence.proof.as_of == supplied.evidence.proof.available_at == SEALED
    assert finals[0].approved_at == SEALED
    assert (
        supplied.finalizations[0].payment_confirmed_at == fixture.chain.dividend_for(frame).pay_at
    )
    assert supplied.finalizations[1].payment_confirmed_at is None

    class Store:
        rows = {}
        flushes = 0

        def get(self, _kind, identifier):
            return self.rows.get(identifier)

        def add(self, item):
            self.rows[item.id] = item

        def flush(self):
            self.flushes += 1

    store = Store()
    for role in ("strategy", "benchmark"):
        row = SimpleNamespace(
            id=value["chain"][f"{role}_account_id"],
            instrument_id=frame.identity.id,
            currency="CNY",
            data_mode="fixture",
            created_at=fixture.chain._stamp(value["chain"]["synthetic_times"]["benchmark_at"]),
        )
        records = []
        for now in (NOW, NOW + timedelta(minutes=16)):
            accepted, payload = corporate_sources.validate(
                supplied,
                row=row,
                identity=frame.identity,
                now=now,
                registry=registry,
                finalization_approvals=finals,
            )
            receipt = corporate_service._store(store, row, accepted, payload)
            assert receipt.recorded_at == SEALED and receipt.available_at == SEALED
            assert receipt.input_hash == replay.digest(payload)
            assert receipt.id == replay.digest(
                {"account_id": row.id, "input_hash": receipt.input_hash}
            )
            records.append(receipt)
            payloads.append(payload)
        assert records[0] is records[1]
        identifiers.append(records[0].id)
    assert len(store.rows) == store.flushes == len(set(identifiers)) == 2
    assert all(item == payloads[0] for item in payloads)


@pytest.mark.parametrize(
    "change",
    [
        lambda v: v.pop("corporate"),
        lambda v: v["corporate"].update(extra=True),
        lambda v: v["corporate"]["supplied"]["evidence"]["proof"].update(
            recorded_at=replay.encode(NOW)
        ),
        lambda v: v["corporate"]["finalization_approvals"][0].update(
            approved_at=replay.encode(NOW)
        ),
        lambda v: v["corporate"]["supplied"]["finalizations"][1].update(
            payment_confirmed_at=replay.encode(NOW)
        ),
        lambda v: v["corporate"]["registry"]["approvals"].clear(),
    ],
)
def test_resigning_cannot_change_original_corporate_receipt_authority_or_times(change):
    value = descriptor()
    change(value)
    with pytest.raises(RuntimeError, match="CURRENT_PARTIAL_"):
        fixture.validate_descriptor(signed(value))


def test_same_terminal_manifest_installs_frozen_sources_on_product_target_without_relabel(
    monkeypatch,
):
    value = descriptor()
    original = deepcopy(value)
    target = previous.target_identity()
    session, frame, _ = persisted(monkeypatch, value)
    previous.target_session(session, target)
    context = fixture.provide_inputs(session, value, NOW, target_identity=target)
    with context:
        assert context.gen.gi_frame.f_locals["session"] is None
        session.closed = True
        assert (
            valuation_sources.PROVIDERS[frame.identity.id](None, None, NOW)
            == fixture.frozen_inputs(value)[0]
        )
        assert (
            corporate_sources.PROVIDERS[frame.identity.id](None, None, NOW)
            == fixture.frozen_corporate_inputs(value)[0]
        )
    assert value == original and value["database"] != target["database"]
