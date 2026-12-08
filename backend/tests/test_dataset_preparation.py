"""Offline converter-boundary doubles, not approved real-source or PG evidence."""

import copy
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from test_backtest_engine import make_input

from laicai.execution import kernel
from laicai.market.models import Instrument
from laicai.research.backtest.types import Coverage, input_to_dict
from laicai.research.backtests import baostock_review as review
from laicai.research.backtests import dataset_preparation as prep
from laicai.research.backtests import service
from laicai.research.backtests.dataset_preparation_schemas import (
    Candidate,
    Preparation,
    ReviewedRegistration,
)
from laicai.research.backtests.models import BacktestDataset
from laicai.research.strategies import service as strategies
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.schemas import StrategyConfig

NOW = datetime(2026, 10, 24, tzinfo=UTC)
RELEASE = "f166bc83-de8e-43d9-bddf-b702c0daaccc"
CONTEXT = "v1:" + "c" * 64 + ":none:7"


def dataset_input():
    """A three-session unit double; only real converter admission can prove full coverage."""
    spec = make_input(prices=("10", "10", "10"), manual=False)
    days = ((2026, 1, 5), (2026, 2, 2), (2026, 6, 30))
    sessions = tuple(
        kernel.Session(datetime(*day, 1, 30, tzinfo=UTC), datetime(*day, 7, tzinfo=UTC))
        for day in days
    )
    received = datetime(2026, 10, 11, 6, 36, 6, 952614, tzinfo=UTC)
    calendar = kernel.Calendar(
        sessions,
        datetime(2025, 12, 31, 16, tzinfo=UTC),
        datetime(2026, 6, 30, 16, tzinfo=UTC),
        datetime(2025, 12, 22, 16, tzinfo=UTC),
    )
    coverage = Coverage(
        True,
        datetime(2026, 2, 1, 16, tzinfo=UTC),
        datetime(2026, 6, 30, 16, tzinfo=UTC),
        review.EVIDENCE_HASH,
    )
    return replace(
        spec,
        dataset_id="pending-registration",
        data_mode="real",
        instrument_id="XSHG:510300",
        start_at=datetime(2026, 2, 2, 10, tzinfo=UTC),
        end_at=datetime(2026, 6, 30, 10, tzinfo=UTC),
        benchmark_budget=spec.initial_cash,
        availability_policy="assume_after_close",
        decision_delay_minutes=180,
        calendar=calendar,
        rules=prep.converter.reviewed_rules(),
        rules_coverage=coverage,
        corporate_action_coverage=coverage,
        bars=tuple(
            replace(bar, session_open=session.opens_at, captured_at=received, available_at=None)
            for bar, session in zip(spec.bars, sessions, strict=True)
        ),
    )


def release_record(*, instrument="XSHG:510300", delay=180):
    config = copy.deepcopy(strategies.templates()[0]["default_config"])
    config["instrument_ids"] = [instrument]
    config["timing"]["delay_minutes"] = delay
    config = StrategyConfig.model_validate(config).model_dump(mode="json")
    return SimpleNamespace(
        id=RELEASE,
        config=config,
        config_hash=strategies.digest(config),
        code_hash=service.CODE_HASH,
        published_at=NOW - timedelta(days=1),
    )


class Storage:
    def __init__(self):
        self.release = release_record()
        self.instrument = SimpleNamespace(capabilities={})
        self.datasets = {}
        self.events = []

    def get(self, kind, identifier, **options):
        self.events.append(("get", kind.__name__, identifier, options))
        if kind is StrategyRelease:
            return self.release if identifier == RELEASE else None
        if kind is Instrument:
            return self.instrument
        if kind is BacktestDataset:
            return self.datasets.get(identifier)
        raise AssertionError("Unexpected ORM read")

    def scalar(self, statement):
        self.events.append(("scalar", str(statement)))
        return SimpleNamespace(snapshot_id="c" * 64, sequence=7)

    def execute(self, statement):
        assert statement.is_insert and statement.table.name == "backtest_datasets"
        self.events.append(("insert",))
        values = {
            getattr(key, "key", key): copy.deepcopy(value.value)
            for key, value in statement._values.items()
        }
        self.datasets.setdefault(values["id"], BacktestDataset(**values))


@pytest.fixture
def prepared(monkeypatch):
    storage, spec, builds = Storage(), dataset_input(), []
    monkeypatch.setattr(prep, "utc_now", lambda: NOW)
    monkeypatch.setattr(service, "utc_now", lambda: NOW)
    monkeypatch.setattr(prep.history, "load_view", lambda *_args: SimpleNamespace(id=CONTEXT))

    def build(_session, context, *, check_capability):
        assert check_capability is False
        builds.append(context)
        return spec

    monkeypatch.setattr(prep.converter, "_build_input", build)
    return SimpleNamespace(session=storage, spec=spec, builds=builds)


def request_for(spec):
    return ReviewedRegistration.model_validate(
        {
            "release_id": RELEASE,
            "view_context_id": CONTEXT,
            "review_hash": review.EVIDENCE_HASH,
            "expected_dataset_id": service.dataset_content_id(spec, review.EVIDENCE),
        }
    )


def test_preview_is_summary_only_nonlocking_and_uses_current_review_false_as_export_only(prepared):
    before = copy.deepcopy(prepared.session.datasets)
    response = prep.preview(prepared.session, RELEASE)
    assert service.REAL_EXECUTION_APPROVALS[review.EVIDENCE_HASH] is False
    assert response["state"] == "ready" and response["reason_code"] is None
    assert (
        response["review_id"] == review.EVIDENCE["kind"]
        and response["review_hash"] == review.EVIDENCE_HASH
    )
    assert len(response) == 11 and len(response["candidate"]) == 13
    assert set(Candidate.model_fields) == set(response["candidate"])
    assert response["candidate"]["basis"]["bar_count"] == 3
    assert response["candidate"]["basis"]["unknown_publication_count"] == 3
    assert prepared.builds == [CONTEXT] and prepared.session.datasets == before
    assert not any(event[0] == "insert" for event in prepared.session.events)
    instrument_get = next(
        event for event in prepared.session.events if event[:2] == ("get", "Instrument")
    )
    assert instrument_get[3]["with_for_update"] is None
    assert "created_at" not in response["candidate"]
    assert not {"bars", "open", "close", "calendar", "evidence"} & set(response["candidate"])


def test_content_id_is_the_original_placeholder_algorithm_and_does_not_mutate_input(prepared):
    before = input_to_dict(prepared.spec)
    expected = service.digest(
        {"input": {**before, "dataset_id": "content-addressed"}, "evidence": review.EVIDENCE}
    )
    assert service.dataset_content_id(prepared.spec, review.EVIDENCE) == expected
    assert (
        service.dataset_content_id(
            replace(prepared.spec, dataset_id="another-placeholder"), review.EVIDENCE
        )
        == expected
    )
    assert input_to_dict(prepared.spec) == before


def test_no_input_has_no_candidate_context_id_or_fake_registration_clock(prepared, monkeypatch):
    monkeypatch.setattr(prep.history, "load_view", lambda *_args: None)
    value = prep.preview(prepared.session, RELEASE)
    assert value["state"] == "no_input" and value["reason_code"] == "SEALED_INPUT_REQUIRED"
    assert value["candidate"] is value["dataset_id"] is value["view_context_id"] is None
    assert value["review_hash"] == review.EVIDENCE_HASH and prepared.builds == []


@pytest.mark.parametrize(
    "code",
    [
        "SEALED_INPUT_MISMATCH",
        "TRADING_DAY_GAP",
        "CALENDAR_NOT_APPROVED",
        "REVIEWED_SOURCE_MISMATCH",
    ],
)
def test_bad_newest_seal_blocks_without_retrying_an_older_good_context(prepared, monkeypatch, code):
    calls = []

    def refused(_session, context, **_kw):
        calls.append(context)
        raise service.BacktestConflict(code, 422)

    monkeypatch.setattr(prep.converter, "_build_input", refused)
    result = prep.preview(prepared.session, RELEASE)
    assert result["state"] == "blocked" and result["reason_code"] == code
    assert result["candidate"] is result["dataset_id"] is None
    assert calls == [CONTEXT] and result["view_context_id"] == CONTEXT


def test_incompatible_original_30_minute_release_is_not_silently_changed(prepared):
    prepared.session.release = release_record(delay=30)
    original = copy.deepcopy(prepared.session.release.config)
    response = prep.preview(prepared.session, RELEASE)
    assert response["state"] == "blocked" and response["reason_code"] == "DATASET_TIMING_MISMATCH"
    assert response["candidate"]["decision_delay_minutes"] == 180
    assert prepared.session.release.config == original


@pytest.mark.parametrize("instrument", ["XSHG:600519", "TEST:BACKTEST", "XSHE:159915"])
def test_no_review_is_inferred_for_other_instruments(prepared, instrument):
    prepared.session.release = release_record(instrument=instrument)
    response = prep.preview(prepared.session, RELEASE)
    assert (
        response["state"] == "blocked"
        and response["reason_code"] == "DATASET_INSTRUMENT_UNSUPPORTED"
    )
    assert response["candidate"] is None and prepared.builds == []


def test_explicit_registration_and_lost_response_retry_preserve_original_time(
    prepared, monkeypatch
):
    body = request_for(prepared.spec)
    first = prep.register(prepared.session, body)
    saved = next(iter(prepared.session.datasets.values()))
    frozen = copy.deepcopy(saved.input)
    monkeypatch.setattr(service, "utc_now", lambda: NOW + timedelta(days=1))
    second = prep.register(prepared.session, body)
    assert first == second and len(prepared.session.datasets) == 1
    assert saved.created_at == NOW and saved.input == frozen
    assert len(second["dataset"]) == 14 and second["dataset"]["created_at"] == NOW.isoformat()
    assert second["dataset"]["id"] == body.expected_dataset_id
    assert second["dataset"]["derived_export_allowed"] is False
    assert any(
        event[:2] == ("get", "Instrument") and event[3]["with_for_update"] == {"read": True}
        for event in prepared.session.events
    )
    assert prep.preview(prepared.session, RELEASE)["state"] == "registered"


def test_registration_never_selects_new_latest_after_preview(prepared, monkeypatch):
    body = request_for(prepared.spec)
    monkeypatch.setattr(
        prep.history,
        "load_view",
        lambda *_args: pytest.fail("POST must use original explicit context"),
    )
    result = prep.register(prepared.session, body)
    assert result["view_context_id"] == CONTEXT
    assert all(context.split(":")[1] == "c" * 64 for context in prepared.builds)


def test_capability_revoked_after_preview_refuses_before_converter_or_insert(prepared):
    prep.preview(prepared.session, RELEASE)
    count = len(prepared.builds)
    prepared.session.instrument.capabilities = {"research": {"status": "disabled"}}
    with pytest.raises(service.BacktestConflict, match="RESEARCH_DISABLED"):
        prep.register(prepared.session, request_for(prepared.spec))
    assert len(prepared.builds) == count and prepared.session.datasets == {}


def test_withdrawn_review_membership_does_not_become_an_allowed_candidate(prepared, monkeypatch):
    monkeypatch.delitem(service.REAL_EXECUTION_APPROVALS, review.EVIDENCE_HASH)
    result = prep.preview(prepared.session, RELEASE)
    assert result["state"] == "blocked" and result["reason_code"] == "EXECUTION_DATA_NOT_APPROVED"
    assert prepared.builds == []
    with pytest.raises(service.BacktestConflict, match="EXECUTION_DATA_NOT_APPROVED"):
        prep.register(prepared.session, request_for(prepared.spec))
    assert prepared.session.datasets == {}


def test_changed_expected_content_id_is_not_replaced_or_registered(prepared):
    body = request_for(prepared.spec).model_copy(update={"expected_dataset_id": "d" * 64})
    with pytest.raises(service.BacktestConflict, match="DATASET_PREPARATION_CHANGED"):
        prep.register(prepared.session, body)
    assert prepared.session.datasets == {}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("label", "another label"),
        ("input", {}),
        ("evidence", {"kind": "different"}),
        ("derived_export_allowed", True),
        ("derived_export_allowed", 0),
        ("instrument_id", "XSHG:600519"),
        ("data_mode", "fixture"),
        ("created_at", NOW + timedelta(microseconds=1)),
        ("created_at", NOW.replace(tzinfo=None)),
        ("created_at", datetime(2026, 1, 1, tzinfo=UTC)),
    ],
)
def test_existing_row_corruption_is_not_overwritten_or_blessed(prepared, field, value):
    body = request_for(prepared.spec)
    prep.register(prepared.session, body)
    saved = prepared.session.datasets[body.expected_dataset_id]
    setattr(saved, field, value)
    with pytest.raises(service.BacktestConflict, match="DATASET_STORED_INVALID"):
        prep.register(prepared.session, body)
    assert getattr(saved, field) == value


@pytest.mark.parametrize("field", ["prices", "rules", "scope", "label", "evidence", "start_at"])
def test_http_registration_has_no_upload_or_recipe_override_fields(prepared, field):
    body = request_for(prepared.spec).model_dump()
    body[field] = "not accepted"
    with pytest.raises(ValidationError):
        ReviewedRegistration.model_validate(body)


@pytest.mark.parametrize(
    "context",
    [
        "",
        " " + CONTEXT,
        CONTEXT + " ",
        CONTEXT[:-1] + "07",
        "v1:" + "c" * 64 + ":none:9223372036854775808",
    ],
)
def test_context_is_original_canonical_and_bounded(prepared, context):
    body = request_for(prepared.spec).model_dump()
    body["view_context_id"] = context
    with pytest.raises(ValidationError):
        ReviewedRegistration.model_validate(body)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("candidate", "derived_export_allowed"), 0),
        (("candidate", "corporate_action_coverage", "complete"), 1),
        (("candidate", "decision_delay_minutes"), 30),
        (("candidate", "rules", "minimum_fee"), "0"),
        (("candidate", "basis", "unknown_publication_count"), 0),
        (("candidate", "basis", "captured_through"), "2027-01-01T00:00:00Z"),
    ],
)
def test_public_summary_cannot_expand_review_or_disguise_source_time(prepared, path, value):
    response = prep.preview(prepared.session, RELEASE)
    current = response
    for key in path[:-1]:
        current = current[key]
    current[path[-1]] = value
    with pytest.raises(ValidationError):
        Preparation.model_validate(response)


def test_read_has_one_rr_readonly_connection_and_no_autoflush(monkeypatch):
    events = []

    @contextmanager
    def context(label, item):
        events.append(label + "-enter")
        yield item
        events.append(label + "-exit")

    class Connection:
        def execution_options(self, **values):
            assert values == {"isolation_level": "REPEATABLE READ"}
            return context("connection", self)

        def begin(self):
            return context("transaction", self)

        def execute(self, statement):
            assert str(statement) == "SET TRANSACTION READ ONLY"
            events.append("readonly")

    class Engine:
        def connect(self):
            events.append("connect")
            return Connection()

    def session(_connection, *, autoflush):
        assert autoflush is False
        return context("session", SimpleNamespace(scalars=lambda _sql: ["0051_intraday_monitor"]))

    monkeypatch.setattr(prep, "Session", session)
    monkeypatch.setattr(prep, "preview", lambda _s, _r: {"returned_after_exit": True})
    assert prep.read(Engine(), RELEASE) == {"returned_after_exit": True}
    assert events == [
        "connect",
        "connection-enter",
        "transaction-enter",
        "readonly",
        "session-enter",
        "session-exit",
        "transaction-exit",
        "connection-exit",
    ]


def test_non_utc_database_release_timestamptz_is_the_same_original_instant(prepared):
    prepared.session.release.published_at = prepared.session.release.published_at.astimezone(
        timezone(timedelta(hours=8))
    )
    assert prep.preview(prepared.session, RELEASE)["state"] == "ready"


def test_non_utc_database_dataset_timestamptz_preserves_the_original_created_instant(prepared):
    body = request_for(prepared.spec)
    first = prep.register(prepared.session, body)
    original = prepared.session.datasets[body.expected_dataset_id]
    original.created_at = original.created_at.astimezone(timezone(timedelta(hours=8)))
    assert prep.register(prepared.session, body) == first
    assert prep.preview(prepared.session, RELEASE)["state"] == "registered"
    assert original.created_at.utcoffset() == timedelta(hours=8)


def test_python_equal_numeric_evidence_is_still_a_different_original_content_hash(prepared):
    body = request_for(prepared.spec)
    prep.register(prepared.session, body)
    original = prepared.session.datasets[body.expected_dataset_id]
    original.evidence = copy.deepcopy(original.evidence)
    original.evidence["rules"]["cutoff_minutes"] = 15.0
    assert original.evidence == review.EVIDENCE
    with pytest.raises(service.BacktestConflict, match="DATASET_STORED_INVALID"):
        prep.register(prepared.session, body)
