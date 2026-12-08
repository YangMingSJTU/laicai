"""Normal TEST preparation for the real-UTC strategy-overview API acceptance.

Historical clock contexts exist only in this parent preparation process. The
normal server imports none of this module and receives no provider/clock patch.
"""

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from process_database_support import NAME_PATTERN
from resume_fixtures import fixture_rules
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from test_market_strategy_selection_pg import _config
from test_strategy_overview_postgres import _representative

from laicai.execution import accounts
from laicai.execution.models import SimulationAccount, SimulationConfirmationRun, SimulationFact
from laicai.platform.models import ResearchRun
from laicai.research.strategies import service
from laicai.research.strategies.models import StrategyDraft, StrategyRelease
from laicai.research.strategies.schemas import CreateDraft

HEAD = "0046_forward_simulation"
HISTORICAL_CHECK = datetime(2026, 8, 30, 8, 0, 2, tzinfo=UTC)


class OverviewFixtureRejected(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _reject(code):
    raise OverviewFixtureRejected("STRATEGY_OVERVIEW_FIXTURE_" + code)


def _identity(engine):
    """Reject business names before any preparation writes; ownership is parent-held."""
    configured = engine.url.database
    if not isinstance(configured, str) or NAME_PATTERN.fullmatch(configured) is None:
        _reject("DATABASE_INVALID")
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT current_database(),current_user,"
                "shobj_description(d.oid,'pg_database') FROM pg_database d "
                "WHERE d.datname=current_database()"
            )
        ).one()
        revisions = list(
            connection.execute(text("SELECT version_num FROM alembic_version")).scalars()
        )
    if (
        tuple(row[:2]) != (configured, "laicai")
        or not isinstance(row[2], str)
        or re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", row[2]) is None
        or revisions != [HEAD]
    ):
        _reject("DATABASE_INVALID")
    with Session(engine) as session:
        if any(
            session.scalar(select(func.count()).select_from(model)) != 0
            for model in (StrategyDraft, StrategyRelease, SimulationAccount, ResearchRun)
        ):
            _reject("NOT_EMPTY")


def prepare(engine, task) -> dict:
    """Create eight historical releases, an actual-UTC draft and a cash-only account.

    The caller owns a fresh migrated database, closes its preparation task pool,
    and seals the whole catalog before starting the normal API. No scan/Worker
    runs at current UTC, so this history must not produce an online claim today.
    """
    started = datetime.now(UTC)
    if started <= HISTORICAL_CHECK + timedelta(days=1):
        _reject("CLOCK_INVALID")
    _identity(engine)
    parent = SimpleNamespace(engine=engine, task=task, clock=[HISTORICAL_CHECK])
    historical = _representative(parent)
    # _representative's historical contexts have all exited at this point.
    config = _config(
        historical.batch.instrument_id,
        name="TEST 未发布编辑草稿 · 正常服务联验",
        hypothesis="显式合成历史，只核对版本总览和未保存输入；不代表真实行情、在线调度或交易许可。",
    )
    with Session(engine) as session, session.begin():
        editor = service.create_draft(
            session,
            CreateDraft(config=config, idempotency_key="overview-live-draft-" + uuid4().hex),
        )
        cash = accounts.open_account(
            session,
            release_id=historical.first["id"],
            initial_cash=Decimal("100000"),
            rules=fixture_rules(),
            key="overview-live-cash-" + uuid4().hex,
            test_scope=True,
        )
        account = session.get(SimulationAccount, cash["id"])
        if (
            account is None
            or account.role != "strategy"
            or account.revision != 0
            or account.archived is not False
            or session.scalar(select(func.count()).select_from(SimulationFact)) != 0
            or cash["orders"] != []
            or session.scalar(select(func.count()).select_from(SimulationConfirmationRun)) != 0
        ):
            _reject("CASH_ACCOUNT_INVALID")
    completed = datetime.now(UTC)
    if (
        completed < started
        or not started <= datetime.fromisoformat(editor["created_at"]) <= completed
    ):
        _reject("CLOCK_INVALID")
    return {
        "editor": editor,
        "targets": {
            "first_release_id": historical.first["id"],
            "second_release_id": historical.second["id"],
            "momentum_release_id": historical.momentum["id"],
            "archived_release_id": historical.archived["id"],
        },
        "instrument_id": historical.batch.instrument_id,
        "cash_account_id": cash["id"],
    }
