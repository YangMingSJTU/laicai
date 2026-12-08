"""Bounded page/anchor pure tests; no actual database, HTTP or resources."""

import base64
import json
from copy import deepcopy
from datetime import timedelta

import pytest
from test_security_audit_store import NOW, FakeSession, chain, raw_rows, record, row

from laicai.platform import security_audit_pages as pages
from laicai.platform.security_audit_store import AuditError

DATABASE = "d" * 64


def read(session, *, limit=20, cursor=None, now=NOW, database=DATABASE):
    return pages.read_page(session, limit=limit, cursor=cursor, now=now, database=database)


def dto(value, *, checked_at=NOW):
    return pages.Page.model_validate({**value, "checked_at": checked_at})


def raw_token(value):
    return (
        base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def test_first_page_is_exact_head_plus_limit_one_and_leaves_all_rows_unchanged():
    session = FakeSession(chain(25))
    before = raw_rows(session.rows)
    result = read(session)
    page = dto(result)
    assert page.watermark.ordinal == 25 and page.watermark.head_id == session.rows[-1].id
    assert [item.ordinal for item in page.items] == list(range(25, 5, -1))
    assert page.has_more is True and page.next_cursor is not None
    assert page.verification == "page_and_anchor"
    assert len(session.selects) == 2
    assert session.selects[0][1] == {"param_1": 1}
    assert session.selects[1][1] == {"ordinal_1": 25, "param_1": 21}
    assert raw_rows(session.rows) == before and not session.pending and not session.locked
    assert all(call.startswith("SELECT ") for call in session.calls)


def test_continuation_retains_original_head_snapshot_and_returns_exact_root_despite_new_events():
    session = FakeSession(chain(25))
    first = dto(read(session))
    session.rows = chain(30)
    later = NOW + timedelta(seconds=10)
    second = dto(read(session, cursor=first.next_cursor, now=later), checked_at=later)
    assert second.watermark == first.watermark
    assert second.snapshot_at == first.snapshot_at and second.expires_at == first.expires_at
    assert [item.ordinal for item in second.items] == [5, 4, 3, 2, 1]
    assert second.items[-1].previous_id is None
    assert second.has_more is False and second.next_cursor is None
    assert session.selects[-2][1] == {"ordinal_1": 25}
    assert session.selects[-1][1] == {"ordinal_1": 5, "param_1": 21}


def test_empty_history_is_valid_only_with_zero_head_and_bounded_read():
    session = FakeSession()
    result = dto(read(session))
    assert result.items == [] and result.watermark.ordinal == 0 and result.watermark.head_id is None
    assert result.next_cursor is None and result.has_more is False
    assert session.selects[-1][1] == {"ordinal_1": 0, "param_1": 21}


@pytest.mark.parametrize("limit", [True, False, 0, -1, 21, 1.0, "20", None])
def test_invalid_limit_rejects_before_any_storage_query(limit):
    session = FakeSession()
    with pytest.raises(AuditError):
        read(session, limit=limit)
    assert session.calls == []


@pytest.mark.parametrize("database", [None, "", "d" * 63, "D" * 64, "d" * 65, True])
def test_invalid_database_identity_rejects_before_any_storage_query(database):
    session = FakeSession()
    with pytest.raises(AuditError):
        read(session, database=database)
    assert session.calls == []


@pytest.mark.parametrize("token", ["", "%%", "e30=", "e30", "a" * 2049, 1, False])
def test_bad_raw_cursor_is_closed_before_storage(token):
    session = FakeSession(chain(2))
    with pytest.raises(AuditError) as error:
        read(session, limit=1, cursor=token)
    assert error.value.code == "SECURITY_AUDIT_CURSOR_INVALID"
    assert session.calls == []


def context():
    return pages.decode_cursor(
        dto(read(FakeSession(chain(2)), limit=1)).next_cursor, limit=1, now=NOW, database=DATABASE
    )


@pytest.mark.parametrize(
    "change",
    [
        {"unknown": None},
        {"limit": True},
        {"before_ordinal": 1.0},
        {"before_ordinal": 2},
        {"expected_id": "e" * 63},
        {"database": None},
        {"watermark": {"ordinal": 0, "head_id": "e" * 64}},
    ],
)
def test_cursor_raw_unknown_and_invalid_types_are_not_accepted(change):
    value = context().model_dump(mode="json") | change
    with pytest.raises(AuditError):
        pages.decode_cursor(raw_token(value), limit=1, now=NOW, database=DATABASE)


def test_duplicate_json_keys_and_noncanonical_base64_cannot_enter_cursor():
    value = context()
    raw = value.model_dump_json()
    duplicate = raw[:-1] + ',"limit":1}'
    token = base64.urlsafe_b64encode(duplicate.encode()).decode().rstrip("=")
    with pytest.raises(AuditError):
        pages.decode_cursor(token, limit=1, now=NOW, database=DATABASE)


@pytest.mark.parametrize(
    "delta,valid",
    [
        (timedelta(microseconds=-1), False),
        (timedelta(0), True),
        (pages.TTL - timedelta(microseconds=1), True),
        (pages.TTL, False),
    ],
)
def test_cursor_expiry_is_original_strict_fifteen_minutes(delta, valid):
    value = context()
    token = pages.encode_cursor(value)
    if valid:
        assert pages.decode_cursor(token, limit=1, now=NOW + delta, database=DATABASE) == value
    else:
        with pytest.raises(AuditError) as error:
            pages.decode_cursor(token, limit=1, now=NOW + delta, database=DATABASE)
        assert error.value.code == "SECURITY_AUDIT_CURSOR_EXPIRED"


@pytest.mark.parametrize("options", [{"limit": 2}, {"database": "e" * 64}])
def test_cursor_cannot_change_limit_or_actual_database(options):
    arguments = {"limit": 1, "now": NOW, "database": DATABASE} | options
    with pytest.raises(AuditError):
        pages.decode_cursor(pages.encode_cursor(context()), **arguments)


@pytest.mark.parametrize("kind", ["head", "lookahead", "middle", "root"])
def test_bad_row_in_selected_page_or_lookahead_rejects_without_partial_fallback(kind):
    session = FakeSession(chain(4))
    index = {"head": 3, "lookahead": 1, "middle": 2, "root": 0}[kind]
    session.rows[index].id = "e" * 64
    with pytest.raises(AuditError):
        read(session, limit=2 if kind != "root" else 20)


@pytest.mark.parametrize(
    "kind", ["missing-anchor", "changed-anchor", "expected-next", "gap", "missing-root"]
)
def test_continuation_requires_unchanged_head_next_chain_and_final_root(kind):
    session = FakeSession(chain(4))
    first = dto(read(session, limit=2))
    if kind == "missing-anchor":
        session.rows.pop()
    elif kind == "changed-anchor":
        session.rows[-1].id = "e" * 64
    elif kind == "expected-next":
        alternative = record(
            100,
            ordinal=2,
            previous_id=session.rows[0].id,
            occurred_at=NOW - timedelta(minutes=2),
            recorded_at=NOW - timedelta(seconds=30),
        )
        session.rows[1] = row(alternative)
    else:
        session.rows.pop(0 if kind == "missing-root" else 1)
    with pytest.raises(AuditError):
        read(session, limit=2, cursor=first.next_cursor)


def regressing_rows():
    first = record(
        1, occurred_at=NOW - timedelta(minutes=2), recorded_at=NOW - timedelta(seconds=10)
    )
    second = record(
        2,
        ordinal=2,
        previous_id=first.id,
        occurred_at=NOW - timedelta(minutes=1),
        recorded_at=NOW - timedelta(seconds=20),
    )
    return [row(first), row(second)]


def test_individually_valid_hashes_cannot_hide_recording_clock_regression_in_lookahead():
    with pytest.raises(AuditError):
        read(FakeSession(regressing_rows()), limit=1)


def test_page_model_rejects_recording_clock_regression_even_with_recomputed_hashes():
    values = regressing_rows()
    records = [pages.record_from_row(value) for value in reversed(values)]
    data = read(FakeSession(), limit=2)
    data.update(watermark=pages.Watermark(ordinal=2, head_id=records[0].id), items=records)
    with pytest.raises(ValueError):
        dto(data)


@pytest.mark.parametrize("model", [pages.Watermark, pages.Cursor, pages.Page])
def test_model_copy_unknown_attributes_are_revalidated_not_dropped(model):
    value = {
        pages.Watermark: context().watermark,
        pages.Cursor: context(),
        pages.Page: dto(read(FakeSession(chain(2)))),
    }[model]
    forged = value.model_copy(update={"unknown": "must reject"})
    with pytest.raises(ValueError):
        model.model_validate(forged)


def test_page_json_uses_canonical_plus_zero_for_every_outer_and_nested_clock():
    page = dto(read(FakeSession(chain(2))))
    raw = page.model_dump(mode="json")
    for key in ("checked_at", "snapshot_at", "expires_at"):
        assert raw[key].endswith("+00:00")
    for item in raw["items"]:
        assert item["recorded_at"].endswith("+00:00")
        assert item["event"]["occurred_at"].endswith("+00:00")
    assert pages.Page.model_validate_json(page.model_dump_json()) == page
    assert deepcopy(page) == page
