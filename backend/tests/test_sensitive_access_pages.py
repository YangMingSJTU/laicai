"""Application history admission, independent clocks and fixed prefix, without PG."""

import base64
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from laicai.platform import sensitive_access_pages as pages
from laicai.platform.sensitive_access_contract import Event, Record, record_id

NOW = datetime(2026, 10, 27, tzinfo=UTC)
DATABASE = "d" * 64
PRIVATE = "private://credential-or-database-name"


def record(ordinal, *, action="login", occurred=None, registered=None):
    event = Event(
        contract="sensitive-access-event/v1",
        occurrence_id=f"{ordinal:032x}",
        source_kind="server_access_decision",
        actor={"kind": "authenticated_single_user", "channel": "http"},
        action="access." + action,
        object={"kind": "api_instance", "id": "00000000-0000-0000-0000-000000000001"},
        before_version=None,
        after_version=None,
        outcome="session_created" if action == "login" else "logout_processed",
        reason="ACCESS_SESSION_CREATED" if action == "login" else "ACCESS_LOGOUT_PROCESSED",
        occurred_at=occurred or NOW - timedelta(minutes=2),
        context={
            "schema_revision": pages.SCHEMA_REVISION,
            "source_fingerprint": "a" * 64,
            "access_policy_fingerprint": "b" * 64,
        },
    )
    clock = registered or NOW - timedelta(minutes=1)
    return Record(
        contract="sensitive-access-record/v1",
        id=record_id(ordinal, event, clock),
        ordinal=ordinal,
        event=event,
        recorded_at=clock,
    )


def row(value):
    return SimpleNamespace(
        id=value.id,
        ordinal=value.ordinal,
        occurrence_id=value.event.occurrence_id,
        source_kind=value.event.source_kind,
        occurred_at=value.event.occurred_at,
        recorded_at=value.recorded_at,
        payload=value.event.model_dump(mode="json"),
    )


def rows(count=22, *, action="login"):
    return [row(record(index * 3, action=action)) for index in range(1, count + 1)]


class Session:
    def __init__(self, values=None):
        self.rows = values or []
        self.new, self.dirty, self.deleted = set(), set(), set()
        self.calls = []
        self.override = None

    def scalar(self, statement):
        compiled = statement.compile()
        self.calls.append((str(compiled), compiled.params))
        return max(self.rows, key=lambda value: value.ordinal) if self.rows else None

    def scalars(self, statement):
        compiled = statement.compile()
        self.calls.append((str(compiled), compiled.params))
        if self.override is not None:
            return self.override
        return sorted(
            (value for value in self.rows if value.ordinal <= compiled.params["ordinal_1"]),
            key=lambda value: value.ordinal,
        )


def read(session, **changes):
    arguments = {
        "action": "all",
        "limit": 20,
        "cursor": None,
        "now": NOW,
        "database": DATABASE,
    } | changes
    value = pages.read_page(session, **arguments)
    return pages.Page.model_validate({**value, "checked_at": arguments["now"]})


def token(value):
    return (
        base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def test_twenty_plus_two_uses_actual_mirrors_and_allows_gaps_without_writes():
    session = Session(rows())
    originals = deepcopy(session.rows)
    first = read(session)
    assert first.watermark.ordinal == 66 and first.member_count == 22
    assert [item.ordinal for item in first.items] == list(range(66, 6, -3))
    assert first.has_more and first.next_cursor
    assert len(session.calls) == 2 and "LIMIT" not in session.calls[-1][0]
    assert all("FOR UPDATE" not in sql and "scope" not in sql for sql, _ in session.calls)
    second = read(session, cursor=first.next_cursor, now=NOW + timedelta(seconds=1))
    assert [item.ordinal for item in second.items] == [6, 3]
    assert not second.has_more and second.next_cursor is None
    assert second.watermark == first.watermark and second.member_hash == first.member_hash
    assert second.snapshot_at == first.snapshot_at and second.expires_at == first.expires_at
    assert len(session.calls) == 3
    assert [value.__dict__ for value in session.rows] == [value.__dict__ for value in originals]


def test_new_rows_above_original_watermark_never_join_continuation():
    session = Session(rows())
    first = read(session)
    session.rows += [row(record(80)), row(record(90, action="logout"))]
    second = read(session, cursor=first.next_cursor)
    assert second.member_count == 22 and second.member_hash == first.member_hash
    assert [item.ordinal for item in second.items] == [6, 3]


@pytest.mark.parametrize("mutation", ["late-insert", "delete", "resealed-change"])
def test_old_prefix_change_rejects_even_when_every_individual_record_is_valid(mutation):
    session = Session(rows())
    first = read(session)
    if mutation == "late-insert":
        session.rows.append(row(record(4, registered=NOW - timedelta(days=1))))
    elif mutation == "delete":
        session.rows.pop(0)
    else:
        session.rows[0] = row(record(3, occurred=NOW - timedelta(days=2)))
    with pytest.raises(pages.SensitiveAccessReadError) as caught:
        read(session, cursor=first.next_cursor)
    assert caught.value.code == "SENSITIVE_ACCESS_PREFIX_CHANGED"


@pytest.mark.parametrize(
    "attribute,value",
    [
        ("id", "f" * 64),
        ("ordinal", True),
        ("occurrence_id", "f" * 32),
        ("source_kind", "other"),
        ("occurred_at", NOW),
        ("recorded_at", NOW),
    ],
)
@pytest.mark.parametrize("position", [0, 2, 21])
def test_every_original_mirror_is_admitted_even_outside_first_twenty(attribute, value, position):
    session = Session(rows())
    setattr(session.rows[position], attribute, value)
    with pytest.raises(pages.SensitiveAccessReadError) as caught:
        read(session)
    assert caught.value.code == "SENSITIVE_ACCESS_UNAVAILABLE"


def test_action_filter_follows_admission_of_hidden_action_and_hashes_all_members():
    session = Session(rows(2) + [row(record(8, action="logout"))])
    first = read(session, action="login", limit=1)
    assert first.member_count == 3 and first.watermark.ordinal == 8
    assert [item.ordinal for item in first.items] == [6]
    all_page = read(session)
    assert all_page.member_hash == first.member_hash
    session.rows[-1].payload["context"]["password"] = PRIVATE
    with pytest.raises(pages.SensitiveAccessReadError) as caught:
        read(session, action="login", limit=1, cursor=first.next_cursor)
    assert caught.value.code == "SENSITIVE_ACCESS_UNAVAILABLE" and PRIVATE not in str(caught.value)


def test_filtered_empty_retains_full_application_head_and_empty_application_is_distinct():
    page = read(Session(rows(2, action="logout")), action="login")
    assert page.watermark.ordinal == 6 and page.member_count == 2 and page.items == []
    assert not page.has_more and page.next_cursor is None
    empty = read(Session())
    assert empty.watermark.ordinal == 0 and empty.watermark.head_id is None
    assert empty.member_count == 0 and empty.items == []
    assert empty.member_hash != page.member_hash


def test_rejected_and_unavailable_decisions_remain_original_observations():
    values = []
    for ordinal, action, outcome, reason in [
        (3, "login", "rejected", "ACCESS_LOGIN_REJECTED"),
        (8, "logout", "unavailable", "ACCESS_RUNTIME_UNAVAILABLE"),
    ]:
        original = record(ordinal, action=action)
        event = Event.model_validate(
            original.event.model_dump(mode="json")
            | {
                "actor": {"kind": "unauthenticated_request", "channel": "http"},
                "outcome": outcome,
                "reason": reason,
            }
        )
        values.append(
            row(
                Record(
                    contract="sensitive-access-record/v1",
                    ordinal=ordinal,
                    event=event,
                    recorded_at=original.recorded_at,
                    id=record_id(ordinal, event, original.recorded_at),
                )
            )
        )
    page = read(Session(values))
    assert [item.event.outcome for item in page.items] == ["unavailable", "rejected"]
    assert [item.event.reason for item in page.items] == [
        "ACCESS_RUNTIME_UNAVAILABLE",
        "ACCESS_LOGIN_REJECTED",
    ]
    assert read(Session(values), action="logout").items == [page.items[0]]


def test_app_occurrence_pg_recorded_and_read_clocks_have_no_cross_clock_order():
    values = [
        row(record(3, occurred=NOW + timedelta(days=1), registered=NOW - timedelta(days=2))),
        row(record(8, occurred=NOW - timedelta(days=3), registered=NOW + timedelta(days=1))),
    ]
    page = read(Session(values))
    assert page.items[0].recorded_at > page.snapshot_at
    assert page.items[1].event.occurred_at > page.items[1].recorded_at


@pytest.mark.parametrize("kind", ["unsorted", "duplicate", "beyond-watermark", "missing-head"])
def test_detached_rows_rechecked_independently_of_sql_where(kind):
    session = Session(rows(3))
    session.override = {
        "unsorted": list(reversed(session.rows)),
        "duplicate": [session.rows[0], *session.rows],
        "beyond-watermark": [*session.rows, row(record(12))],
        "missing-head": session.rows[:-1],
    }[kind]
    with pytest.raises(pages.SensitiveAccessReadError):
        read(session)


@pytest.mark.parametrize("attribute", ["new", "dirty", "deleted"])
def test_dirty_caller_is_never_refreshed_flushed_or_queried(attribute):
    session = Session(rows())
    getattr(session, attribute).add(object())
    with pytest.raises(pages.SensitiveAccessReadError):
        read(session)
    assert session.calls == []


def test_mirror_admission_cannot_make_session_dirty_and_escape(monkeypatch):
    session = Session(rows(2))
    original = pages.record_from_row

    def dirty(value):
        session.dirty.add(object())
        return original(value)

    monkeypatch.setattr(pages, "record_from_row", dirty)
    with pytest.raises(pages.SensitiveAccessReadError):
        read(session)


@pytest.mark.parametrize(
    "changes",
    [
        {"limit": True},
        {"limit": 0},
        {"limit": 21},
        {"action": "access.login"},
        {"database": "D" * 64},
        {"database": False},
        {"cursor": ""},
        {"cursor": "e30="},
        {"cursor": PRIVATE},
    ],
)
def test_invalid_context_rejects_before_query(changes):
    session = Session(rows())
    with pytest.raises(pages.SensitiveAccessReadError):
        read(session, **changes)
    assert session.calls == []


@pytest.mark.parametrize("changes", [{"action": "login"}, {"limit": 1}, {"database": "e" * 64}])
def test_continuation_cannot_change_filter_limit_or_physical_database(changes):
    session = Session(rows())
    first = read(session)
    before = len(session.calls)
    with pytest.raises(pages.SensitiveAccessReadError) as caught:
        read(session, cursor=first.next_cursor, **changes)
    assert caught.value.code == "SENSITIVE_ACCESS_CURSOR_INVALID"
    assert len(session.calls) == before


@pytest.mark.parametrize(
    "delta,valid",
    [
        (timedelta(microseconds=-1), False),
        (timedelta(0), True),
        (pages.TTL - timedelta(microseconds=1), True),
        (pages.TTL, False),
    ],
)
def test_original_fifteen_minute_ttl_never_slides(delta, valid):
    session = Session(rows())
    first = read(session)
    if valid:
        assert read(session, cursor=first.next_cursor, now=NOW + delta).snapshot_at == NOW
    else:
        with pytest.raises(pages.SensitiveAccessReadError) as caught:
            read(session, cursor=first.next_cursor, now=NOW + delta)
        assert caught.value.code == "SENSITIVE_ACCESS_CURSOR_EXPIRED"


@pytest.mark.parametrize(
    "change",
    [
        {"extra": PRIVATE},
        {"scope": "fixture"},
        {"limit": True},
        {"member_count": True},
        {"last_ordinal": 0},
        {"member_hash": "x" * 64},
        {"watermark": {"ordinal": True, "head_id": "a" * 64}},
    ],
)
def test_raw_cursor_is_closed_strict_and_application_only(change):
    first = read(Session(rows()))
    context = pages.decode_cursor(first.next_cursor, action="all", limit=20, now=NOW)
    with pytest.raises(pages.SensitiveAccessReadError):
        pages.decode_cursor(
            token(context.model_dump(mode="json") | change), action="all", limit=20, now=NOW
        )


def test_duplicate_json_noncanonical_bytes_and_forged_boundary_reject():
    session = Session(rows())
    first = read(session)
    context = pages.decode_cursor(first.next_cursor, action="all", limit=20, now=NOW)
    raw = context.model_dump_json()
    duplicate = base64.urlsafe_b64encode((raw[:-1] + ',"limit":20}').encode()).decode().rstrip("=")
    for changed in [
        duplicate,
        token(dict(reversed(list(context.model_dump(mode="json").items())))),
        pages.encode_cursor(context.model_copy(update={"last_ordinal": 12})),
    ]:
        with pytest.raises(pages.SensitiveAccessReadError) as caught:
            read(session, cursor=changed)
        assert caught.value.code == "SENSITIVE_ACCESS_CURSOR_INVALID"


@pytest.mark.parametrize("model", [pages.Watermark, pages.Cursor, pages.Page])
def test_model_copy_cannot_hide_unknown_attributes(model):
    page = read(Session(rows()))
    context = pages.decode_cursor(page.next_cursor, action="all", limit=20, now=NOW)
    value = {pages.Watermark: page.watermark, pages.Cursor: context, pages.Page: page}[model]
    with pytest.raises(ValueError):
        model.model_validate(value.model_copy(update={"extra": PRIVATE}))


def test_exact_page_and_record_keys_with_canonical_six_digit_utc():
    page = read(Session(rows(1)))
    value = page.model_dump(mode="json")
    assert set(value) == {
        "contract",
        "scope",
        "action",
        "checked_at",
        "snapshot_at",
        "expires_at",
        "watermark",
        "member_count",
        "member_hash",
        "items",
        "has_more",
        "next_cursor",
        "coverage",
        "verification",
    }
    assert set(value["items"][0]) == {"contract", "id", "ordinal", "event", "recorded_at"}
    assert value["checked_at"].endswith(".000000+00:00")
    assert pages.Page.model_validate_json(page.model_dump_json()) == page


class IdentitySession:
    def __init__(self, *, configured="test_access", actual=None, identity=None):
        self.new, self.dirty, self.deleted = set(), set(), set()
        self.configured = configured
        actual = actual if actual is not None else configured
        self.identity = identity or (
            actual,
            "reader",
            12345,
            "127.0.0.1",
            15432,
            pages.SCHEMA_REVISION,
        )
        self.statements = []

    def get_bind(self):
        return SimpleNamespace(
            engine=SimpleNamespace(url=SimpleNamespace(database=self.configured))
        )

    def execute(self, statement):
        self.statements.append(str(statement))
        return SimpleNamespace(one=lambda: self.identity)


@pytest.mark.parametrize("name", ["test_access", "retained_daily"])
def test_identity_binds_actual_oid_schema_without_financial_scope_filter(name):
    session = IdentitySession(configured=name)
    result = pages.database_identity(session)
    assert len(result) == 64 and name not in result
    assert len(session.statements) == 1 and session.statements[0].startswith("SELECT ")
    changed = IdentitySession(
        configured=name, identity=(*session.identity[:2], 54321, *session.identity[3:])
    )
    assert pages.database_identity(changed) != result


@pytest.mark.parametrize(
    "index,value",
    [
        (0, "foreign"),
        (1, None),
        (2, True),
        (2, 0),
        (3, False),
        (4, True),
        (4, 0),
        (5, "0049_operation_audit"),
    ],
)
def test_stale_or_incomplete_physical_identity_cannot_create_cursor(index, value):
    session = IdentitySession()
    changed = list(session.identity)
    changed[index] = value
    session.identity = tuple(changed)
    with pytest.raises(pages.SensitiveAccessReadError) as caught:
        pages.database_identity(session)
    assert caught.value.code == "SENSITIVE_ACCESS_UNAVAILABLE"
