"""Mode-bound current forward experiments, without approving any real source."""

import importlib.util
from pathlib import Path

from alembic import op

revision = "0046_forward_simulation"
down_revision = "0045_stock_cash_evidence"
branch_labels = None
depends_on = None

_TABLES = (
    (
        "simulation_accounts",
        "simulation_fixture_only",
        "ck_simulation_accounts_simulation_mode_identity",
    ),
    (
        "simulation_open_evidence",
        "simulation_open_fixture_only",
        "ck_simulation_open_evidence_simulation_open_mode_identity",
    ),
    (
        "simulation_action_evidence",
        "action_evidence_fixture",
        "ck_simulation_action_evidence_action_evidence_mode_identity",
    ),
)
MODE_CHECK = (
    "(data_mode = 'fixture' AND instrument_id LIKE 'TEST:%') OR "
    "(data_mode = 'real' AND instrument_id NOT LIKE 'TEST:%')"
)


def _contexts():
    path = Path(__file__).resolve().parents[1] / "forward_simulation_source_contexts.py"
    spec = importlib.util.spec_from_file_location("forward_simulation_source_contexts", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _pairs():
    path = Path(__file__).resolve().parents[1] / "forward_simulation_pair_triggers.py"
    spec = importlib.util.spec_from_file_location("forward_simulation_pair_triggers", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def upgrade():
    for table, previous, current in _TABLES:
        # Earlier DDL used exact unprefixed names. Do not let the current naming
        # convention silently rewrite the names of those already-existing checks.
        op.drop_constraint(op.f(previous), table, type_="check")
        op.create_check_constraint(op.f(current), table, MODE_CHECK)
    for sql in _contexts().UPGRADE_SQL:
        op.execute(sql)
    for sql in _pairs().UPGRADE_SQL:
        op.execute(sql)


def downgrade():
    # Do not discard or relabel real immutable history to make a downgrade fit.
    op.execute(
        "LOCK TABLE simulation_accounts, simulation_open_evidence, "
        "simulation_action_evidence IN ACCESS EXCLUSIVE MODE"
    )
    op.execute("""
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM simulation_accounts WHERE data_mode <> 'fixture')
       OR EXISTS(SELECT 1 FROM simulation_open_evidence WHERE data_mode <> 'fixture')
       OR EXISTS(SELECT 1 FROM simulation_action_evidence WHERE data_mode <> 'fixture') THEN
        RAISE EXCEPTION 'cannot downgrade real immutable simulation history';
    END IF;
END $$;
""")
    op.execute(_pairs().DOWNGRADE_GUARD_SQL)
    for sql in _pairs().DOWNGRADE_SQL:
        op.execute(sql)
    for sql in _contexts().DOWNGRADE_SQL:
        op.execute(sql)
    for table, previous, current in reversed(_TABLES):
        op.drop_constraint(op.f(current), table, type_="check")
        op.create_check_constraint(
            op.f(previous), table, "data_mode = 'fixture' AND instrument_id LIKE 'TEST:%'"
        )
