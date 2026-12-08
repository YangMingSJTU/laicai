"""Strategy lifecycle against PostgreSQL; ordinary cases roll back isolated test writes."""

import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from laicai.market import source_policy
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.platform.models import PlatformMetadata
from laicai.research import strategy_routes
from laicai.research.strategies import observation_views, service
from laicai.research.strategies.models import StrategyDraft, StrategyRelease
from laicai.research.strategies.registry import CODE_HASH
from laicai.research.strategies.schemas import (
    CopyRelease,
    CreateDraft,
    InstanceCommand,
    RevisionCommand,
    StrategyConfig,
    UpdateDraft,
    VisibilityCommand,
)

pytestmark = pytest.mark.integration


def key():
    return "strategy-test-" + uuid4().hex


def config(template=0, **updates):
    return StrategyConfig.model_validate(
        {
            **service.templates()[template]["default_config"],
            "name": "TEST 策略 " + uuid4().hex[:8],
            **updates,
        }
    )


@pytest.fixture
def database():
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set LAICAI_TEST_DATABASE_URL to a migrated dedicated PostgreSQL test database")
    engine = create_database_engine(Settings(database_url=SecretStr(url)))
    assert database_health(engine).status == "ready"
    with engine.connect() as connection:
        assert "test" in connection.scalar(text("SELECT current_database()")).lower().split("_")
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def workspace(database):
    with database.connect() as connection:
        transaction = connection.begin()
        with Session(connection, expire_on_commit=False) as session:
            try:
                yield session, connection, database
            finally:
                session.close()
                transaction.rollback()


def published(session, template=0):
    draft = service.create_draft(
        session, CreateDraft(config=config(template), idempotency_key=key())
    )
    checked = service.validate_draft(
        session,
        draft["id"],
        RevisionCommand(
            expected_revision=1,
            idempotency_key=key(),
        ),
    )
    assert checked["status"] == "validated"
    return draft, service.publish_draft(
        session,
        draft["id"],
        RevisionCommand(
            expected_revision=1,
            idempotency_key=key(),
        ),
    )


def test_create_save_validate_publish_are_idempotent_and_never_enable_a_job(workspace):
    session, _, _ = workspace
    before_jobs = session.scalar(text("SELECT count(*) FROM procrastinate_jobs"))
    create = CreateDraft(config=config(), idempotency_key=key())
    draft = service.create_draft(session, create)
    assert service.create_draft(session, create) == draft
    with pytest.raises(service.StrategyConflict, match="VALIDATION_REQUIRED"):
        with session.begin_nested():
            service.publish_draft(
                session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
            )
    update = UpdateDraft(config=config(), expected_revision=1, idempotency_key=key())
    saved = service.update_draft(session, draft["id"], update)
    assert saved["revision"] == 2 and service.update_draft(session, draft["id"], update) == saved
    validate = RevisionCommand(expected_revision=2, idempotency_key=key())
    checked = service.validate_draft(session, draft["id"], validate)
    assert checked["validation"]["passed"] and checked["revision"] == 2
    assert service.validate_draft(session, draft["id"], validate) == checked
    publish = RevisionCommand(expected_revision=2, idempotency_key=key())
    release = service.publish_draft(session, draft["id"], publish)
    assert service.publish_draft(session, draft["id"], publish) == release
    assert release["instance"]["desired_state"] == "disabled"
    assert release["instance"]["actual_state"] == "disabled"
    assert release["config"]["risk"]["max_position_weight"] == "0.9"
    assert session.scalar(text("SELECT count(*) FROM procrastinate_jobs")) == before_jobs


def test_revision_conflicts_preserve_newer_config_and_invalidates_validation(workspace):
    session, _, _ = workspace
    draft, release = published(session)
    saved = service.update_draft(
        session,
        draft["id"],
        UpdateDraft(
            config=config(name="更晚的用户输入"),
            expected_revision=1,
            idempotency_key=key(),
        ),
    )
    assert saved["status"] == "draft" and saved["validation"] is None
    with pytest.raises(service.StrategyConflict, match="REVISION_CONFLICT") as conflict:
        with session.begin_nested():
            service.update_draft(
                session,
                draft["id"],
                UpdateDraft(
                    config=config(name="不得覆盖"),
                    expected_revision=1,
                    idempotency_key=key(),
                ),
            )
    assert conflict.value.revision == 2
    assert service.get_draft(session, draft["id"]).config["name"] == "更晚的用户输入"
    assert service.get_release(session, release["id"]).config["name"] != "更晚的用户输入"


def test_reusing_idempotency_key_with_different_payload_or_operation_is_conflict(workspace):
    session, _, _ = workspace
    request = CreateDraft(config=config(), idempotency_key=key())
    draft = service.create_draft(session, request)
    for action in (
        lambda: service.create_draft(session, request.model_copy(update={"config": config()})),
        lambda: service.validate_draft(
            session,
            draft["id"],
            RevisionCommand(
                expected_revision=1,
                idempotency_key=request.idempotency_key,
            ),
        ),
    ):
        with pytest.raises(service.StrategyConflict, match="IDEMPOTENCY_CONFLICT"):
            with session.begin_nested():
                action()


@pytest.mark.parametrize(
    "updates,code",
    [
        ({"parameters": {"fast_period": 20, "slow_period": 5}}, "PERIODS_INVALID"),
        ({"minimum_history": 2}, "HISTORY_TOO_SHORT"),
        ({"instrument_ids": ["UNKNOWN"]}, "INSTRUMENT_NOT_FOUND"),
        ({"risk": {"max_position_weight": "0.9", "min_cash_weight": "0.5"}}, "RISK_LIMITS_INVALID"),
        ({"timing": {"delay_minutes": 120, "deadline_minutes": 60}}, "SCHEDULE_WINDOW_INVALID"),
    ],
)
def test_invalid_semantics_remain_editable_drafts_with_reasons(workspace, updates, code):
    session, _, _ = workspace
    draft = service.create_draft(
        session, CreateDraft(config=config(**updates), idempotency_key=key())
    )
    checked = service.validate_draft(
        session,
        draft["id"],
        RevisionCommand(
            expected_revision=1,
            idempotency_key=key(),
        ),
    )
    assert checked["status"] == "draft"
    assert not checked["validation"]["passed"]
    assert code in [item["code"] for item in checked["validation"]["errors"]]
    with pytest.raises(service.StrategyConflict, match="VALIDATION_REQUIRED"):
        with session.begin_nested():
            service.publish_draft(
                session,
                draft["id"],
                RevisionCommand(
                    expected_revision=1,
                    idempotency_key=key(),
                ),
            )


def test_new_release_and_copy_preserve_original_artifact_and_database_forbids_rewrite(workspace):
    session, _, _ = workspace
    draft, first = published(session)
    copied = service.copy_release(session, first["id"], CopyRelease(idempotency_key=key()))
    assert copied["origin_release_id"] == first["id"] and copied["status"] == "draft"
    saved = service.update_draft(
        session,
        draft["id"],
        UpdateDraft(
            config=config(parameters={"fast_period": 3, "slow_period": 15}),
            expected_revision=1,
            idempotency_key=key(),
        ),
    )
    service.validate_draft(
        session, draft["id"], RevisionCommand(expected_revision=2, idempotency_key=key())
    )
    second = service.publish_draft(
        session, draft["id"], RevisionCommand(expected_revision=2, idempotency_key=key())
    )
    assert second["version"] == 2 and second["strategy_version_id"] != first["strategy_version_id"]
    assert second["config_hash"] != first["config_hash"]
    assert service.get_release(session, first["id"]).config == first["config"]
    assert saved["revision"] == 2
    for statement in (
        "UPDATE strategy_releases SET code_hash = code_hash WHERE id = :id",
        "DELETE FROM strategy_releases WHERE id = :id",
    ):
        with pytest.raises(DBAPIError, match="immutable research history"):
            with session.begin_nested():
                session.execute(text(statement), {"id": first["id"]})


@pytest.mark.parametrize(
    ("source_approved", "reason"),
    [(False, "SOURCE_NOT_VERIFIED"), (True, "STRATEGY_WORKER_NOT_ONLINE")],
)
def test_explicit_running_intent_is_blocked_and_pause_is_preserved(
    workspace, monkeypatch, source_approved, reason
):
    if not source_approved:
        monkeypatch.setattr(source_policy, "REAL_SOURCE_APPROVALS", {})
    session, _, _ = workspace
    _, release = published(session, template=1)
    mode = "fixture" if release["config"]["instrument_ids"][0].startswith("TEST:") else "real"
    # Other integration cases may legitimately leave a successful global scan.
    # This case specifically exercises an offline worker; isolate only its mode
    # heartbeat and its new release's evidence within the rolled-back workspace.
    isolated_keys = (
        f"registered_observation_scan.{mode}",
        *observation_views.metadata_keys(release["id"]).values(),
    )
    session.execute(delete(PlatformMetadata).where(PlatformMetadata.key.in_(isolated_keys)))
    assert not session.scalar(
        select(func.count())
        .select_from(PlatformMetadata)
        .where(PlatformMetadata.key.in_(isolated_keys))
    )
    intent = InstanceCommand(expected_revision=1, idempotency_key=key(), desired_state="running")
    running = service.change_instance(session, release["id"], intent)
    assert running["desired_state"] == "running"
    assert running["actual_state"] == "blocked" and running["reason_code"] == reason
    assert service.change_instance(session, release["id"], intent) == running
    pause = service.change_instance(
        session,
        release["id"],
        InstanceCommand(
            expected_revision=2,
            idempotency_key=key(),
            desired_state="paused",
        ),
    )
    assert pause["actual_state"] == pause["desired_state"] == "paused"
    assert pause["reason_code"] is None
    with pytest.raises(service.StrategyConflict, match="REVISION_CONFLICT"):
        with session.begin_nested():
            service.change_instance(
                session,
                release["id"],
                InstanceCommand(
                    expected_revision=1,
                    idempotency_key=key(),
                    desired_state="running",
                ),
            )


def test_registry_code_change_requires_revalidation_before_publication(workspace, monkeypatch):
    session, _, _ = workspace
    draft = service.create_draft(session, CreateDraft(config=config(), idempotency_key=key()))
    service.validate_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
    )
    monkeypatch.setattr(service, "CODE_HASH", "f" * 64 if CODE_HASH != "f" * 64 else "e" * 64)
    with pytest.raises(service.StrategyConflict, match="VALIDATION_REQUIRED"):
        with session.begin_nested():
            service.publish_draft(
                session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
            )


def test_service_transaction_failure_leaves_no_half_saved_draft_or_command(workspace):
    session, _, _ = workspace
    token = key()
    with pytest.raises(RuntimeError):
        with session.begin_nested():
            draft = service.create_draft(
                session, CreateDraft(config=config(), idempotency_key=token)
            )
            raise RuntimeError("rollback surrounding business transaction")
    assert session.get(StrategyDraft, draft["id"]) is None
    assert (
        session.scalar(
            text("SELECT count(*) FROM strategy_commands WHERE key=:key"), {"key": token}
        )
        == 0
    )


def test_actual_http_lifecycle_contract_uses_savepoints_for_test_isolation(workspace, monkeypatch):
    _, connection, engine = workspace
    app = FastAPI()
    app.state.engine = engine
    app.include_router(strategy_routes.router, prefix="/api/v1")
    original_session = Session
    monkeypatch.setattr(
        strategy_routes,
        "Session",
        lambda _: original_session(
            bind=connection,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
        ),
    )
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        path = "/api/v1/strategies"
        response = client.post(
            path + "/drafts",
            json={"config": config().model_dump(mode="json"), "idempotency_key": key()},
        )
        assert response.status_code == 200
        draft = response.json()
        assert client.get(path + "/drafts/" + draft["id"]).json() == draft
        assert client.post(
            path + f"/drafts/{draft['id']}/validate",
            json={"expected_revision": 1, "idempotency_key": key()},
        ).json()["validation"]["passed"]
        published = client.post(
            path + f"/drafts/{draft['id']}/publish",
            json={"expected_revision": 1, "idempotency_key": key()},
        )
        assert published.status_code == 200
        release = published.json()
        assert client.get(path + "/releases/" + release["id"]).json() == release
        assert (
            release
            in client.get(path + "/releases", params={"draft_id": draft["id"]}).json()["items"]
        )
        assert client.get(path + "/drafts", params={"limit": 101}).status_code == 422
        assert (
            client.patch(
                path + "/drafts/" + draft["id"],
                json={
                    "config": config().model_dump(mode="json"),
                    "expected_revision": 99,
                    "idempotency_key": key(),
                },
            ).json()["detail"]["current_revision"]
            == 1
        )


def test_concurrent_commands_and_publish_produce_one_release_and_no_lost_update(database):
    # This committed concurrency case leaves only uniquely named test-owned audit records
    # in the dedicated test DB; immutable release history is intentionally not deleted.
    create = CreateDraft(config=config(), idempotency_key=key())

    def create_once(_):
        with Session(database) as session, session.begin():
            return service.create_draft(session, create)

    with ThreadPoolExecutor(max_workers=2) as pool:
        drafts = list(pool.map(create_once, range(2)))
    assert drafts[0] == drafts[1]
    draft = drafts[0]

    def update_once(i):
        try:
            with Session(database) as session, session.begin():
                return service.update_draft(
                    session,
                    draft["id"],
                    UpdateDraft(
                        config=config(name=f"TEST concurrent {i}"),
                        expected_revision=1,
                        idempotency_key=key(),
                    ),
                )
        except service.StrategyConflict as failure:
            return failure.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        updated = list(pool.map(update_once, range(2)))
    assert sum(isinstance(item, dict) for item in updated) == 1
    assert "REVISION_CONFLICT" in updated
    with Session(database) as session, session.begin():
        service.validate_draft(
            session, draft["id"], RevisionCommand(expected_revision=2, idempotency_key=key())
        )

    def publish_once(_):
        with Session(database) as session, session.begin():
            return service.publish_draft(
                session, draft["id"], RevisionCommand(expected_revision=2, idempotency_key=key())
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        releases = list(pool.map(publish_once, range(2)))
    assert releases[0]["id"] == releases[1]["id"]
    with Session(database) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(StrategyRelease)
                .where(StrategyRelease.draft_id == draft["id"])
            )
            == 1
        )


def test_archive_metadata_is_idempotent_versioned_and_does_not_edit_release_or_running_intent(
    workspace,
):
    session, _, _ = workspace
    _, original = published(session)
    running = service.change_instance(
        session,
        original["id"],
        InstanceCommand(
            expected_revision=1,
            idempotency_key=key(),
            desired_state="running",
        ),
    )
    request = VisibilityCommand(archived=True, expected_revision=1, idempotency_key=key())
    archived = service.change_visibility(session, original["id"], request)
    assert archived["archived"] and archived["revision"] == 2
    assert service.change_visibility(session, original["id"], request) == archived
    after = service.release_dict(session, service.get_release(session, original["id"]))
    assert after["config"] == original["config"]
    assert after["code_hash"] == original["code_hash"]
    assert after["config_hash"] == original["config_hash"]
    assert after["published_at"] == original["published_at"]
    assert after["instance"] == running
    with pytest.raises(service.StrategyConflict, match="REVISION_CONFLICT"):
        with session.begin_nested():
            service.change_visibility(
                session,
                original["id"],
                VisibilityCommand(
                    archived=False,
                    expected_revision=1,
                    idempotency_key=key(),
                ),
            )
    restored = service.change_visibility(
        session,
        original["id"],
        VisibilityCommand(
            archived=False,
            expected_revision=2,
            idempotency_key=key(),
        ),
    )
    assert not restored["archived"] and restored["revision"] == 3


def test_http_archived_versions_are_hidden_by_default_but_readable_and_copyable(
    workspace, monkeypatch
):
    _, connection, engine = workspace
    app = FastAPI()
    app.state.engine = engine
    app.include_router(strategy_routes.router, prefix="/api/v1")
    original_session = Session
    monkeypatch.setattr(
        strategy_routes,
        "Session",
        lambda _: original_session(
            bind=connection,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
        ),
    )
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        path = "/api/v1/strategies"
        draft = client.post(
            path + "/drafts",
            json={
                "config": config().model_dump(mode="json"),
                "idempotency_key": key(),
            },
        ).json()
        client.post(
            path + f"/drafts/{draft['id']}/validate",
            json={
                "expected_revision": 1,
                "idempotency_key": key(),
            },
        )
        release = client.post(
            path + f"/drafts/{draft['id']}/publish",
            json={
                "expected_revision": 1,
                "idempotency_key": key(),
            },
        ).json()
        archived = client.put(
            path + f"/releases/{release['id']}/visibility",
            json={
                "expected_revision": 1,
                "idempotency_key": key(),
                "archived": True,
            },
        )
        assert archived.status_code == 200 and archived.json()["archived"]
        assert (
            client.get(path + "/releases", params={"draft_id": draft["id"]}).json()["items"] == []
        )
        included = client.get(
            path + "/releases",
            params={
                "draft_id": draft["id"],
                "include_archived": True,
            },
        ).json()["items"]
        assert included[0]["id"] == release["id"] and included[0]["archived"]
        assert client.get(path + f"/releases/{release['id']}").status_code == 200
        copied = client.post(
            path + f"/releases/{release['id']}/copy", json={"idempotency_key": key()}
        )
        assert copied.status_code == 200 and copied.json()["origin_release_id"] == release["id"]
