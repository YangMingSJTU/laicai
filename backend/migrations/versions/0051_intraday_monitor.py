"""Independent minute-monitor observations, rules and confirmed command receipts."""

from alembic import op

revision = "0051_intraday_monitor"
down_revision = "0050_sensitive_access"
branch_labels = None
depends_on = None

UPGRADE_SQL = """
CREATE TABLE intraday_quotes (
    id varchar(64) PRIMARY KEY CHECK(id ~ '^[0-9a-f]{64}$'),
    source_key varchar(64) NOT NULL CHECK(source_key ~ '^[0-9a-f]{64}$'),
    source_id varchar(64) NOT NULL,
    instrument_id varchar(64) NOT NULL,
    quote_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL,
    payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
    CONSTRAINT uq_intraday_quotes_source_key UNIQUE(source_key,instrument_id,quote_at),
    CONSTRAINT ck_intraday_quote_times CHECK(isfinite(quote_at) AND isfinite(received_at)
                                           AND quote_at<=received_at),
    CONSTRAINT ck_intraday_quote_payload_size CHECK(octet_length(payload::text)<=4096)
);
CREATE INDEX ix_intraday_quotes_instrument_clock ON intraday_quotes(instrument_id,quote_at);
CREATE TABLE intraday_rules (
    id varchar(36) PRIMARY KEY,
    version integer NOT NULL CHECK(version>=1),
    instrument_id varchar(64) NOT NULL,
    enabled boolean NOT NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
    last_quote_id varchar(64) REFERENCES intraday_quotes(id),
    CONSTRAINT ck_intraday_rule_times CHECK(isfinite(created_at) AND isfinite(updated_at)
                                          AND created_at<=updated_at),
    CONSTRAINT ck_intraday_rule_payload_size CHECK(octet_length(payload::text)<=2048)
);
CREATE TABLE intraday_events (
    id varchar(64) PRIMARY KEY CHECK(id ~ '^[0-9a-f]{64}$'),
    rule_id varchar(36) NOT NULL REFERENCES intraday_rules(id),
    quote_id varchar(64) NOT NULL REFERENCES intraday_quotes(id),
    triggered_at timestamptz NOT NULL CHECK(isfinite(triggered_at)),
    payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
    CONSTRAINT uq_intraday_events_rule_id UNIQUE(rule_id,quote_id),
    CONSTRAINT ck_intraday_event_payload_size CHECK(octet_length(payload::text)<=4096)
);
CREATE INDEX ix_intraday_events_clock ON intraday_events(triggered_at,id);
CREATE TABLE intraday_commands (
    request_id varchar(36) PRIMARY KEY,
    request_hash varchar(64) NOT NULL CHECK(request_hash ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL CHECK(isfinite(created_at)),
    payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
    CONSTRAINT ck_intraday_command_payload_size CHECK(octet_length(payload::text)<=4096)
);
CREATE TABLE intraday_runtime (
    id varchar(16) PRIMARY KEY CHECK(id='collector'),
    source_key varchar(64) NOT NULL CHECK(source_key ~ '^[0-9a-f]{64}$'),
    source_id varchar(64),
    checked_at timestamptz NOT NULL CHECK(isfinite(checked_at)),
    status varchar(16) NOT NULL CHECK(status IN ('ready','unavailable')),
    last_error_code varchar(64),
    quote_ids jsonb NOT NULL CHECK(jsonb_typeof(quote_ids)='array'
                                 AND jsonb_array_length(quote_ids)<=32)
);
CREATE UNIQUE INDEX uq_intraday_commands_rule_version
    ON intraday_commands ((payload #>> '{rule,id}'), ((payload #>> '{rule,version}')::integer));

CREATE FUNCTION reject_intraday_history_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'intraday history is immutable';
END;
$$;
CREATE TRIGGER protect_intraday_quotes BEFORE UPDATE OR DELETE ON intraday_quotes
    FOR EACH ROW EXECUTE FUNCTION reject_intraday_history_change();
CREATE TRIGGER protect_intraday_quotes_truncate BEFORE TRUNCATE ON intraday_quotes
    FOR EACH STATEMENT EXECUTE FUNCTION reject_intraday_history_change();
CREATE TRIGGER protect_intraday_events BEFORE UPDATE OR DELETE ON intraday_events
    FOR EACH ROW EXECUTE FUNCTION reject_intraday_history_change();
CREATE TRIGGER protect_intraday_events_truncate BEFORE TRUNCATE ON intraday_events
    FOR EACH STATEMENT EXECUTE FUNCTION reject_intraday_history_change();
CREATE TRIGGER protect_intraday_commands BEFORE UPDATE OR DELETE ON intraday_commands
    FOR EACH ROW EXECUTE FUNCTION reject_intraday_history_change();
CREATE TRIGGER protect_intraday_commands_truncate BEFORE TRUNCATE ON intraday_commands
    FOR EACH STATEMENT EXECUTE FUNCTION reject_intraday_history_change();
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    raise RuntimeError("Immutable monitor history requires an independent retained database")
