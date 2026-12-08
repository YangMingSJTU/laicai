"""Full-prefix source admission and gap-safe pagination, without database resources."""

import base64
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest

from laicai.platform import operation_audit_pages as pages
from laicai.platform.operation_audit_contract import Record, record_id, utc_text

NOW = datetime(2026, 10, 27, tzinfo=UTC)
DATABASE = "d" * 64
PRIVATE = "private-original-command-key"


def record(ordinal, *, scope="real", kind="strategy", occurred=None, registered=None):
    object_id = str(UUID(int=ordinal))
    value = {
        "contract": "operation-audit-record/v1",
        "ordinal": ordinal,
        "scope": scope,
        "actor": {"kind": "local_program", "channel": "local_program"},
        "action": "strategy.create" if kind == "strategy" else "account.open",
        "object": {"kind": "draft" if kind == "strategy" else "account", "id": object_id},
        "before_version": None,
        "after_version": {
            "kind": "draft_revision" if kind == "strategy" else "account_revision",
            "object_id": object_id,
            "value": 1 if kind == "strategy" else 0,
        },
        "reason": "command_recorded",
        "occurred_at": utc_text(occurred or NOW - timedelta(minutes=2)),
        "recorded_at": utc_text(registered or NOW - timedelta(minutes=1)),
        "result": "recorded",
        "source_ref": f"{ordinal:064x}",
    }
    return Record.model_validate({"id": record_id(value), **value})


def row(value):
    return SimpleNamespace(
        id=value.id,
        ordinal=value.ordinal,
        scope=value.scope,
        record=value,
        source_key=PRIVATE,
        source_bad=False,
    )


def rows(count=25, *, scope="real", kind="strategy"):
    return [row(record(index * 3, scope=scope, kind=kind)) for index in range(1, count + 1)]


class Session:
    def __init__(self, values=None):
        self.rows = values or []
        self.new, self.dirty, self.deleted = set(), set(), set()
        self.calls, self.admitted = [], []
        self.override = None

    def scalar(self, statement):
        compiled = statement.compile()
        parameters = compiled.params
        self.calls.append((str(compiled), parameters))
        values = [value for value in self.rows if value.scope == parameters["scope_1"]]
        return max(values, key=lambda value: value.ordinal) if values else None

    def scalars(self, statement):
        compiled = statement.compile()
        parameters = compiled.params
        self.calls.append((str(compiled), parameters))
        if self.override is not None:
            return self.override
        return sorted(
            (
                value
                for value in self.rows
                if value.scope == parameters["scope_1"] and value.ordinal <= parameters["ordinal_1"]
            ),
            key=lambda value: value.ordinal,
        )


@pytest.fixture(autouse=True)
def source_admission(monkeypatch):
    def admit(session, value):
        session.admitted.append(value.ordinal)
        if value.source_bad:
            raise ValueError(PRIVATE)
        return value.record

    monkeypatch.setattr(pages, "record_from_row", admit)


def read(session, **changes):
    arguments = {
        "scope": "real",
        "kind": "all",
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


def test_twenty_plus_five_uses_every_source_before_projection_and_allows_ordinal_gaps():
    session = Session(rows())
    originals = deepcopy(session.rows)
    first = read(session)
    assert first.watermark.ordinal == 75 and first.member_count == 25
    assert [item.ordinal for item in first.items] == list(range(75, 15, -3))
    assert session.admitted == list(range(3, 76, 3))
    assert first.has_more and first.next_cursor
    assert len(session.calls) == 2
    assert all("FOR UPDATE" not in sql for sql, _ in session.calls)
    assert "LIMIT" not in session.calls[-1][0]
    second = read(session, cursor=first.next_cursor, now=NOW + timedelta(seconds=1))
    assert [item.ordinal for item in second.items] == [15, 12, 9, 6, 3]
    assert not second.has_more and second.next_cursor is None
    assert second.watermark == first.watermark and second.member_hash == first.member_hash
    assert second.snapshot_at == first.snapshot_at and second.expires_at == first.expires_at
    assert len(session.admitted) == 50 and len(session.calls) == 3
    assert [value.__dict__ for value in session.rows] == [value.__dict__ for value in originals]
    assert PRIVATE not in first.model_dump_json() + second.model_dump_json()


def test_new_rows_above_original_watermark_never_join_old_continuation():
    session = Session(rows())
    first = read(session)
    session.rows += [row(record(80)), row(record(90))]
    second = read(session, cursor=first.next_cursor)
    assert second.member_count == 25 and second.member_hash == first.member_hash
    assert session.admitted[-25:] == list(range(3, 76, 3))


@pytest.mark.parametrize("mutation", ["late-insert", "delete", "resealed-change"])
def test_changed_old_prefix_rejects_even_with_valid_individual_source_rows(mutation):
    session = Session(rows())
    first = read(session)
    if mutation == "late-insert":
        # This newly committed lower sequence carries an old transaction clock.
        session.rows.append(row(record(4, registered=NOW - timedelta(days=1))))
    elif mutation == "delete":
        session.rows.pop(0)
    else:
        session.rows[0] = row(record(3, occurred=NOW - timedelta(days=2)))
    with pytest.raises(pages.OperationAuditReadError) as caught:
        read(session, cursor=first.next_cursor)
    assert caught.value.code == "OPERATION_AUDIT_PREFIX_CHANGED"


@pytest.mark.parametrize("index", [0, 4, 15, 24])
def test_bad_original_source_anywhere_in_prefix_blocks_first_twenty(index):
    session = Session(rows())
    session.rows[index].source_bad = True
    with pytest.raises(pages.OperationAuditReadError) as caught:
        read(session)
    assert caught.value.code == "OPERATION_AUDIT_UNAVAILABLE"
    assert PRIVATE not in str(caught.value)


def test_kind_filter_applies_only_after_every_other_kind_source_is_admitted():
    session = Session(rows(2) + [row(record(8, kind="account"))])
    first = read(session, kind="strategy", limit=1)
    assert first.member_count == 3 and first.watermark.ordinal == 8
    assert [item.ordinal for item in first.items] == [6]
    assert session.admitted == [3, 6, 8]
    session.rows[-1].source_bad = True
    with pytest.raises(pages.OperationAuditReadError):
        read(session, kind="strategy", limit=1, cursor=first.next_cursor)


def test_empty_filtered_page_keeps_nonempty_scoped_watermark_and_member_count():
    session = Session(rows(2, kind="account"))
    page = read(session, kind="strategy")
    assert page.watermark.ordinal == 6 and page.member_count == 2
    assert page.items == [] and not page.has_more and page.next_cursor is None
    assert session.admitted == [3, 6]


def test_scope_is_exact_and_empty_scope_never_inherits_other_scope_head():
    session = Session(rows(2, scope="fixture"))
    page = read(session)
    assert page.watermark.ordinal == 0 and page.member_count == 0 and page.items == []
    assert session.admitted == []
    assert read(session, scope="fixture").member_count == 2


def test_original_business_database_and_application_read_clocks_stay_independent():
    # Neither clock order nor a timestamp filter defines the committed prefix.
    values = [
        row(record(3, occurred=NOW + timedelta(days=1), registered=NOW - timedelta(days=2))),
        row(record(8, occurred=NOW - timedelta(days=3), registered=NOW + timedelta(days=1))),
    ]
    page = read(Session(values))
    assert page.items[0].recorded_at > page.snapshot_at
    assert page.items[1].occurred_at > page.items[1].recorded_at


@pytest.mark.parametrize("kind", ["unsorted", "duplicate", "foreign", "beyond-watermark"])
def test_detached_query_results_are_rechecked_independently_of_sql_where(kind):
    session = Session(rows(3))
    session.override = {
        "unsorted": list(reversed(session.rows)),
        "duplicate": [session.rows[0], session.rows[0], *session.rows[1:]],
        "foreign": [row(record(1, scope="fixture")), *session.rows],
        "beyond-watermark": [*session.rows, row(record(12))],
    }[kind]
    with pytest.raises(pages.OperationAuditReadError):
        read(session)


@pytest.mark.parametrize("attribute", ["new", "dirty", "deleted"])
def test_caller_dirty_objects_never_refresh_flush_or_query(attribute):
    session = Session(rows(2))
    getattr(session, attribute).add(object())
    with pytest.raises(pages.OperationAuditReadError):
        read(session)
    assert session.calls == [] and session.admitted == []


def test_source_admission_mutation_cannot_escape_as_read_success(monkeypatch):
    session = Session(rows(2))

    def dirty(owned, value):
        owned.dirty.add(object())
        return value.record

    monkeypatch.setattr(pages, "record_from_row", dirty)
    with pytest.raises(pages.OperationAuditReadError):
        read(session)


@pytest.mark.parametrize(
    "changes",
    [
        {"limit": True},
        {"limit": 0},
        {"limit": 21},
        {"scope": "demo"},
        {"kind": "benchmark"},
        {"database": "D" * 64},
        {"database": False},
        {"cursor": ""},
        {"cursor": "e30="},
        {"cursor": PRIVATE},
    ],
)
def test_invalid_context_rejects_before_query(changes):
    session = Session(rows())
    with pytest.raises(pages.OperationAuditReadError):
        read(session, **changes)
    assert not session.calls


@pytest.mark.parametrize(
    "changes", [{"scope": "fixture"}, {"kind": "strategy"}, {"limit": 1}, {"database": "e" * 64}]
)
def test_continuation_cannot_change_any_filter_limit_or_actual_database(changes):
    session = Session(rows())
    first = read(session)
    before = len(session.calls)
    with pytest.raises(pages.OperationAuditReadError) as caught:
        read(session, cursor=first.next_cursor, **changes)
    assert caught.value.code == "OPERATION_AUDIT_CURSOR_INVALID"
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
def test_original_strict_fifteen_minute_context_does_not_slide(delta, valid):
    session = Session(rows())
    first = read(session)
    if valid:
        assert read(session, cursor=first.next_cursor, now=NOW + delta).snapshot_at == NOW
    else:
        with pytest.raises(pages.OperationAuditReadError) as caught:
            read(session, cursor=first.next_cursor, now=NOW + delta)
        assert caught.value.code == "OPERATION_AUDIT_CURSOR_EXPIRED"


@pytest.mark.parametrize(
    "change",
    [
        {"extra": PRIVATE},
        {"limit": True},
        {"member_count": True},
        {"last_ordinal": 0},
        {"member_hash": "x" * 64},
        {"watermark": {"ordinal": True, "head_id": "a" * 64}},
    ],
)
def test_raw_cursor_fields_are_closed_and_strict(change):
    first = read(Session(rows()))
    cursor = pages.decode_cursor(first.next_cursor, scope="real", kind="all", limit=20, now=NOW)
    with pytest.raises(pages.OperationAuditReadError):
        pages.decode_cursor(
            token(cursor.model_dump(mode="json") | change),
            scope="real",
            kind="all",
            limit=20,
            now=NOW,
        )


def test_duplicate_json_fields_noncanonical_bytes_and_forged_page_boundary_reject():
    session = Session(rows())
    first = read(session)
    cursor = pages.decode_cursor(first.next_cursor, scope="real", kind="all", limit=20, now=NOW)
    raw = cursor.model_dump_json()
    duplicate = base64.urlsafe_b64encode((raw[:-1] + ',"limit":20}').encode()).decode().rstrip("=")
    with pytest.raises(pages.OperationAuditReadError):
        read(session, cursor=duplicate)
    forged = cursor.model_copy(update={"last_ordinal": 21})
    with pytest.raises(pages.OperationAuditReadError) as caught:
        read(session, cursor=pages.encode_cursor(forged))
    assert caught.value.code == "OPERATION_AUDIT_CURSOR_INVALID"


@pytest.mark.parametrize("model", [pages.Watermark, pages.Cursor, pages.Page])
def test_model_copy_unknown_hidden_attributes_are_rejected(model):
    page = read(Session(rows()))
    cursor = pages.decode_cursor(page.next_cursor, scope="real", kind="all", limit=20, now=NOW)
    value = {pages.Watermark: page.watermark, pages.Cursor: cursor, pages.Page: page}[model]
    with pytest.raises(ValueError):
        model.model_validate(value.model_copy(update={"extra": PRIVATE}))


def test_page_has_exact_closed_keys_and_canonical_six_digit_utc():
    page = read(Session(rows(1)))
    value = page.model_dump(mode="json")
    assert set(value) == {
        "contract",
        "scope",
        "kind",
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
    assert value["checked_at"].endswith(".000000+00:00")
    assert pages.Page.model_validate_json(page.model_dump_json()) == page


class IdentitySession:
    def __init__(self, *, configured="test_operation_audit", actual=None, identity=None):
        self.new, self.dirty, self.deleted = set(), set(), set()
        self.configured = configured
        self.actual = actual if actual is not None else configured
        self.identity = identity or (
            self.actual,
            "owned_reader",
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

    def scalar(self, statement):
        self.statements.append(str(statement))
        return self.actual

    def execute(self, statement):
        self.statements.append(str(statement))
        return SimpleNamespace(one=lambda: self.identity)


def test_database_identity_is_actual_configured_scope_oid_and_current_schema_bound():
    session = IdentitySession()
    first = pages.database_identity(session, scope="fixture")
    assert len(first) == 64 and session.configured not in first
    assert all(sql.startswith("SELECT ") for sql in session.statements)
    other = IdentitySession(identity=(*session.identity[:2], 54321, *session.identity[3:]))
    assert pages.database_identity(other, scope="fixture") != first


@pytest.mark.parametrize(
    "session,scope,code",
    [
        (
            IdentitySession(configured="retained_daily"),
            "fixture",
            "OPERATION_AUDIT_FIXTURE_ISOLATION_REQUIRED",
        ),
        (
            IdentitySession(actual="foreign_target"),
            "fixture",
            "OPERATION_AUDIT_FIXTURE_ISOLATION_REQUIRED",
        ),
        (IdentitySession(actual="foreign_target"), "real", "OPERATION_AUDIT_UNAVAILABLE"),
    ],
)
def test_database_scope_and_physical_target_cannot_be_claimed_from_query(session, scope, code):
    with pytest.raises(pages.OperationAuditReadError) as caught:
        pages.database_identity(session, scope=scope)
    assert caught.value.code == code


@pytest.mark.parametrize("index,value", [(1, None), (2, True), (2, 0), (4, 0), (5, "0048-old")])
def test_incomplete_or_stale_database_identity_never_produces_cursor(index, value):
    session = IdentitySession()
    values = list(session.identity)
    values[index] = value
    session.identity = tuple(values)
    with pytest.raises(pages.OperationAuditReadError) as caught:
        pages.database_identity(session, scope="fixture")
    assert caught.value.code == "OPERATION_AUDIT_UNAVAILABLE"
