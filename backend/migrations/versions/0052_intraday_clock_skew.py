"""Version new clock-tolerant facts without rewriting original monitor history."""

from alembic import op

revision = "0052_intraday_clock_skew"
down_revision = "0051_intraday_monitor"
branch_labels = None
depends_on = None

UPGRADE_SQL = """
ALTER TABLE intraday_quotes ADD COLUMN clock_policy varchar(40);
ALTER TABLE intraday_quotes ADD CONSTRAINT ck_intraday_quote_clock_policy
    CHECK(clock_policy IS NULL OR clock_policy='source-clock-skew-60s/v1');
ALTER TABLE intraday_quotes DROP CONSTRAINT ck_intraday_quote_times;
ALTER TABLE intraday_quotes ADD CONSTRAINT ck_intraday_quote_times
    CHECK(isfinite(quote_at) AND isfinite(received_at) AND
      CASE WHEN clock_policy IS NULL THEN quote_at<=received_at
           ELSE quote_at<=received_at+interval '60 seconds' END);
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    raise RuntimeError("Clock-versioned immutable history requires a retained database")
