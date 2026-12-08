"""Finite normal-fixture oracle boundaries; fake SQL only, never services or PG."""

import copy
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
import sensitive_access_normal_fixture as fixture

TOKEN = "a" * 32
ACCESS_TABLE = "platform_sensitive_access_events"
ACCESS_SEQUENCE = "platform_sensitive_access_events_ordinal_seq"


def identity():
    return {
        "database": "laicai_test_access_" + TOKEN,
        "oid": 16384,
        "owner": "laicai",
        "owner_oid": 16385,
        "marker": "laicai-sensitive-access-normal-owner:" + TOKEN,
        "system_identifier": "123456789",
    }


def catalog():
    logical = {
        "alembic_version": {"count": 1, "sha256": "1" * 64},
        ACCESS_TABLE: {"count": 22, "sha256": "2" * 64},
        **{f"table_{index:02}": {"count": 0, "sha256": "3" * 64} for index in range(72)},
        "schema": {
            "sha256": "4" * 64,
            "trigger_count": 123,
            "components": {
                name: "5" * 64
                for name in (
                    "columns",
                    "triggers",
                    "sequences",
                    "constraints",
                    "indexes",
                    "functions",
                )
            },
        },
    }
    sequences = [
        {
            "schema": "public",
            "name": name,
            "data_type": "bigint",
            "start": 1,
            "minimum": 1,
            "maximum": 2**63 - 1,
            "increment": 1,
            "cache": 1,
            "cycle": False,
            "owner": "laicai",
            "persistence": "p",
            "acl": None,
            "owned_by": [
                {
                    "schema": "public",
                    "table": ACCESS_TABLE if name == ACCESS_SEQUENCE else "table_00",
                    "column": "ordinal",
                    "dependency": "i",
                }
            ],
        }
        for name in [ACCESS_SEQUENCE, *[f"sequence_{index:02}" for index in range(14)]]
    ]
    return {
        "logical": logical,
        "protection_and_sequences": {
            "contract": "current-worker-restore-catalog/v1",
            "schema_revision": fixture.HEAD,
            "table_count": 74,
            "triggers": {"count": 123, "sha256": "6" * 64, "items": ["sealed trigger"]},
            "sequences": {"count": 15, "sha256": "7" * 64, "items": sequences},
        },
        "sequence_states": [
            [
                item["name"],
                22 if item["name"] == ACCESS_SEQUENCE else 1,
                item["name"] == ACCESS_SEQUENCE,
            ]
            for item in sequences
        ],
    }


def test_normalization_excludes_only_access_contents_and_its_state_without_mutating_original():
    before = catalog()
    retained = copy.deepcopy(before)
    after = copy.deepcopy(before)
    after["logical"][ACCESS_TABLE] = {"count": 24, "sha256": "a" * 64}
    after["logical"]["schema"]["sha256"] = "b" * 64
    after["logical"]["schema"]["components"]["sequences"] = "c" * 64
    after["sequence_states"][0][1:] = [24, True]
    assert fixture.excluding_access(before) == fixture.excluding_access(after)
    assert before == retained
    normalized = fixture.excluding_access(before)
    assert len(normalized["logical"]) == 74  # 73 other tables plus schema.
    assert normalized["protection_and_sequences"] == before["protection_and_sequences"]
    assert normalized["sequence_states"][1:] == before["sequence_states"][1:]


@pytest.mark.parametrize(
    "component", ["columns", "triggers", "constraints", "indexes", "functions"]
)
def test_every_unaffected_schema_component_is_still_compared(component):
    before = catalog()
    after = copy.deepcopy(before)
    after["logical"]["schema"]["components"][component] = "f" * 64
    assert fixture.excluding_access(before) != fixture.excluding_access(after)


@pytest.mark.parametrize("field,value", [("count", 1), ("sha256", "f" * 64)])
def test_other_table_row_count_or_fingerprint_cannot_hide_in_auth_delta(field, value):
    before = catalog()
    after = copy.deepcopy(before)
    after["logical"]["table_00"][field] = value
    assert fixture.excluding_access(before) != fixture.excluding_access(after)


@pytest.mark.parametrize("sequence", [0, 1, 14])
@pytest.mark.parametrize(
    "field,value",
    [
        ("name", "other"),
        ("data_type", "integer"),
        ("start", 2),
        ("minimum", 2),
        ("maximum", 99),
        ("increment", 2),
        ("cache", 2),
        ("cycle", True),
        ("owner", "foreign"),
        ("persistence", "u"),
        ("acl", "foreign grant"),
        ("owned_by", []),
    ],
)
def test_full_sequence_definitions_including_access_sequence_are_retained(sequence, field, value):
    before = catalog()
    after = copy.deepcopy(before)
    after["protection_and_sequences"]["sequences"]["items"][sequence][field] = value
    assert fixture.excluding_access(before) != fixture.excluding_access(after)


@pytest.mark.parametrize("sequence", [1, 14])
@pytest.mark.parametrize("index,value", [(0, "renamed"), (1, 2), (2, True)])
def test_all_other_sequence_states_are_exactly_compared(sequence, index, value):
    before = catalog()
    after = copy.deepcopy(before)
    after["sequence_states"][sequence][index] = value
    assert fixture.excluding_access(before) != fixture.excluding_access(after)


@pytest.mark.parametrize(
    "mutation", ["missing-table", "missing-sequence", "duplicate-sequence", "extra-component"]
)
def test_missing_or_ambiguous_exclusion_boundary_fails_closed(mutation):
    value = catalog()
    if mutation == "missing-table":
        value["logical"].pop(ACCESS_TABLE)
    elif mutation == "missing-sequence":
        value["sequence_states"].pop(0)
    elif mutation == "duplicate-sequence":
        value["sequence_states"].append(copy.deepcopy(value["sequence_states"][0]))
    else:
        value["logical"]["schema"]["components"]["extra"] = "f" * 64
    with pytest.raises(ValueError):
        fixture.excluding_access(value)


@pytest.mark.parametrize(
    "change",
    [
        {"database": "retained_daily"},
        {"oid": True},
        {"owner": "foreign"},
        {"owner_oid": 0},
        {"marker": "foreign"},
        {"system_identifier": "18446744073709551616"},
    ],
)
def test_owned_identity_has_exact_six_fields_and_no_bool_oid(change):
    assert fixture.identity_value(identity(), TOKEN) == identity()
    with pytest.raises(ValueError):
        fixture.identity_value(identity() | change, TOKEN)


class Result:
    def __init__(self, rows):
        self.rows = rows

    def one(self):
        return self.rows[0]

    def fetchone(self):
        return self.rows[0]

    def fetchall(self):
        return self.rows

    def scalars(self):
        return self

    def all(self):
        return self.rows


@pytest.fixture
def harness(monkeypatch):
    events, connections = [], []
    expected = identity()
    state = SimpleNamespace(
        raw=['{"original":1}'],
        values=[],
        foreign_main=False,
        sequence_names=[
            item["name"] for item in catalog()["protection_and_sequences"]["sequences"]["items"]
        ],
    )

    class Driver:
        def __init__(self, number):
            self.number = number

        def execute(self, statement):
            sql = statement.as_string(None) if hasattr(statement, "as_string") else str(statement)
            events.append((self.number, sql))
            if "SELECT sequencename" in sql:
                return Result([(name,) for name in state.sequence_names])
            return Result([(1, False)])

    class Connection:
        def __init__(self, number):
            self.number = number
            self.connection = SimpleNamespace(driver_connection=Driver(number))

        def __enter__(self):
            events.append((self.number, "connection-enter"))
            return self

        def __exit__(self, *_):
            events.append((self.number, "connection-exit"))

        def execution_options(self, **options):
            assert options == {"isolation_level": "REPEATABLE READ"}
            events.append((self.number, "RR"))
            return self

        @contextmanager
        def begin(self):
            events.append((self.number, "transaction-enter"))
            yield
            events.append((self.number, "transaction-exit"))

    def connect():
        value = Connection(len(connections))
        connections.append(value)
        return value

    class Session:
        def __init__(self, connection, *, autoflush):
            assert autoflush is False
            self.connection = connection
            self.new, self.dirty, self.deleted = set(), set(), set()

        def __enter__(self):
            events.append((self.connection.number, "session-enter"))
            return self

        def __exit__(self, *_):
            events.append((self.connection.number, "session-exit"))

        def execute(self, statement):
            sql = str(statement)
            events.append((self.connection.number, sql))
            if sql == str(fixture.IDENTITY_SQL):
                actual = expected | (
                    {"oid": 99999} if state.foreign_main and self.connection.number == 1 else {}
                )
                return Result([tuple(actual[key] for key in fixture.IDENTITY_KEYS)])
            if "row_to_json" in sql:
                return Result(state.raw)
            return Result([])

        def scalar(self, statement):
            events.append((self.connection.number, str(statement)))
            return fixture.HEAD

        def scalars(self, statement):
            events.append((self.connection.number, str(statement)))
            return state.values

    @contextmanager
    def guard(_):
        events.append((-1, "guard-enter"))
        yield
        events.append((-1, "guard-exit"))

    def captured(driver):
        events.append((driver.number, "catalog-RRRO-established"))
        return catalog()

    monkeypatch.setattr(fixture, "pool_read_guard", guard)
    monkeypatch.setattr(fixture, "Session", Session)
    monkeypatch.setattr(fixture.catalog, "_snapshot", captured)
    state.engine = SimpleNamespace(connect=connect)
    state.events, state.connections, state.expected = events, connections, expected
    return state


def test_raw_original_bytes_and_identity_share_one_rr_readonly_transaction(harness):
    assert fixture.raw_originals(harness.engine, harness.expected) == harness.raw
    assert len(harness.connections) == 1
    ordered = [event for number, event in harness.events if number == 0]
    assert (
        ordered.index("RR")
        < ordered.index("SET TRANSACTION READ ONLY")
        < ordered.index(str(fixture.IDENTITY_SQL))
    )
    assert ordered.index(str(fixture.IDENTITY_SQL)) < next(
        index for index, event in enumerate(ordered) if "row_to_json" in event
    )
    assert harness.events[-1] == (-1, "guard-exit")


def test_catalog_identity_is_verified_on_its_own_rr_connection(harness):
    harness.foreign_main = True
    with pytest.raises(ValueError, match="SENSITIVE_ACCESS_NORMAL_UNCONFIRMED"):
        fixture.snapshot(harness.engine, harness.expected)


@pytest.mark.parametrize("mutation", ["missing-other", "duplicate", "foreign"])
def test_sequence_states_cover_exactly_the_original_fifteen_definitions(harness, mutation):
    if mutation == "missing-other":
        harness.sequence_names.pop()
    elif mutation == "duplicate":
        harness.sequence_names[-1] = harness.sequence_names[0]
    else:
        harness.sequence_names[-1] = "foreign_sequence"
    with pytest.raises(ValueError, match="SENSITIVE_ACCESS_NORMAL_UNCONFIRMED"):
        fixture.snapshot(harness.engine, harness.expected)


def test_catalog_identity_follows_rr_and_all_original_sequence_states_are_retained(harness):
    value = fixture.snapshot(harness.engine, harness.expected)
    assert [row[0] for row in value["sequence_states"]] == harness.sequence_names
    ordered = [event for number, event in harness.events if number == 1]
    assert ordered.index("catalog-RRRO-established") < ordered.index(str(fixture.IDENTITY_SQL))
