"""Display-only stock facts and exact source-collection receipts."""

from alembic import op

revision = "0033_stock_profiles"
down_revision = "0032_fund_profiles"
branch_labels = None
depends_on = None

UPGRADE_SQL = """
INSERT INTO instruments
    (id,symbol,venue,name,asset_type,currency,timezone,verification_status,capabilities)
VALUES (
    'XSHG:600519','600519','XSHG','贵州茅台','stock','CNY','Asia/Shanghai','unverified',
    '{"profile":{"status":"not_connected","reason_code":"STOCK_PROFILE_NOT_COLLECTED",
    "reason":"尚未收取已核验的股票资料；不以ETF行情或演示数据补齐。"},
    "daily_bars":{"status":"disabled","reason_code":"STOCK_DAILY_BARS_NOT_APPROVED",
    "reason":"个股行情历史尚未独立核验；股票资料不授予ETF行情许可。"},
    "distributions":{"status":"disabled","reason_code":"STOCK_DISTRIBUTIONS_NOT_APPROVED",
    "reason":"已实施分红仅随股票资料展示；独立完整公司行动覆盖尚未核验。"},
    "research":{"status":"disabled","reason_code":"STOCK_RESEARCH_NOT_APPROVED",
    "reason":"个股研究尚未独立核验；股票资料不授予策略研究许可。"},
    "simulation":{"status":"disabled","reason_code":"STOCK_SIMULATION_NOT_APPROVED",
    "reason":"个股模拟尚未独立核验；股票资料不授予交易或财务入账许可。"}}'::jsonb
) ON CONFLICT DO NOTHING;
CREATE TABLE stock_profile_snapshots (
    id varchar(64) PRIMARY KEY CHECK(id ~ '^[0-9a-f]{64}$'),
    instrument_id varchar(64) NOT NULL REFERENCES instruments(id)
        CHECK(instrument_id = 'XSHG:600519'),
    received_at timestamptz NOT NULL,
    payload jsonb NOT NULL CHECK(jsonb_typeof(payload) = 'object'),
    UNIQUE(id,instrument_id)
);
CREATE TABLE stock_profile_receipts (
    id varchar(64) PRIMARY KEY CHECK(id ~ '^[0-9a-f]{64}$'),
    instrument_id varchar(64) NOT NULL REFERENCES instruments(id)
        CHECK(instrument_id = 'XSHG:600519'),
    snapshot_id varchar(64) NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal > 0),
    received_at timestamptz NOT NULL,
    payload jsonb NOT NULL CHECK(jsonb_typeof(payload) = 'object'),
    UNIQUE(instrument_id,ordinal),
    FOREIGN KEY(snapshot_id,instrument_id)
        REFERENCES stock_profile_snapshots(id,instrument_id)
);
CREATE FUNCTION reject_stock_profile_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'stock profile history is immutable'; END $$;
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON stock_profile_snapshots
    FOR EACH ROW EXECUTE FUNCTION reject_stock_profile_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON stock_profile_snapshots
    FOR EACH STATEMENT EXECUTE FUNCTION reject_stock_profile_rewrite();
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON stock_profile_receipts
    FOR EACH ROW EXECUTE FUNCTION reject_stock_profile_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON stock_profile_receipts
    FOR EACH STATEMENT EXECUTE FUNCTION reject_stock_profile_rewrite();
"""

DOWNGRADE_SQL = """
LOCK TABLE stock_profile_receipts, stock_profile_snapshots IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM stock_profile_receipts)
       OR EXISTS(SELECT 1 FROM stock_profile_snapshots) THEN
        RAISE EXCEPTION 'cannot discard immutable stock profile history';
    END IF;
END $$;
DROP TABLE stock_profile_receipts;
DROP TABLE stock_profile_snapshots;
DROP FUNCTION reject_stock_profile_rewrite();
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    # Catalog identities may already be referenced by unrelated business history.
    op.execute(DOWNGRADE_SQL)
