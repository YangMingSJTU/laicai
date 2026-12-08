"""Closed synthetic reader/HTTP checks; no database, source or child resources."""

import json
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Inexact, localcontext
from fractions import Fraction
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient
from market_summaries_test_support import no_external_resources as no_external_resources
from sqlalchemy import Select
from test_fund_cash_coverage import listing, report, row
from test_fund_cash_coverage import rows as policy_rows
from test_fund_cash_source_storage import rows as stored_rows
from test_market_coverage import real_case

from laicai.market import coverage, fund_cash_sources, routes
from laicai.market import fund_cash_yield_read as read
from laicai.market.fund_cash_source_contract import assemble
from laicai.market.models import CalendarSnapshot, DataSnapshot, Instrument, Observation
from laicai.market.providers.sse_fund_cash_collection import CollectionBundle, ListingFrame
from laicai.research.pipeline import (
    STRATEGY_CODE_HASH,
    STRATEGY_ID,
    BarInput,
    ObservationBatch,
    SourceEvidence,
    digest,
    prepare_batch,
    utc_string,
)

PATH = "/api/v1/instruments/XSHG:510300/cash-yield"
REGISTERED = datetime(2026, 10, 22, 6, 0, 1, tzinfo=UTC)


def source_batch(*, end=date(2026, 10, 21), unreviewed=False):
    """Four policy-compatible rows, synthetic reports and eight exact 100ns ticks."""
    newer = None
    if unreviewed:
        newer = policy_rows()[1] + [
            row("2026-10-20", "ZZZZ", "未知合成事项", "其他事项", "临时报告(基金)")
        ]
    index = listing(newer=newer, end=end)
    day = (end + timedelta(days=1)).isoformat()

    def stamp(tick):
        return f"{day}T06:00:00.{tick:07d}Z"

    rounds = []
    for pages, first_tick in ((index.round_one, 2), (index.round_two, 6)):
        frames = []
        for offset, page in enumerate(pages):
            payload = json.loads(page.raw_metadata)
            payload["result"] = [dict(item.raw_fields) for item in page.rows]
            payload["pageHelp"]["data"] = payload["result"]
            frames.append(
                ListingFrame(
                    raw_utf8=json.dumps(payload, ensure_ascii=False),
                    start=page.start,
                    end=page.end,
                    page=page.page,
                    received_at=stamp(first_tick + offset),
                )
            )
        rounds.append(tuple(frames))
    return assemble(
        CollectionBundle(
            round_one=rounds[0],
            round_two=rounds[1],
            reports=(report("annual", received_at=stamp(4)), report(received_at=stamp(5))),
            started_at=stamp(1),
            completed_at=stamp(8),
        )
    )


class ReaderSession:
    """Finite actual seal/source SELECT shapes, never a permissive SQL mock."""

    def __init__(self, case, batch):
        self.case = case
        self.autoflush = False
        self.depth = 0
        self.reads = []
        self.connection = None
        self.snapshot = None
        self.receipts = {}
        if batch is not None:
            self.snapshot, first = stored_rows(batch, recorded=REGISTERED)
            self.receipts[first.id] = first

    @property
    @contextmanager
    def no_autoflush(self):
        self.depth += 1
        try:
            yield
        finally:
            self.depth -= 1

    def _touch(self, kind, value):
        assert self.depth > 0 or self.autoflush is False
        if self.connection is not None:
            assert self.connection.active and self.connection.readonly and self.connection.fixed
        self.reads.append((kind, value))

    def get_bind(self):
        self._touch("bind", None)
        return SimpleNamespace(
            engine=SimpleNamespace(url=SimpleNamespace(database="laicai_test_cash_yield"))
        )

    def get(self, model, identifier):
        self._touch("get", (model, identifier))
        if model is Instrument:
            return self.case.registered if identifier == self.case.identity.id else None
        if model is DataSnapshot:
            return self.case.snapshot if identifier == self.case.snapshot.id else None
        if model is CalendarSnapshot:
            return self.case.stored if identifier == self.case.stored.id else None
        if model is Observation:
            return self.case.observation if identifier == self.case.observation.id else None
        if model is fund_cash_sources.Receipt:
            return self.receipts.get(identifier)
        if model is fund_cash_sources.Snapshot:
            return self.snapshot if self.snapshot and identifier == self.snapshot.id else None
        pytest.fail("UNEXPECTED_CASH_YIELD_GET")

    def scalar(self, query):
        sql = str(query)
        self._touch("scalar", sql)
        if sql == "SELECT current_database()":
            return "laicai_test_cash_yield"
        assert isinstance(query, Select) and "FOR UPDATE" not in sql
        description = query.column_descriptions[0]
        if description["entity"] is Observation:
            if description["name"] == "max":
                return self.case.observation.sequence
            if description["name"] == "id":
                return self.case.observation.id
            return self.case.observation
        if description["entity"] is fund_cash_sources.Receipt:
            params = query.compile().params
            if "ordinal_1" in params:
                return next(
                    (
                        item
                        for item in self.receipts.values()
                        if item.ordinal == params["ordinal_1"]
                    ),
                    None,
                )
            assert "ORDER BY fund_cash_source_receipts.ordinal DESC" in sql
            return max(self.receipts.values(), key=lambda item: item.ordinal, default=None)
        if description["entity"] is fund_cash_sources.Snapshot:
            return self.snapshot.id if self.snapshot is not None else None
        pytest.fail("UNEXPECTED_CASH_YIELD_SCALAR")

    def execute(self, query):
        self._touch("execute", str(query))
        assert isinstance(query, Select) and "snapshot_bars" in str(query)
        assert "FOR UPDATE" not in str(query)
        return list(enumerate(self.case.bars))

    def __getattr__(self, name):
        if name in {"add", "add_all", "delete", "merge", "flush", "commit", "begin"}:
            pytest.fail("CASH_YIELD_MUTATION_FORBIDDEN")
        raise AttributeError(name)


def example(*, missing=False, end=date(2026, 10, 21), unreviewed=False):
    case = real_case()
    case.registered = Instrument(**case.identity.model_dump(mode="json"))
    case.batch = None if missing else source_batch(end=end, unreviewed=unreviewed)
    case.session = ReaderSession(case, case.batch)
    return case


def project(case):
    return read.project(case.session, case.identity, case.view, checked_at=case.now)


def append_same_facts_receipt(case):
    payload = case.batch.bundle.model_dump(mode="json")

    def shift(stamp):
        whole = datetime.fromisoformat(stamp[:19]) + timedelta(seconds=10)
        return whole.isoformat() + stamp[19:]

    for key in ("started_at", "completed_at"):
        payload[key] = shift(payload[key])
    for key in ("round_one", "round_two"):
        for frame in payload[key]:
            frame["received_at"] = shift(frame["received_at"])
    for document in payload["reports"]:
        document["received_at"] = shift(document["received_at"])
    batch = assemble(CollectionBundle.model_validate_json(json.dumps(payload)))
    _, receipt = stored_rows(batch, ordinal=2, recorded=REGISTERED + timedelta(seconds=10))
    case.session.receipts[receipt.id] = receipt
    return batch, receipt


def reseal_quote(case, *, price_date=None, cutoff=None):
    """Rebuild all detached saved-price hashes via normal prepare_batch, no writer."""
    original = case.bars[-1]
    day = original.trading_date if price_date is None else price_date
    cutoff = case.snapshot.cutoff if cutoff is None else cutoff
    kind = case.observation.kind if price_date is None else "backfill"
    values = {key: getattr(original, key) for key in BarInput.model_fields}
    values.update(
        trading_date=day, completed_at=datetime(day.year, day.month, day.day, 9, 30, tzinfo=UTC)
    )
    batch = ObservationBatch(
        instrument_id=case.identity.id,
        data_mode="real",
        kind=kind,
        decision_date=day,
        cutoff=cutoff,
        source=SourceEvidence.model_validate(original.source_evidence),
        calendar=case.calendar,
        bars=(BarInput(**values),),
    )
    prepared = prepare_batch(batch)
    original.__dict__.update(batch.bars[0].model_dump())
    original.content_hash = prepared.bar_hashes[0]
    original.id = digest({"instrument": case.identity.id, "bar": original.content_hash})
    snapshot_hash = digest(
        {
            "bars": [original.id],
            "calendar": case.stored.id,
            "strategy": STRATEGY_ID,
            "strategy_code": STRATEGY_CODE_HASH,
            "decision_date": day.isoformat(),
        }
    )
    case.snapshot.input_hash = snapshot_hash
    case.snapshot.cutoff = cutoff
    case.snapshot.decision_date = day
    case.snapshot.id = digest({"input_hash": snapshot_hash, "cutoff": utc_string(cutoff)})
    case.observation.__dict__.update(
        snapshot_id=case.snapshot.id,
        input_hash=snapshot_hash,
        kind=kind,
        decision_date=day,
        observed_at=cutoff + timedelta(seconds=1),
        status=prepared.result.status,
        reason_code=prepared.result.reason_code,
        id=digest({"input_hash": snapshot_hash, "instrument": case.identity.id, "kind": kind}),
    )
    case.view = replace(case.view, id=f"v1:{case.snapshot.id}:none:1")


def test_actual_quote_seal_storage_replay_policy_and_math_share_the_same_price_anchor():
    case = example()
    payload = project(case)
    assert set(payload) == {
        "contract",
        "instrument_id",
        "data_mode",
        "status",
        "reason_code",
        "checked_at",
        "expires_at",
        "view_context",
        "price",
        "source",
        "result",
        "payment_status",
    }
    assert payload["contract"] == "fund-cash-yield/v1"
    assert payload["instrument_id"] == "XSHG:510300" and payload["data_mode"] == "real"
    assert payload["status"] == "ready" and payload["reason_code"] is None
    assert payload["payment_status"] == "unverified"
    assert payload["view_context"] == case.view.context()
    assert payload["price"] == {
        "bar_id": case.bars[-1].id,
        "date": "2026-10-21",
        "close": "101",
        "cutoff": "2026-10-21T10:00:00Z",
        "currency": "CNY",
        "basis": "unadjusted",
        "unit": "fund_unit",
    }
    assert datetime.fromisoformat(payload["checked_at"]) == case.now
    assert datetime.fromisoformat(payload["expires_at"]) == case.now + timedelta(seconds=60)
    result = payload["result"]
    assert result["cash_per_unit"] == {"numerator": "123", "denominator": "1000"}
    assert result["yield_ratio"] == {"numerator": "123", "denominator": "101000"}
    assert result["yield_percent"] == "0.121782"
    assert result["coverage_start"] == "2025-10-01"
    assert result["coverage_end"] == result["window_end_inclusive"] == "2026-10-21"
    assert result["window_start_exclusive"] == "2025-10-21"
    assert result["knowledge_cutoff"] == "2026-10-21T10:00:00Z"
    assert result["knowledge_rule"] == "earlier_quote_cutoff_or_price_day_end"
    assert [
        (event["included"], event["exclusion_reason"], event["cash_per_unit"])
        for event in result["events"]
    ] == [(False, "outside_window", "0.088"), (True, None, "0.123")]
    assert all(event["kind"] == "ordinary" for event in result["events"])
    assert all(
        "FOR UPDATE" not in value
        for kind, value in case.session.reads
        if kind in {"scalar", "execute"}
    )


def test_source_projection_preserves_all_receipt_digits_reports_and_exact_ranges():
    case = example()
    source = project(case)["source"]
    assert set(source) == {
        "snapshot_id",
        "receipt_id",
        "ordinal",
        "started_at",
        "completed_at",
        "recorded_at",
        "ranges",
        "row_count",
        "pages_per_round",
        "reports",
    }
    assert source["snapshot_id"] == case.batch.semantic_digest
    assert source["receipt_id"] == case.batch.receipt_digest and source["ordinal"] == "1"
    assert source["started_at"] == "2026-10-22T06:00:00.0000001Z"
    assert source["completed_at"] == "2026-10-22T06:00:00.0000008Z"
    assert datetime.fromisoformat(source["recorded_at"]) == REGISTERED
    assert source["ranges"] == [
        {"start": "2025-01-01", "end": "2025-12-31"},
        {"start": "2026-01-01", "end": "2026-10-21"},
    ]
    assert source["row_count"] == 4 and source["pages_per_round"] == 2
    assert [(item["kind"], item["year"], item["received_at"]) for item in source["reports"]] == [
        ("annual", 2025, "2026-10-22T06:00:00.0000004Z"),
        ("interim", 2026, "2026-10-22T06:00:00.0000005Z"),
    ]
    for item in source["reports"]:
        assert set(item) == {
            "kind",
            "year",
            "published_on",
            "document_url",
            "document_sha256",
            "document_size",
            "page_count",
            "received_at",
        }
    assert "raw_utf8" not in json.dumps(source) and "payload" not in json.dumps(source)


def test_next_day_collection_reseals_raw_quote_but_caps_knowledge_at_original_price_day():
    case = example()
    original_price_id = case.bars[-1].id
    reseal_quote(case, cutoff=datetime(2026, 10, 22, 1, tzinfo=UTC))
    value = project(case)
    assert value["status"] == "ready"
    assert value["price"]["date"] == "2026-10-21"
    assert value["price"]["bar_id"] == original_price_id
    assert value["price"]["cutoff"] == "2026-10-22T01:00:00Z"
    assert value["view_context"] == case.view.context()
    assert value["result"]["knowledge_cutoff"] == "2026-10-21T15:59:59.999999Z"
    assert value["result"]["knowledge_rule"] == "earlier_quote_cutoff_or_price_day_end"
    assert case.snapshot.cutoff == datetime(2026, 10, 22, 1, tzinfo=UTC)


def test_normally_sealed_historical_price_outside_reviewed_q4_returns_unknown():
    case = example()
    reseal_quote(case, price_date=date(2026, 9, 30))
    value = project(case)
    assert value["status"] == "unknown" and value["result"] is None
    assert value["reason_code"] == "PRICE_OUTSIDE_REVIEWED_PERIOD"
    assert value["price"]["date"] == "2026-09-30" and value["source"] is not None


@pytest.mark.parametrize(
    "missing,unreviewed,reason",
    [
        (True, False, "SOURCE_NOT_COLLECTED"),
        (False, True, "SOURCE_POLICY_UNVERIFIED"),
    ],
)
def test_absence_or_unreviewed_source_never_becomes_zero(missing, unreviewed, reason):
    value = project(example(missing=missing, unreviewed=unreviewed))
    assert value["status"] == "unknown" and value["reason_code"] == reason
    assert value["result"] is None and value["payment_status"] == "unverified"
    assert (value["source"] is None) is missing
    assert value["price"]["close"] == "101"


def test_full_source_coverage_behind_the_admitted_quote_is_not_zero_or_reanchored():
    case = example(end=date(2026, 10, 20))
    # Original registration belongs to this earlier collection, not its display check.
    earlier = REGISTERED - timedelta(days=1)
    case.session.snapshot.recorded_at = next(iter(case.session.receipts.values())).recorded_at = (
        earlier
    )
    value = project(case)
    assert value["status"] == "unknown"
    assert value["reason_code"] == "SOURCE_COVERAGE_BEHIND_PRICE"
    assert value["result"] is None and value["source"]["ranges"][-1]["end"] == "2026-10-20"


def test_bad_latest_storage_proof_is_not_swallowed_as_unknown_or_old_good_data():
    case = example()
    _, receipt = append_same_facts_receipt(case)
    receipt.payload["receipt_digest"] = "0" * 64
    with pytest.raises(fund_cash_sources.FundCashSourceStorageRejected):
        project(case)


def test_new_receipt_uses_its_own_bundle_without_rewriting_first_snapshot_evidence():
    case = example()
    original = deepcopy(case.session.snapshot.payload)
    batch, receipt = append_same_facts_receipt(case)
    value = project(case)
    assert batch.semantic_digest == case.batch.semantic_digest
    assert value["source"]["snapshot_id"] == case.session.snapshot.id
    assert value["source"]["receipt_id"] == receipt.id
    assert value["source"]["ordinal"] == "2"
    assert value["source"]["started_at"] == "2026-10-22T06:00:10.0000001Z"
    assert value["source"]["reports"][0]["received_at"] == "2026-10-22T06:00:10.0000004Z"
    assert datetime.fromisoformat(value["source"]["recorded_at"]) == receipt.recorded_at
    assert case.session.snapshot.payload == original
    assert case.session.snapshot.started_at == case.batch.bundle.started_at
    assert value["status"] == "ready"


def test_read_time_does_not_rebase_the_price_day_knowledge_or_old_fraction():
    case = example()
    first = project(case)
    case.now += timedelta(days=1)
    later = project(case)
    assert first["result"] == later["result"]
    assert first["source"] == later["source"]
    assert first["price"] == later["price"]
    assert first["checked_at"] != later["checked_at"]


def test_expiry_uses_the_same_calendar_completion_boundary_not_a_new_sixty_second_grant():
    case = example()
    case.now = datetime(2026, 10, 22, 9, 29, 59, 500000, tzinfo=UTC)
    value = project(case)
    assert datetime.fromisoformat(value["expires_at"]) == datetime(2026, 10, 22, 9, 30, tzinfo=UTC)


@pytest.mark.parametrize("bad", ["bar_hash", "membership", "calendar"])
def test_quote_must_pass_its_own_seal_before_a_ratio_can_be_published(bad):
    case = example()
    if bad == "bar_hash":
        case.bars[0].content_hash = "f" * 64
    elif bad == "membership":
        case.bars.clear()
    else:
        case.stored.sessions.pop()
    with pytest.raises(coverage.CoverageRejected):
        project(case)


@pytest.mark.parametrize(
    "value,expected",
    [
        (Fraction(0), "0.000000"),
        (Fraction(1, 200000001), "0.000000"),
        (Fraction(1, 200000000), "0.000001"),
        (Fraction(1999999, 200000000), "1.000000"),
        (Fraction(123, 101000), "0.121782"),
    ],
)
def test_percentage_is_exact_six_place_half_up_without_decimal_context(value, expected):
    with localcontext() as context:
        context.prec = 2
        context.traps[Inexact] = True
        assert read.percent(value) == expected


def test_negative_percentage_is_not_rendered_as_a_public_cash_distribution_rate():
    with pytest.raises(read.FundCashYieldReadRejected):
        read.percent(Fraction(-1))


def test_global_decimal_context_cannot_change_positive_reader_results():
    case = example()
    expected = project(case)
    with localcontext() as context:
        context.prec = 2
        context.traps[Inexact] = True
        assert project(case) == expected


def test_fixture_prices_never_mix_with_real_cash_evidence():
    case = example()
    case.snapshot.data_mode = "fixture"
    with pytest.raises(read.FundCashYieldReadRejected) as rejected:
        project(case)
    assert rejected.value.status == 403
    assert not case.session.reads


@pytest.fixture
def http(monkeypatch):
    """Use the real history_session, load_view and public_view with finite IO doubles."""
    case, events = example(), []

    class Connection:
        active = readonly = fixed = False

        def execution_options(self, **options):
            assert options == {"isolation_level": "REPEATABLE READ"}
            events.append("RR")
            return self

        def __enter__(self):
            assert not self.active
            self.readonly = self.fixed = False
            events.append("connection")
            return self

        def __exit__(self, *_):
            assert not self.active
            events.append("connection-exit")

        @contextmanager
        def begin(self):
            self.active = True
            events.append("begin")
            try:
                yield
            finally:
                self.active = False
                events.append("transaction-exit")

        def execute(self, query):
            assert self.active
            sql = str(query)
            if sql == "SET TRANSACTION READ ONLY":
                assert not self.readonly
                self.readonly = True
                events.append("RO")
            else:
                assert sql == "SELECT 1" and self.readonly and not self.fixed
                self.fixed = True
                events.append("snapshot-fixed")

    connection = Connection()
    case.session.connection = connection

    class OwnedSession:
        def __enter__(self):
            events.append("session")
            return case.session

        def __exit__(self, *_):
            assert case.session.depth == 0
            events.append("session-exit")

    def session_factory(bind, *, autoflush):
        assert bind is connection and autoflush is False
        assert connection.active and connection.readonly and connection.fixed
        return OwnedSession()

    def clock():
        assert connection.active and connection.readonly and connection.fixed
        events.append("clock")
        return case.now

    engine = SimpleNamespace(connect=Mock(return_value=connection))
    factory = Mock(return_value=engine)
    monkeypatch.setattr(routes, "Session", session_factory)
    monkeypatch.setattr(read, "utc_now", clock)
    app = FastAPI()

    @app.get("/api/v1/instruments/{instrument_id}/cash-yield")
    def endpoint(instrument_id: str, request: Request, response: Response):
        return read.cash_yield_response(request, response, instrument_id, engine_factory=factory)

    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client, case=case, events=events, engine=engine, factory=factory
        )


def get(http, query=None, *, path=PATH):
    return http.client.get(
        path, params={"view_context": http.case.view.id} if query is None else query
    )


def test_http_real_reader_owns_one_established_rr_readonly_snapshot_and_one_clock(http):
    response = get(http)
    assert response.status_code == 200 and response.json()["status"] == "ready"
    assert response.headers["cache-control"] == "no-store"
    assert http.events == [
        "RR",
        "connection",
        "begin",
        "RO",
        "snapshot-fixed",
        "session",
        "clock",
        "session-exit",
        "transaction-exit",
        "connection-exit",
    ]
    http.engine.connect.assert_called_once_with()
    http.factory.assert_called_once()
    assert response.json()["view_context"] == http.case.view.context()


@pytest.mark.parametrize(
    "query",
    [
        [],
        [("view_context", "")],
        [("view_context", " ")],
        [("view_context", "x" * 257)],
        [("view_context", "非ASCII")],
        [("view_context", " leading")],
        [("view_context", "trailing ")],
        [("view_context", "a"), ("view_context", "a")],
        [("view_context", "a"), ("scope", "real")],
        [("snapshot_id", "a" * 64)],
    ],
)
def test_http_bad_or_duplicate_query_never_acquires_a_database(http, query):
    response = get(http, query)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_CASH_YIELD_QUERY"
    assert response.headers["cache-control"] == "no-store"
    http.factory.assert_not_called()
    http.engine.connect.assert_not_called()
    assert http.events == []


@pytest.mark.parametrize("context", ["bad", "v1:" + "0" * 64 + ":none:1"])
def test_http_wrong_explicit_context_is_409_and_never_falls_back_to_latest(http, context):
    response = get(http, {"view_context": context})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "VIEW_CONTEXT_MISMATCH"
    assert response.headers["cache-control"] == "no-store"
    assert "clock" not in http.events
    assert http.events[-3:] == ["session-exit", "transaction-exit", "connection-exit"]
    assert not any(
        "ORDER BY fund_cash_source_receipts.ordinal" in value
        for kind, value in http.case.session.reads
        if kind == "scalar"
    )


@pytest.mark.parametrize("instrument", ["XSHG:600519", "XSHG:510500", "unknown"])
def test_http_only_reviewed_510300_is_admitted(http, instrument):
    response = get(http, path=f"/api/v1/instruments/{instrument}/cash-yield")
    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"
    http.factory.assert_not_called()


@pytest.mark.parametrize("bad", ["disabled", "fixture", "source", "quote"])
def test_http_withdrawal_fixture_or_bad_head_is_static_and_never_returns_old_values(http, bad):
    if bad == "disabled":
        http.case.registered.capabilities["profile"]["status"] = "disabled"
    elif bad == "fixture":
        http.case.snapshot.data_mode = "fixture"
    elif bad == "source":
        _, receipt = append_same_facts_receipt(http.case)
        receipt.payload["receipt_digest"] = "PRIVATE-SOURCE-CANARY"
    else:
        http.case.bars[0].content_hash = "PRIVATE-QUOTE-CANARY"
    response = get(http)
    expected_status = 403 if bad in {"disabled", "fixture"} else 503
    assert response.status_code == expected_status
    expected_code = {
        "disabled": "FUND_CASH_YIELD_DISABLED",
        "fixture": "FUND_CASH_YIELD_REAL_PRICE_REQUIRED",
    }.get(bad, "FUND_CASH_YIELD_UNAVAILABLE")
    assert response.json()["detail"]["code"] == expected_code
    assert response.headers["cache-control"] == "no-store"
    assert set(response.json()) == {"detail"}
    assert "PRIVATE" not in response.text
    assert http.events[-3:] == ["session-exit", "transaction-exit", "connection-exit"]


def test_http_missing_source_remains_unknown_not_a_zero_rate(http):
    http.case.session.receipts.clear()
    http.case.session.snapshot = None
    response = get(http)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    value = response.json()
    assert value["status"] == "unknown" and value["reason_code"] == "SOURCE_NOT_COLLECTED"
    assert value["result"] is value["source"] is None


@pytest.mark.parametrize("error", [None, RuntimeError("PRIVATE-DATABASE-CANARY")])
def test_http_absent_or_failed_database_is_not_a_configured_fallback(http, error):
    if error is None:
        http.factory.return_value = None
    else:
        http.factory.side_effect = error
    response = get(http)
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["detail"]["code"] == "FUND_CASH_YIELD_UNAVAILABLE"
    assert "PRIVATE" not in response.text
    http.engine.connect.assert_not_called()


def test_normal_application_registers_only_the_public_get_without_starting_lifespan():
    from laicai.main import create_app
    from laicai.platform.config import Settings

    app = create_app(Settings(database_url=None, static_dir=None, incident_monitor_enabled=False))
    path = "/api/v1/instruments/{instrument_id}/cash-yield"
    assert set(app.openapi()["paths"][path]) == {"get"}
    assert app.state.engine is None
