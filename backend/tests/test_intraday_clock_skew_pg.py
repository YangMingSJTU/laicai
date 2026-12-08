"""Owned TEST database only; uses original target+marker fixture, no upstream IO."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_intraday_pg import env as env

from laicai.market import intraday_service as service
from laicai.market.intraday_contract import CreateRule, IntradayRejected, SourceBatch
from laicai.market.intraday_models import IntradayEvent, IntradayQuote, IntradayRule
from laicai.market.intraday_time import SKEW_CLOCK_POLICY, SKEW_POLICY


def sample(env, price, seconds, *, skew=60, version=2):
    received = env.now + timedelta(seconds=seconds)
    payload = {
        "contract": f"intraday-quotes/v{version}",
        "source_id": "test-skew-pg",
        "quotes": [
            {
                "instrument_id": env.instrument,
                "name": "合成时差持久化",
                "price": price,
                "previous_close": "9",
                "market_status": "trading",
                "quote_at": (received + timedelta(seconds=skew)).isoformat(),
            }
        ],
    }
    if version == 2:
        payload["clock_policy"] = SKEW_CLOCK_POLICY
    return service.ingest(
        env.engine, env.url, SourceBatch.model_validate(payload), received_at=received, now=received
    )


def command(env, seconds=1):
    return service.create_rule(
        env.engine,
        CreateRule(
            request_id=str(uuid4()),
            instrument_id=env.instrument,
            side="buy",
            direction="cross_above",
            threshold="10",
        ),
        settings=env.settings,
        now=env.now + timedelta(seconds=seconds),
    )


def own_alerts(env, result):
    return [x for x in result["alerts"] if x["instrument_id"] == env.instrument]


def test_future_sixty_persists_original_clocks_crosses_once_and_expires_from_receipt(env):
    assert sample(env, "9", 0)["quotes"] == 1
    command(env)
    assert sample(env, "9", 300)["alerts"] == 0
    assert sample(env, "11", 600)["alerts"] == 1
    at = env.now + timedelta(seconds=600)
    view = service.read_monitor(env.engine, env.settings, now=at)
    (event,) = own_alerts(env, view)
    assert view["contract"] == "intraday-monitor/v3" and event["active"] is True
    assert event["time_policy"] == SKEW_POLICY
    assert event["quote_at"] == (at + timedelta(seconds=60)).isoformat()
    assert event["triggered_at"] == at.isoformat()
    assert event["valid_until"] == (at + timedelta(seconds=180)).isoformat()
    with Session(env.engine) as session:
        quote = session.get(IntradayQuote, event["quote_id"])
        assert quote.clock_policy == SKEW_CLOCK_POLICY
        assert quote.received_at == at and quote.quote_at == at + timedelta(seconds=60)
        original = dict(session.get(IntradayEvent, event["id"]).payload)
    env.engine.dispose()
    assert sample(env, "11", 600)["quotes"] == 0
    assert sample(env, "11", 600)["alerts"] == 0
    at_expiry = service.read_monitor(env.engine, env.settings, now=at + timedelta(seconds=180))
    (expired,) = own_alerts(env, at_expiry)
    assert expired["active"] is False and expired["valid_until"] == event["valid_until"]
    with Session(env.engine) as session:
        assert session.get(IntradayEvent, event["id"]).payload == original


def test_database_enforces_policy_and_exact_microsecond_boundary(env):
    sample(env, "9", 0)
    with Session(env.engine) as session:
        row = session.scalar(
            select(IntradayQuote).where(IntradayQuote.instrument_id == env.instrument)
        )
        values = {
            key: getattr(row, key)
            for key in [
                "source_key",
                "source_id",
                "instrument_id",
                "quote_at",
                "received_at",
                "payload",
                "clock_policy",
            ]
        }
    for policy, seconds in [(None, 0.000001), (SKEW_CLOCK_POLICY, 60.000001), ("unknown", 0)]:
        with pytest.raises(DBAPIError):
            with Session(env.engine) as session, session.begin():
                session.add(
                    IntradayQuote(
                        id=uuid4().hex * 2,
                        **dict(
                            values,
                            clock_policy=policy,
                            quote_at=values["received_at"] + timedelta(seconds=seconds),
                        ),
                    )
                )
                session.flush()
    with pytest.raises(IntradayRejected, match="INTRADAY_SOURCE_CLOCK_INVALID"):
        sample(env, "11", 300, skew=60.000001)
    with pytest.raises(IntradayRejected, match="INTRADAY_SOURCE_CLOCK_INVALID"):
        sample(env, "11", 300, skew=0.000001, version=1)


def test_policy_upgrade_does_not_reseal_duplicate_old_facts(env):
    sample(env, "9", 0, skew=0, version=1)
    with Session(env.engine) as session:
        row = session.scalar(
            select(IntradayQuote).where(IntradayQuote.instrument_id == env.instrument)
        )
        frozen = (row.id, row.payload, row.quote_at, row.received_at, row.clock_policy)
    assert frozen[-1] is None
    assert sample(env, "9", 0, skew=0, version=2)["quotes"] == 0
    with Session(env.engine) as session:
        row = session.get(IntradayQuote, frozen[0])
        assert (row.id, row.payload, row.quote_at, row.received_at, row.clock_policy) == frozen
    result = service.read_monitor(env.engine, env.settings, now=env.now)
    assert result["instruments"][0]["clock_policy"] == "strict-source-clock/v1"


def test_abnormal_reference_is_saved_price_not_revived_current_or_candidate(env):
    sample(env, "9", 0)
    command(env)
    sample(env, "9", 300)
    sample(env, "11", 600)
    service.record_failure(
        env.engine,
        env.url,
        reason="INTRADAY_SOURCE_CLOCK_INVALID",
        now=env.now + timedelta(seconds=601),
    )
    result = service.read_monitor(env.engine, env.settings, now=env.now + timedelta(seconds=602))
    (item,) = result["instruments"]
    assert item["last_price"] is None and item["previous_close"] is None
    assert item["last_known_quote"]["price"] == "11"
    assert own_alerts(env, result)[0]["active"] is False
    with Session(env.engine) as session:
        assert all(row.last_quote_id is None for row in session.scalars(select(IntradayRule)).all())
    service.record_failure(
        env.engine, env.url, reason="INTRADAY_SOURCE_DENIED", now=env.now + timedelta(seconds=603)
    )
    assert (
        service.read_monitor(env.engine, env.settings, now=env.now + timedelta(seconds=604))[
            "instruments"
        ][0]["last_known_quote"]
        is None
    )


def test_source_ahead_before_rule_receipt_never_backfills_baseline(env):
    sample(env, "9", 0)
    command(env, 30)
    sample(env, "9", 0)  # original receipt0 precedes new rule30; sourceclock60 cannot authorize it
    assert sample(env, "11", 300)["alerts"] == 0
    assert not own_alerts(
        env, service.read_monitor(env.engine, env.settings, now=env.now + timedelta(seconds=301))
    )


def test_schema_constraints_exist_without_disabling_history_protection(env):
    with env.engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version"))
            == "0052_intraday_clock_skew"
        )
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal "
                    "AND tgname LIKE 'protect_intraday_%'"
                )
            )
            == 6
        )
