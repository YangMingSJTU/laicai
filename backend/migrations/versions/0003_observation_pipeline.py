"""Immutable source revisions, calendar snapshots and published MA observations."""

from alembic import op

revision = "0003_observation_pipeline"
down_revision = "0002_catalog_watchlist"
branch_labels = None
depends_on = None

TABLES = (
    "calendar_snapshots",
    "bar_revisions",
    "strategy_versions",
    "data_snapshots",
    "snapshot_bars",
    "observations",
)


def upgrade() -> None:
    op.execute("""
        CREATE TABLE calendar_snapshots (
            id varchar(64) PRIMARY KEY, venue varchar(16) NOT NULL,
            timezone varchar(64) NOT NULL, data_mode varchar(16) NOT NULL,
            covered_start date NOT NULL, covered_end date NOT NULL,
            as_of timestamptz NOT NULL, verified boolean NOT NULL,
            sessions jsonb NOT NULL, evidence jsonb NOT NULL,
            CHECK (covered_start <= covered_end), CHECK (data_mode IN ('real', 'fixture'))
        )
    """)
    op.execute("""
        CREATE TABLE bar_revisions (
            id varchar(64) PRIMARY KEY,
            instrument_id varchar(64) NOT NULL REFERENCES instruments(id),
            trading_date date NOT NULL, data_mode varchar(16) NOT NULL,
            open numeric(28,10) NOT NULL, high numeric(28,10) NOT NULL,
            low numeric(28,10) NOT NULL, close numeric(28,10) NOT NULL,
            volume numeric(28,10) NOT NULL, turnover numeric(28,10) NOT NULL,
            source_id varchar(128) NOT NULL, source_evidence jsonb NOT NULL,
            normalization_version varchar(64) NOT NULL, price_basis varchar(32) NOT NULL,
            currency varchar(3) NOT NULL, volume_unit varchar(16) NOT NULL,
            raw_hash varchar(64) NOT NULL, content_hash varchar(64) NOT NULL,
            received_at timestamptz NOT NULL, completed_at timestamptz NOT NULL,
            source_published_at timestamptz, revises_id varchar(64) REFERENCES bar_revisions(id),
            UNIQUE (instrument_id, trading_date, content_hash),
            CHECK (data_mode IN ('real', 'fixture')),
            CHECK (open > 0 AND high >= open AND high >= close AND low <= open
                AND low <= close AND low > 0 AND close > 0 AND volume >= 0 AND turnover >= 0)
        )
    """)
    op.execute(
        "CREATE INDEX ix_bar_revisions_identity_date ON bar_revisions(instrument_id, trading_date)"
    )
    op.execute("""
        CREATE TABLE strategy_versions (
            id varchar(64) PRIMARY KEY, code_hash varchar(64) NOT NULL,
            parameters jsonb NOT NULL, output_type varchar(32) NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE data_snapshots (
            id varchar(64) PRIMARY KEY,
            instrument_id varchar(64) NOT NULL REFERENCES instruments(id),
            calendar_id varchar(64) NOT NULL REFERENCES calendar_snapshots(id),
            data_mode varchar(16) NOT NULL, decision_date date NOT NULL,
            cutoff timestamptz NOT NULL, input_hash varchar(64) NOT NULL, quality jsonb NOT NULL,
            CHECK (data_mode IN ('real', 'fixture'))
        )
    """)
    op.execute("""
        CREATE TABLE snapshot_bars (
            snapshot_id varchar(64) NOT NULL REFERENCES data_snapshots(id),
            position integer NOT NULL, bar_id varchar(64) NOT NULL REFERENCES bar_revisions(id),
            PRIMARY KEY (snapshot_id, position), UNIQUE (snapshot_id, bar_id), CHECK (position >= 0)
        )
    """)
    op.execute("""
        CREATE TABLE observations (
            id varchar(64) PRIMARY KEY,
            sequence bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
            instrument_id varchar(64) NOT NULL REFERENCES instruments(id),
            strategy_version_id varchar(64) NOT NULL REFERENCES strategy_versions(id),
            snapshot_id varchar(64) NOT NULL REFERENCES data_snapshots(id),
            input_hash varchar(64) NOT NULL, decision_date date NOT NULL,
            observed_at timestamptz NOT NULL, kind varchar(32) NOT NULL,
            status varchar(32) NOT NULL, reason_code varchar(64),
            ma5 numeric(38,20), ma20 numeric(38,20), run_id varchar(64) NOT NULL,
            attempt integer NOT NULL, revises_id varchar(64) REFERENCES observations(id),
            UNIQUE (instrument_id, strategy_version_id, decision_date, input_hash, kind),
            CHECK (kind IN ('formal', 'initialization', 'backfill', 'revision')),
            CHECK (status IN ('bullish', 'neutral', 'unavailable')), CHECK (attempt >= 1)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_observations_effective_day
            ON observations(instrument_id, strategy_version_id, decision_date)
            WHERE kind IN ('formal', 'initialization')
    """)
    op.execute("""
        CREATE FUNCTION reject_immutable_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'immutable research history cannot be rewritten';
        END;
        $$
    """)
    for table in TABLES:
        op.execute(
            f"CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION reject_immutable_rewrite()"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
    op.execute("DROP FUNCTION reject_immutable_rewrite()")
