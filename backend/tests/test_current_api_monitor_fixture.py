"""Synthetic objects and mocked sessions only: no database or source access."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import current_api_monitor_fixture as fixture
import pytest
from sqlalchemy.engine import make_url

from laicai.market.models import Instrument
from laicai.platform.models import ResearchRun
from laicai.platform.research_jobs import WindowSpec
from laicai.platform.task_source_contract import validate_source_event
from laicai.platform.task_source_models import PlatformTaskSourceEvent

NOW = datetime(2026, 10, 21, 8, 0, 0, 123456, tzinfo=UTC)
TOKEN = "a" * 32
RUN = "11111111-1111-4111-8111-111111111111"
DATABASE = "laicai_test_process_" + "b" * 32
URL = make_url(f"postgresql+psycopg://laicai:PRIVATE@127.0.0.1:15432/{DATABASE}")


def moment(seconds=0):
    return NOW + timedelta(seconds=seconds)


def descriptor():
    spec = WindowSpec(
        instrument_id="TEST:API_MONITOR_" + TOKEN[:24],
        source_id="test-api-monitor-" + TOKEN,
        source_evidence_hash=fixture.hashlib.sha256(("source:" + TOKEN).encode()).hexdigest(),
        calendar_id="test-api-monitor-calendar-" + TOKEN,
        calendar_evidence_hash=fixture.hashlib.sha256(("calendar:" + TOKEN).encode()).hexdigest(),
        decision_date=(NOW - timedelta(minutes=10)).date(),
        session_close=NOW - timedelta(minutes=10),
        window_start=NOW - timedelta(minutes=5),
        window_end=NOW + timedelta(minutes=10),
        data_mode="fixture",
        kind="backfill",
        request_key="natural-monitor-" + TOKEN,
    )
    return {
        "contract": fixture.CONTRACT,
        "schema_revision": fixture.HEAD,
        "token": TOKEN,
        "instrument": {
            "id": spec.instrument_id,
            "symbol": TOKEN[:24],
            "venue": "TEST",
            "name": "合成API监测投递验收",
            "asset_type": "etf",
            "currency": "CNY",
            "timezone": "UTC",
            "verification_status": "fixture",
            "capabilities": {},
        },
        "spec": spec.model_dump(mode="json"),
    }


def run_row():
    spec = WindowSpec.model_validate(descriptor()["spec"])
    return ResearchRun(
        id=RUN,
        idempotency_key=spec.identity(),
        instrument_id=spec.instrument_id,
        source_id=spec.source_id,
        decision_date=spec.decision_date,
        kind=spec.kind,
        data_mode=spec.data_mode,
        request=spec.model_dump(mode="json"),
        window_start=spec.window_start,
        window_end=spec.window_end,
        created_at=moment(7),
        updated_at=moment(7),
        next_attempt_at=spec.window_start,
        lease_until=None,
        status="blocked",
        reason_code="PROVIDER_NOT_REGISTERED",
        attempt=0,
        attempt_token=None,
        observation_id=None,
        snapshot_id=None,
    )


def source_row():
    run = run_row()
    fields = (
        "id",
        "status",
        "attempt",
        "created_at",
        "updated_at",
        "next_attempt_at",
        "lease_until",
        "observation_id",
        "snapshot_id",
        "instrument_id",
        "data_mode",
        "kind",
        "decision_date",
        "window_start",
        "window_end",
    )
    after = {key: fixture.columns(run)[key] for key in fields}
    after.update(
        reason_code="SOURCE_NOT_VERIFIED",
        job_type="market_research",
        release_id=None,
        instance_revision=None,
    )
    return validate_source_event(
        {
            "id": 1,
            "contract": "platform-task-source/v1",
            "source_relation": "research_runs",
            "run_id": RUN,
            "captured_at": moment(8),
            "operation": "insert",
            "before": None,
            "after": after,
            "context": None,
        }
    )


class FakeSession:
    def __init__(self):
        self.instrument = Instrument(**descriptor()["instrument"])
        self.run = run_row()
        self.source = PlatformTaskSourceEvent(**source_row().model_dump(mode="json"))
        self.calls, self.commits, self.added = [], 0, []
        self.commit_error = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.calls.append("close")

    def get_bind(self):
        return SimpleNamespace(url=URL, engine=SimpleNamespace(url=URL))

    def get(self, model, key):
        assert model is Instrument and key == self.instrument.id
        return self.instrument

    def scalar(self, statement):
        self.calls.append(str(statement))
        return DATABASE if str(statement) == "SELECT current_database()" else self.run

    def scalars(self, statement):
        self.calls.append(str(statement))
        return SimpleNamespace(
            all=lambda: [fixture.HEAD] if "alembic_version" in str(statement) else [self.source]
        )

    def execute(self, statement):
        self.calls.append(str(statement))
        values = statement.compile().params
        assert values["status"] == "blocked" and values["reason_code"] == "PROVIDER_NOT_REGISTERED"
        assert values["attempt"] == 0
        return SimpleNamespace(scalar_one_or_none=lambda: RUN)

    def commit(self):
        self.commits += 1
        if self.commit_error:
            raise self.commit_error

    def add(self, row):
        self.added.append(row)

    def flush(self):
        self.calls.append("flush")


def test_descriptor_is_detached_and_deterministic():
    original = descriptor()
    result = fixture.validate_descriptor(original)
    assert result == original
    result["instrument"]["name"] = "changed"
    assert original["instrument"]["name"] != "changed"


@pytest.mark.parametrize(
    "path,value",
    [
        (("contract",), "other"),
        (("schema_revision",), "0034_stock_distribution_queries"),
        (("token",), True),
        (("token",), "A" * 32),
        (("token",), "a" * 31),
        (("instrument", "id"), "XSHG:600519"),
        (("instrument", "currency"), "USD"),
        (("instrument", "capabilities"), {"research": True}),
        (("spec", "kind"), "formal"),
        (("spec", "data_mode"), "real"),
        (("spec", "source_id"), "external"),
        (("spec", "source_evidence_hash"), "0" * 64),
        (("spec", "calendar_evidence_hash"), "0" * 64),
        (("spec", "request_key"), "scheduled"),
        (("spec", "window_start"), moment().isoformat()),
    ],
)
def test_descriptor_rejects_mutated_identity_or_spec(path, value):
    raw = descriptor()
    target = raw
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(fixture.FixtureRejected, match="FIXTURE_INVALID"):
        fixture.validate_descriptor(raw)


@pytest.mark.parametrize("value", [None, [], True, {}, {**descriptor(), "extra": "private"}])
def test_descriptor_is_closed(value):
    with pytest.raises(fixture.FixtureRejected):
        fixture.validate_descriptor(value)


@pytest.mark.parametrize(
    "value", [True, 1, NOW.replace(tzinfo=None), NOW.astimezone(timezone(timedelta(hours=8)))]
)
def test_clock_rejects_ambiguous_or_non_utc(value):
    with pytest.raises(fixture.FixtureRejected):
        fixture.clock(value)


def test_prepare_only_adds_one_test_catalog_row(monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(session, "get", lambda *_: None)
    result = fixture.prepare(session, token=TOKEN, now=NOW)
    assert result == descriptor()
    assert len(session.added) == 1 and type(session.added[0]) is Instrument
    assert session.calls[-1] == "flush" and session.commits == 0
    assert not any("research_runs" in call for call in session.calls)


def test_normal_create_run_has_empty_registry_and_never_queues(monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(fixture, "Session", lambda _: session)
    times = iter([moment(7), moment(9), moment(10)])
    monkeypatch.setattr(fixture, "utc_now", lambda: next(times))
    result = fixture.create_blocked(object(), descriptor(), first_confirmed_at=moment(6))
    assert result["first_confirmed_at"] == fixture.replay.encode(moment(6))
    assert result["create_started_at"] == fixture.replay.encode(moment(7))
    assert result["commit_confirmed_at"] == fixture.replay.encode(moment(10))
    assert result["run"]["attempt_token"] is None
    assert result["source"]["after"]["reason_code"] == "SOURCE_NOT_VERIFIED"
    assert session.commits == 1 and not session.added
    assert any("INSERT INTO research_runs" in call for call in session.calls)
    assert any("FOR UPDATE" in call for call in session.calls)


def test_unknown_commit_is_preserve_code_without_private_error(monkeypatch):
    session = FakeSession()
    session.commit_error = RuntimeError("postgresql://PRIVATE:secret@private/db")
    monkeypatch.setattr(fixture, "Session", lambda _: session)
    times = iter([moment(7), moment(9)])
    monkeypatch.setattr(fixture, "utc_now", lambda: next(times))
    with pytest.raises(fixture.FixtureRejected) as caught:
        fixture.create_blocked(object(), descriptor(), first_confirmed_at=moment(6))
    assert caught.value.code in fixture.PRESERVE_ERRORS
    assert "PRIVATE" not in str(caught.value) and session.commits == 1


@pytest.mark.parametrize("first", [moment(7), moment(8)])
def test_source_creation_requires_parent_http_confirmation_first(monkeypatch, first):
    monkeypatch.setattr(fixture, "utc_now", lambda: moment(7))
    monkeypatch.setattr(fixture, "Session", lambda _: pytest.fail("must not open session"))
    with pytest.raises(fixture.FixtureRejected, match="SOURCE_CREATION_FAILED"):
        fixture.create_blocked(object(), descriptor(), first_confirmed_at=first)


@pytest.mark.parametrize(
    "url",
    [
        str(URL.set(host="localhost")),
        str(URL.set(port=5432)),
        str(URL.set(database="laicai_local")),
        str(URL.set(username="postgres")),
        str(URL.set(query={"service": "private"})),
    ],
)
def test_database_guard_rejects_overrides(url):
    session = FakeSession()
    parsed = make_url(url)
    session.get_bind = lambda: SimpleNamespace(engine=SimpleNamespace(url=parsed))
    with pytest.raises(fixture.FixtureRejected, match="FIXTURE_DATABASE_INVALID"):
        fixture._guard(session)


def test_noqueue_is_an_active_tripwire():
    with pytest.raises(fixture.FixtureRejected, match="SOURCE_INVALID"):
        fixture.NoQueue().configure(connection=object())


def test_columns_preserve_date_not_datetime_and_all_fields():
    row = run_row()
    value = fixture.columns(row)
    assert value["decision_date"] == "2026-10-21"
    assert value["created_at"] == fixture.replay.encode(moment(7))
    assert set(value) == {column.name for column in ResearchRun.__table__.columns}
    assert deepcopy(value) == value
