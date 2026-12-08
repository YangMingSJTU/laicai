"""Fixed account membership browsing; no financial calculation or background process."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.engine import make_url
from test_confirmation_accounts_postgres import api
from test_execution_accounts_postgres import counts, database, key, rules, workspace

from laicai.execution import account_views as views
from laicai.execution import accounts

__all__ = ["api", "database", "workspace"]


@pytest.fixture
def listing(monkeypatch):
    at = datetime(2026, 1, 1, tzinfo=UTC)
    rows = {
        str(index): SimpleNamespace(
            id=str(index), created_at=at + timedelta(days=index), archived=False, cash="100"
        )
        for index in range(1, 6)
    }
    reads = []

    class Session:
        def get_bind(self):
            return SimpleNamespace(
                engine=SimpleNamespace(url=make_url("postgresql://localhost/laicai_test_listing"))
            )

        def scalar(self, _query):
            return "laicai_test_listing"

        def scalars(self, query):
            identifiers = query.compile().params["id_1"]
            return sorted(
                (rows[identifier] for identifier in identifiers if identifier in rows),
                key=lambda row: (row.created_at, row.id),
                reverse=True,
            )

    def members(_session, scope, include_archived, upper=None):
        if scope != "fixture":
            return []
        return [
            {"id": row.id, "created_at": row.created_at.isoformat()}
            for row in sorted(rows.values(), key=lambda row: (row.created_at, row.id), reverse=True)
            if (include_archived or not row.archived)
            and (upper is None or (row.created_at, row.id) <= views._list_position(upper))
        ]

    def read(_session, identifier, *, test_scope):
        assert test_scope is True
        reads.append(identifier)
        return {"cash": rows[identifier].cash}

    monkeypatch.setattr(views, "_list_members", members)
    monkeypatch.setattr(accounts, "read_account", read)
    monkeypatch.setattr(
        views,
        "_list_item",
        lambda _session, row, summary, error: {
            "id": row.id,
            "archived": row.archived,
            "cash": summary["cash"],
        },
    )
    return SimpleNamespace(session=Session(), rows=rows, reads=reads)


def page(listing, **changes):
    return views.list_accounts(
        listing.session, **{"scope": "fixture", "include_archived": False, "limit": 2, **changes}
    )


def test_keyset_pages_are_complete_and_only_reconstruct_the_requested_page(listing):
    first = page(listing)
    assert [row["id"] for row in first["items"]] == ["5", "4"]
    assert sorted(listing.reads) == ["4", "5"]
    assert first["membership"] == "fixed-current-balances"
    assert len(first["context"]) < 2048 and len(first["next_cursor"]) < 2048
    assert first["context_id"] == views.replay.digest(first["context"])
    second = page(listing, context=first["context"], cursor=first["next_cursor"])
    third = page(listing, context=first["context"], cursor=second["next_cursor"])
    assert [row["id"] for row in second["items"]] == ["3", "2"]
    assert [row["id"] for row in third["items"]] == ["1"]
    assert first["context_id"] == second["context_id"] == third["context_id"]
    assert third["has_more"] is False and third["next_cursor"] is None


def test_newer_opening_does_not_shift_members_and_context_can_restore_first_page(listing):
    first = page(listing)
    listing.rows["6"] = SimpleNamespace(
        id="6",
        created_at=listing.rows["5"].created_at + timedelta(days=1),
        archived=False,
        cash="90",
    )
    restored = page(listing, context=first["context"])
    second = page(listing, context=first["context"], cursor=first["next_cursor"])
    assert restored == first
    assert [row["id"] for row in second["items"]] == ["3", "2"]
    assert page(listing)["items"][0]["id"] == "6"


@pytest.mark.parametrize("change", ["older-insert", "tied-insert", "deleted", "archived"])
def test_membership_drift_requires_explicit_refresh_instead_of_silent_skips(listing, change):
    first = page(listing)
    if change in ("older-insert", "tied-insert"):
        listing.rows["0"] = SimpleNamespace(
            id="0",
            created_at=listing.rows["5" if change == "tied-insert" else "2"].created_at,
            archived=False,
            cash="10",
        )
    elif change == "deleted":
        del listing.rows["2"]
    else:
        listing.rows["2"].archived = True
    with pytest.raises(accounts.AccountConflict, match="ACCOUNT_LIST_CONTEXT_CHANGED") as error:
        page(listing, context=first["context"], cursor=first["next_cursor"])
    assert error.value.status == 409
    assert sorted(listing.reads) == ["4", "5"]


def test_including_archived_freezes_eligibility_but_balances_and_flags_remain_current(listing):
    first = page(listing, include_archived=True)
    listing.rows["5"].archived = True
    listing.rows["5"].cash = "75"
    restored = page(listing, include_archived=True, context=first["context"])
    assert restored["context_id"] == first["context_id"]
    assert restored["items"][0] == {"id": "5", "archived": True, "cash": "75"}


def test_empty_fixed_context_stays_empty_until_refresh(listing):
    listing.rows.clear()
    first = page(listing)
    listing.rows["1"] = SimpleNamespace(
        id="1", created_at=datetime(2026, 1, 1, tzinfo=UTC), archived=False, cash="100"
    )
    assert page(listing, context=first["context"]) == first
    assert len(page(listing)["items"]) == 1


@pytest.mark.parametrize(
    "changed",
    [
        {"version": True},
        {"database": "other"},
        {"scope": ["fixture"]},
        {"include_archived": 0},
        {"limit": True},
        {"members_count": True},
        {"upper": {"created_at": "2026-02-30T00:00:00+00:00", "id": "5"}},
    ],
)
def test_context_rejects_strict_type_identity_and_date_changes(listing, changed):
    first = page(listing)
    value = views._list_decode(first["context"], "bad")
    value.update(changed)
    with pytest.raises(accounts.AccountConflict, match="INVALID_ACCOUNT_LIST_CONTEXT"):
        page(listing, context=views._list_encode(value))


@pytest.mark.parametrize("changes", [{"scope": "real"}, {"include_archived": True}, {"limit": 3}])
def test_context_is_bound_to_request_filters_and_page_size(listing, changes):
    first = page(listing)
    with pytest.raises(accounts.AccountConflict, match="INVALID_ACCOUNT_LIST_CONTEXT"):
        page(listing, context=first["context"], **changes)


def test_cursor_cannot_be_used_without_context_or_with_another_context(listing):
    first = page(listing)
    with pytest.raises(accounts.AccountConflict, match="INVALID_ACCOUNT_LIST_CURSOR"):
        page(listing, cursor=first["next_cursor"])
    other = page(listing, include_archived=True)
    with pytest.raises(accounts.AccountConflict, match="INVALID_ACCOUNT_LIST_CURSOR"):
        page(listing, include_archived=True, context=other["context"], cursor=first["next_cursor"])
    bad = views._list_encode(
        {"context_id": first["context_id"], "before": {"created_at": "bad", "id": "5"}}
    )
    with pytest.raises(accounts.AccountConflict, match="INVALID_ACCOUNT_LIST_CURSOR"):
        page(listing, context=first["context"], cursor=bad)


@pytest.mark.parametrize("token", ["", "%%%", "a" * 2049, "W10", "bnVsbA"])
def test_malformed_context_is_not_a_storage_failure(listing, token):
    with pytest.raises(accounts.AccountConflict, match="INVALID_ACCOUNT_LIST_CONTEXT") as error:
        page(listing, context=token)
    assert error.value.status == 422


def test_fixture_gate_is_rechecked_before_reusing_a_successful_context(listing, monkeypatch):
    first = page(listing)
    monkeypatch.setattr(listing.session, "scalar", lambda _query: "personal")
    with pytest.raises(accounts.AccountConflict, match="FIXTURE_TEST_DATABASE_REQUIRED"):
        page(listing, context=first["context"])


@pytest.mark.integration
def test_actual_http_pages_survive_new_openings_and_restore_the_same_context(api):
    client, item, session = api
    created = []
    for _ in range(4):
        item.clock.now += timedelta(seconds=1)
        created.append(
            accounts.open_account(
                session,
                release_id=item.release_id,
                initial_cash=Decimal("100000"),
                rules=rules(),
                key=key(),
                test_scope=True,
            )["id"]
        )
    base = "/api/v1/simulations/accounts"
    first = client.get(base, params={"scope": "fixture", "limit": 2})
    assert first.status_code == 200
    payload = first.json()
    assert [row["id"] for row in payload["items"]] == list(reversed(created[-2:]))
    item.clock.now += timedelta(seconds=1)
    newer = accounts.open_account(
        session,
        release_id=item.release_id,
        initial_cash=Decimal("100000"),
        rules=rules(),
        key=key(),
        test_scope=True,
    )
    second = client.get(
        base,
        params={
            "scope": "fixture",
            "limit": 2,
            "context": payload["context"],
            "cursor": payload["next_cursor"],
        },
    )
    assert second.status_code == 200
    assert [row["id"] for row in second.json()["items"]] == list(reversed(created[:2]))
    assert newer["id"] not in [row["id"] for row in second.json()["items"]]
    restored = client.get(
        base, params={"scope": "fixture", "limit": 2, "context": payload["context"]}
    )
    assert restored.status_code == 200 and restored.json() == payload
    assert client.get(base, params={"scope": "fixture", "cursor": "bad"}).status_code == 422
    assert client.get(base + "?scope=fixture&cursor=a&cursor=b").status_code == 422


@pytest.mark.integration
def test_actual_archive_eligibility_changes_invalidate_old_context_without_changing_history(api):
    client, item, session = api
    base = "/api/v1/simulations/accounts"
    first = client.get(base, params={"scope": "fixture", "limit": 1}).json()
    all_states = client.get(
        base, params={"scope": "fixture", "limit": 1, "include_archived": True}
    ).json()
    paused = accounts.set_state(
        session,
        item.account_id,
        state="paused",
        expected_revision=0,
        key=key(),
        test_scope=True,
    )
    accounts.set_archived(
        session,
        item.account_id,
        archived=True,
        expected_revision=paused["revision"],
        key=key(),
        test_scope=True,
    )
    history_counts = counts(session, item.account_id)
    old = client.get(base, params={"scope": "fixture", "limit": 1, "context": first["context"]})
    assert old.status_code == 409 and old.json()["detail"]["code"] == "ACCOUNT_LIST_CONTEXT_CHANGED"
    including = client.get(
        base,
        params={
            "scope": "fixture",
            "limit": 1,
            "include_archived": True,
            "context": all_states["context"],
        },
    )
    assert including.status_code == 200
    assert including.json()["context_id"] == all_states["context_id"]
    assert including.json()["items"][0]["archived"] is True
    assert counts(session, item.account_id) == history_counts
