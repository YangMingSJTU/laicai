"""Offline parser/ownership regressions; synthetic values never prove real admission."""

import copy
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
import reviewed_dataset_originals as source
from sqlalchemy.engine import make_url

from laicai.market.models import Instrument
from laicai.research import pipeline


def copy_fixture():
    """Only COPY syntax, deliberately not an approved real market fixture."""
    chunks = []
    for name, columns in source.COLUMNS.items():
        rendered = ", ".join('"position"' if item == "position" else item for item in columns)
        chunks.extend(
            (
                f"COPY public.{name} ({rendered}) FROM stdin;",
                "\t".join(["parser-only"] * len(columns)),
                r"\.",
            )
        )
    return ("\n".join(chunks) + "\n").encode()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (r"\N", None),
        ("中文", "中文"),
        (r"a\tb\nc", "a\tb\nc"),
        (r"back\\slash", "back\\slash"),
        (r"\101\x42", "AB"),
        (r"\303\251", "é"),
        (r"\xe4\xb8\xad", "中"),
    ],
)
def test_copy_decoding_preserves_utf8_and_postgres_byte_escapes(value, expected):
    assert source.copy_value(value) == expected


@pytest.mark.parametrize(
    "value", ["unfinished\\", r"\q", r"\x", r"\777", r"\000", "nul\x00", r"\xff"]
)
def test_malformed_copy_escape_rejects(value):
    with pytest.raises((source.OriginalsRejected, UnicodeError)):
        source.copy_value(value)


def test_only_allowlisted_fixed_copy_blocks_are_decoded_without_sql_execution():
    body = copy_fixture()
    result = source.decode_copies(body)
    assert set(result) == set(source.COLUMNS)
    assert result["snapshot_bars"]["columns"] == list(source.COLUMNS["snapshot_bars"])
    assert result["instruments"]["rows"][0].startswith("parser-only\t")


@pytest.mark.parametrize(
    "kind",
    [
        "sql",
        "foreign_copy",
        "duplicate",
        "missing",
        "columns",
        "quote",
        "arity",
        "unterminated",
        "nul",
        "utf8",
        "oversize",
    ],
)
def test_foreign_sql_malformed_block_or_undecodable_body_rejects(kind):
    body = copy_fixture()
    if kind == "sql":
        body += b"DROP TABLE observations;\n"
    elif kind == "foreign_copy":
        body += b"COPY public.backtest_datasets (id) FROM stdin;\nprivate\n\\.\n"
    elif kind == "duplicate":
        body += body
    elif kind == "missing":
        body = body[: body.index(b"COPY public.observations")]
    elif kind == "columns":
        body = body.replace(b"(id, symbol", b"(foreign, symbol", 1)
    elif kind == "quote":
        body = body.replace(b'"position"', b'position"', 1)
    elif kind == "arity":
        body = body.replace(b"parser-only\t", b"", 1)
    elif kind == "unterminated":
        body = body[:-3]
    elif kind == "nul":
        body += b"\x00"
    elif kind == "utf8":
        body += b"\xff"
    else:
        body = b"x" * (source.CAP + 1)
    with pytest.raises((source.OriginalsRejected, UnicodeError)):
        source.decode_copies(body)


@pytest.mark.parametrize("value", ['{"a":1,"a":2}', '{"a":1.1}', '{"a":NaN}', '{"a":Infinity}'])
def test_original_json_disallows_duplicate_nonfinite_and_float_payloads(value):
    with pytest.raises(source.OriginalsRejected):
        source.strict_json(value)


def test_parser_fixture_cannot_be_promoted_to_real_approved_archive_data():
    with pytest.raises(source.OriginalsRejected):
        source.admitted_batch(copy_fixture())


@pytest.fixture
def synthetic_batch():
    """A TEST identity for isolated shallow-model/dispatch tests only."""
    stamp = datetime(2026, 1, 6, tzinfo=UTC)
    return pipeline.ObservationBatch(
        instrument_id="TEST:ORIGINALS_PARSER_ONLY",
        data_mode="fixture",
        decision_date=date(2026, 1, 5),
        cutoff=stamp,
        kind="backfill",
        source=pipeline.SourceEvidence(
            source_id="test-parser",
            evidence_hash="a" * 64,
            reviewed_at=stamp,
            covered_start=date(2026, 1, 5),
            covered_end=date(2026, 1, 6),
            normalization_version="test-parser/v1",
            currency="CNY",
            evidence_refs=("TEST:parser",),
        ),
        calendar=pipeline.CalendarInput(
            calendar_id="test-parser",
            evidence_hash="b" * 64,
            venue="TEST",
            timezone="UTC",
            covered_start=date(2026, 1, 5),
            covered_end=date(2026, 1, 6),
            as_of=stamp,
            sessions=(pipeline.CalendarSession(trading_date=date(2026, 1, 5), close_at=stamp),),
            evidence_refs=("TEST:parser",),
        ),
        bars=(
            pipeline.BarInput(
                trading_date=date(2026, 1, 5),
                open=Decimal("1"),
                high=Decimal("1"),
                low=Decimal("1"),
                close=Decimal("1"),
                volume=Decimal("0"),
                turnover=Decimal("0"),
                completed_at=stamp,
                received_at=stamp,
                raw_hash="c" * 64,
            ),
        ),
    )


@pytest.mark.parametrize(
    "kind", ["outer_hash", "outer_size", "extra", "nested_extra", "changed_clock", "changed_kind"]
)
def test_shallow_frozen_or_outer_receipt_changes_are_revalidated(
    monkeypatch, synthetic_batch, kind
):
    original = source.Originals(
        source.ARCHIVE_BYTES, source.ARCHIVE_SHA256, b"parser-only", synthetic_batch
    )
    monkeypatch.setattr(source, "admitted_batch", lambda _body: (synthetic_batch, {}))
    assert source.validate_originals(original).batch is synthetic_batch
    changed = copy.deepcopy(original)
    if kind == "outer_hash":
        object.__setattr__(changed, "archive_sha256", "0" * 64)
    elif kind == "outer_size":
        object.__setattr__(changed, "archive_bytes", source.ARCHIVE_BYTES + 1)
    elif kind == "extra":
        object.__setattr__(changed, "batch", synthetic_batch.model_copy(update={"private": True}))
    elif kind == "nested_extra":
        object.__setattr__(
            changed,
            "batch",
            synthetic_batch.model_copy(
                update={"source": synthetic_batch.source.model_copy(update={"private": True})}
            ),
        )
    elif kind == "changed_clock":
        object.__setattr__(
            changed,
            "batch",
            synthetic_batch.model_copy(update={"cutoff": datetime(2026, 2, 1, tzinfo=UTC)}),
        )
    else:
        object.__setattr__(
            changed, "batch", synthetic_batch.model_copy(update={"kind": "initialization"})
        )
    with pytest.raises(source.OriginalsRejected):
        source.validate_originals(changed)


@pytest.fixture
def archive_boundary(tmp_path, monkeypatch, synthetic_batch):
    root = tmp_path.resolve()
    monkeypatch.setattr(source, "ROOT", root)
    archive = root / source.ARCHIVE
    archive.parent.mkdir()
    archive.write_bytes(b"fake-archive-boundary-only")
    monkeypatch.setattr(source, "ARCHIVE_BYTES", archive.stat().st_size)
    monkeypatch.setattr(source, "ARCHIVE_SHA256", source.sha(archive.read_bytes()))
    monkeypatch.setattr(source, "admitted_batch", lambda _body: (synthetic_batch, {}))
    return root, archive


def test_archive_decoder_command_is_file_only_and_never_connects(archive_boundary, monkeypatch):
    root, archive = archive_boundary
    seen = []

    def decoder(arguments, **options):
        seen.append((arguments, options))
        return SimpleNamespace(returncode=0, stdout=b"fake-decoder-only", stderr=b"")

    monkeypatch.setattr(source.subprocess, "run", decoder)
    result = source.load_originals(root)
    arguments, options = seen[0]
    assert arguments[-1] == str(archive)
    assert arguments[1:6] == ["--data-only", "--no-owner", "--no-privileges", "--file=-", "--table"]
    assert arguments[6:-1:2] == list(source.COLUMNS)
    assert not any(item in arguments for item in ("-d", "--dbname", "--clean", "--create"))
    assert options == {"capture_output": True, "timeout": 15, "check": False}
    assert result.copy_stdout == b"fake-decoder-only"


def test_wrong_archive_bytes_reject_before_spawning_decoder(archive_boundary, monkeypatch):
    root, archive = archive_boundary
    archive.write_bytes(b"x" * archive.stat().st_size)
    monkeypatch.setattr(source.subprocess, "run", lambda *_a, **_k: pytest.fail("decoder spawned"))
    with pytest.raises(source.OriginalsRejected):
        source.load_originals(root)


def test_archive_changed_while_decoder_reads_cannot_be_admitted(archive_boundary, monkeypatch):
    root, archive = archive_boundary

    def changed(*_args, **_options):
        archive.write_bytes(b"x" * archive.stat().st_size)
        return SimpleNamespace(returncode=0, stdout=b"fake-decoder-only", stderr=b"")

    monkeypatch.setattr(source.subprocess, "run", changed)
    with pytest.raises(source.OriginalsRejected):
        source.load_originals(root)


@pytest.mark.parametrize("kind", ["nonzero", "stderr"])
def test_decoder_failure_is_not_treated_as_source_evidence(archive_boundary, monkeypatch, kind):
    root, _archive = archive_boundary
    monkeypatch.setattr(
        source.subprocess,
        "run",
        lambda *_a, **_k: SimpleNamespace(
            returncode=1 if kind == "nonzero" else 0,
            stdout=b"fake-decoder-only",
            stderr=b"private-decoder-error" if kind == "stderr" else b"",
        ),
    )
    with pytest.raises(source.OriginalsRejected, match="^REVIEWED_DATASET_ORIGINALS_INVALID$"):
        source.load_originals(root)


@pytest.mark.parametrize(
    "kind", ["not_owned", "gate", "host", "port", "daily_name", "marker", "settings"]
)
def test_replay_requires_owned_test_target_before_any_session(monkeypatch, synthetic_batch, kind):
    original = source.Originals(
        source.ARCHIVE_BYTES, source.ARCHIVE_SHA256, b"fake", synthetic_batch
    )
    monkeypatch.setattr(source, "validate_originals", lambda value: value)
    owned = SimpleNamespace(
        outcome_unconfirmed=True,
        engine=SimpleNamespace(
            url=make_url("postgresql+psycopg://laicai:secret@127.0.0.1:15432/laicai_test_owned")
        ),
        identity=dict(
            zip(
                source.IDENTITY,
                (
                    "laicai_test_owned",
                    123,
                    "laicai",
                    10,
                    "laicai-process-smoke-owner:" + "a" * 32,
                    "123",
                ),
                strict=True,
            )
        ),
    )
    owned.settings = SimpleNamespace(
        **dict.fromkeys(source.GATES, False),
        require_database_url=lambda: owned.engine.url.render_as_string(hide_password=False),
    )
    if kind == "not_owned":
        owned.outcome_unconfirmed = False
    elif kind == "gate":
        owned.settings.market_collection_enabled = True
    elif kind == "host":
        owned.engine.url = owned.engine.url.set(host="remote.invalid")
    elif kind == "port":
        owned.engine.url = owned.engine.url.set(port=5432)
    elif kind == "daily_name":
        owned.engine.url = owned.engine.url.set(database="laicai_daily")
        owned.identity["database"] = "laicai_daily"
    elif kind == "marker":
        owned.identity["marker"] = "retained-daily"
    else:
        owned.settings.require_database_url = lambda: "postgresql+psycopg://unused"
    monkeypatch.setattr(source, "Session", lambda *_a, **_k: pytest.fail("SQL session opened"))
    with pytest.raises(source.OriginalsRejected):
        source.seed_original_market(owned, original)


@pytest.fixture
def fake_owned_dispatch(monkeypatch, synthetic_batch):
    """Fake SQL/producer control only; never an accepted real source or PG run."""
    original = source.Originals(
        source.ARCHIVE_BYTES, source.ARCHIVE_SHA256, b"fake", synthetic_batch
    )
    expected = dict(
        zip(
            source.IDENTITY,
            (
                "laicai_test_owned",
                123,
                "laicai",
                10,
                "laicai-process-smoke-owner:" + "a" * 32,
                "123",
            ),
            strict=True,
        )
    )
    original_instrument = {
        "id": synthetic_batch.instrument_id,
        "symbol": "PARSER_ONLY",
        "venue": "TEST",
        "asset_type": "etf",
        "currency": "CNY",
        "timezone": "UTC",
        "verification_status": "verified",
        "name": "TEST parser dispatch",
        "capabilities": {"research": {"status": "available"}, "simulation": {"status": "disabled"}},
    }
    candidate = Instrument(
        **{
            **original_instrument,
            "verification_status": "unverified",
            "name": "TEST candidate",
            "capabilities": {
                "research": {"status": "not_connected"},
                "simulation": {"status": "disabled"},
            },
        }
    )
    state = SimpleNamespace(
        actual=tuple(expected.values()),
        head=source.HEAD,
        nonempty=None,
        sequence=(1, False),
        candidate=candidate,
        calls=[],
        created=None,
        close_failure=False,
    )
    owned = SimpleNamespace(
        outcome_unconfirmed=True,
        engine=SimpleNamespace(
            url=make_url("postgresql+psycopg://laicai:secret@127.0.0.1:15432/laicai_test_owned")
        ),
        identity=expected,
    )
    owned.settings = SimpleNamespace(
        **dict.fromkeys(source.GATES, False),
        require_database_url=lambda: owned.engine.url.render_as_string(hide_password=False),
    )

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            if state.close_failure:
                raise RuntimeError("fake-close-unconfirmed")

        def begin(self):
            return self

        def execute(self, statement):
            sql = str(statement)
            state.calls.append(sql)
            row = (
                state.actual
                if "current_database()" in sql
                else ("127.0.0.1", 15432)
                if "inet_server_addr" in sql
                else state.sequence
            )
            return SimpleNamespace(one=lambda: row)

        def scalars(self, _statement):
            return SimpleNamespace(all=lambda: [state.head])

        def scalar(self, statement):
            sql = str(statement)
            if sql.startswith("SELECT count(*)"):
                return int(state.nonempty is not None and state.nonempty in sql)
            return candidate

        def flush(self):
            state.calls.append("flush")

        def get(self, model, _identifier):
            assert model is source.Observation
            return state.created

    def publish(_session, prepared, **options):
        assert prepared == ("prepared", synthetic_batch)
        state.calls.append({"publish": options})
        state.created = SimpleNamespace(
            kind="backfill",
            sequence=1,
            observed_at=options["observed_at"],
            id="new-observation",
            run_id=options["run_id"],
        )
        return SimpleNamespace(
            snapshot_id=source.SNAPSHOT_ID,
            kind="backfill",
            reused=False,
            observation_id="new-observation",
        )

    monkeypatch.setattr(source, "validate_originals", lambda value: value)
    monkeypatch.setattr(
        source,
        "admitted_batch",
        lambda _value: (synthetic_batch, copy.deepcopy(original_instrument)),
    )
    monkeypatch.setattr(source, "Session", lambda _engine: FakeSession())
    monkeypatch.setattr(source.pipeline, "prepare_batch", lambda batch: ("prepared", batch))
    monkeypatch.setattr(source.pipeline, "commit_observation", publish)
    return owned, original, state


def test_fake_dispatch_uses_current_time_new_run_and_normal_backfill_writer(fake_owned_dispatch):
    owned, original, state = fake_owned_dispatch
    before = datetime.now(UTC)
    result = source.seed_original_market(owned, original)
    assert before <= datetime.fromisoformat(result["new_observed_at"]) <= datetime.now(UTC)
    assert result["kind"] == "backfill" and result["new_observation_id"] == "new-observation"
    assert result["original_observation_id"] == source.OBSERVATION_ID
    assert result["view_context_id"] == f"v1:{source.SNAPSHOT_ID}:none:1"
    assert result["new_run_id"] == state.created.run_id and owned.outcome_unconfirmed is True
    assert state.candidate.verification_status == "verified"
    assert state.candidate.capabilities["simulation"]["status"] == "disabled"


@pytest.mark.parametrize(
    "kind", ["identity", "head", "nonempty", "sequence", "withdrawn", "verified_changed"]
)
def test_fake_target_admission_rejects_before_publication(fake_owned_dispatch, kind):
    owned, original, state = fake_owned_dispatch
    if kind == "identity":
        state.actual = ("laicai_test_foreign", *state.actual[1:])
    elif kind == "head":
        state.head = "0026_strategy_observations"
    elif kind == "nonempty":
        state.nonempty = "bar_revisions"
    elif kind == "sequence":
        state.sequence = (1, True)
    elif kind == "withdrawn":
        state.candidate.capabilities["research"] = {"status": "disabled"}
    else:
        state.candidate.verification_status = "verified"
        state.candidate.name = "other verified identity"
    with pytest.raises(source.OriginalsRejected):
        source.seed_original_market(owned, original)
    assert not any(type(item) is dict and "publish" in item for item in state.calls)


def test_fake_unconfirmed_session_exit_never_returns_success_or_clears_retention(
    fake_owned_dispatch,
):
    owned, original, state = fake_owned_dispatch
    state.close_failure = True
    with pytest.raises(RuntimeError, match="fake-close-unconfirmed"):
        source.seed_original_market(owned, original)
    assert owned.outcome_unconfirmed is True
