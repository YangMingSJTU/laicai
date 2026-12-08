"""Append immutable pair comparison reports without changing either ledger."""

from alembic import op

revision = "0017_comparison_reports"
down_revision = "0016_benchmark_pairs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE account_comparisons (
            id varchar(64) PRIMARY KEY,
            sequence bigint GENERATED ALWAYS AS IDENTITY,
            pair_id varchar(64) NOT NULL REFERENCES simulation_benchmark_pairs(id),
            strategy_watermark bigint NOT NULL, benchmark_watermark bigint NOT NULL,
            start_at timestamptz NOT NULL, end_at timestamptz NOT NULL,
            known_at timestamptz NOT NULL, recorded_at timestamptz NOT NULL,
            inputs jsonb NOT NULL, input_hash varchar(64) NOT NULL,
            manifest jsonb NOT NULL, manifest_hash varchar(64) NOT NULL,
            payload jsonb NOT NULL, payload_hash varchar(64) NOT NULL, status varchar(16) NOT NULL,
            CONSTRAINT comparison_sequence UNIQUE(sequence),
            CONSTRAINT comparison_semantic_identity UNIQUE(pair_id, input_hash, manifest_hash),
            CONSTRAINT comparison_watermarks CHECK(
                strategy_watermark >= 0 AND benchmark_watermark >= 0),
            CONSTRAINT comparison_chronology CHECK(
                start_at <= end_at AND end_at <= known_at AND known_at <= recorded_at),
            CONSTRAINT comparison_status CHECK(status IN ('complete', 'incomplete')),
            CONSTRAINT comparison_json CHECK(
                jsonb_typeof(inputs) = 'object' AND jsonb_typeof(manifest) = 'object'
                AND jsonb_typeof(payload) = 'object'),
            CONSTRAINT comparison_hashes CHECK(
                id ~ '^[0-9a-f]{64}$' AND input_hash ~ '^[0-9a-f]{64}$'
                AND manifest_hash ~ '^[0-9a-f]{64}$' AND payload_hash ~ '^[0-9a-f]{64}$')
        );
        CREATE INDEX ix_account_comparisons_pair_sequence ON account_comparisons(pair_id, sequence);
        CREATE TRIGGER immutable_account_comparison BEFORE UPDATE OR DELETE ON account_comparisons
            FOR EACH ROW EXECUTE FUNCTION reject_immutable_rewrite();
        CREATE FUNCTION validate_account_comparison() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            pair simulation_benchmark_pairs%ROWTYPE;
            strategy simulation_accounts%ROWTYPE;
            benchmark simulation_accounts%ROWTYPE;
            identity jsonb;
            side text;
        BEGIN
            SELECT * INTO pair FROM simulation_benchmark_pairs WHERE id = NEW.pair_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'comparison requires an existing immutable benchmark pair';
            END IF;
            SELECT * INTO strategy FROM simulation_accounts WHERE id = pair.strategy_account_id;
            SELECT * INTO benchmark FROM simulation_accounts WHERE id = pair.benchmark_account_id;
            IF strategy.role <> 'strategy' OR benchmark.role <> 'benchmark'
                OR strategy.id = benchmark.id
                OR strategy.data_mode <> 'fixture' OR benchmark.data_mode <> 'fixture'
                OR strategy.instrument_id NOT LIKE 'TEST:%'
                OR strategy.instrument_id <> benchmark.instrument_id
                OR strategy.currency <> benchmark.currency
                OR strategy.initial_cash <> benchmark.initial_cash
                OR strategy.release_id <> benchmark.release_id
                OR strategy.created_at <> pair.created_at OR benchmark.created_at <> pair.created_at
                OR NEW.start_at <> pair.created_at THEN
                RAISE EXCEPTION 'comparison requires matching fixture openings and their origin';
            END IF;
            IF NOT COALESCE(
                strategy.binding->>'pair_id' = pair.id
                AND benchmark.binding->>'pair_id' = pair.id
                AND strategy.binding->>'role' = 'strategy'
                AND benchmark.binding->>'role' = 'benchmark'
                AND strategy.binding->'rules' = benchmark.binding->'rules'
                AND pair.policy->>'strategy_binding_hash' = strategy.binding_hash
                AND pair.policy->>'benchmark_binding_hash' = benchmark.binding_hash,
                FALSE) THEN
                RAISE EXCEPTION 'comparison pair bindings differ from immutable openings';
            END IF;
            IF (NEW.strategy_watermark > 0 AND NOT EXISTS (
                SELECT 1 FROM account_valuations v
                WHERE v.sequence = NEW.strategy_watermark AND v.account_id = strategy.id
            )) OR (NEW.benchmark_watermark > 0 AND NOT EXISTS (
                SELECT 1 FROM account_valuations v
                WHERE v.sequence = NEW.benchmark_watermark AND v.account_id = benchmark.id
            )) THEN
                RAISE EXCEPTION 'comparison watermarks must belong to the respective accounts';
            END IF;
            IF NOT COALESCE(
                jsonb_typeof(NEW.inputs) = 'object'
                AND NEW.inputs ?& ARRAY[
                    'contract', 'pair', 'heads', 'watermarks', 'calendar', 'points',
                    'valuation_blocks']
                AND NEW.inputs - ARRAY[
                    'contract', 'pair', 'heads', 'watermarks', 'calendar', 'points',
                    'valuation_blocks'] = '{}'
                AND NEW.inputs->>'contract' = 'comparison-input/v1'
                AND jsonb_typeof(NEW.inputs->'heads') = 'object'
                AND (NEW.inputs->'heads') ?& ARRAY['strategy', 'benchmark']
                AND (NEW.inputs->'heads') - ARRAY['strategy', 'benchmark'] = '{}'
                AND jsonb_typeof(NEW.inputs->'watermarks') = 'object'
                AND (NEW.inputs->'watermarks') ?& ARRAY['strategy', 'benchmark']
                AND (NEW.inputs->'watermarks') - ARRAY['strategy', 'benchmark'] = '{}'
                AND jsonb_typeof(NEW.inputs->'valuation_blocks') = 'object'
                AND (NEW.inputs->'valuation_blocks') ?& ARRAY['strategy', 'benchmark']
                AND (NEW.inputs->'valuation_blocks') - ARRAY['strategy', 'benchmark'] = '{}'
                AND jsonb_typeof(NEW.inputs->'valuation_blocks'->'strategy') IN ('null', 'object')
                AND jsonb_typeof(NEW.inputs->'valuation_blocks'->'benchmark') IN ('null', 'object')
                AND jsonb_typeof(NEW.inputs->'calendar') = 'object'
                AND NEW.inputs->'calendar'->>'contract' = 'comparison-calendar/v1'
                AND jsonb_typeof(NEW.inputs->'points') = 'array', FALSE) THEN
                RAISE EXCEPTION 'comparison requires its complete typed frozen input envelope';
            END IF;
            FOREACH side IN ARRAY ARRAY['strategy', 'benchmark'] LOOP
                IF NOT COALESCE(
                    jsonb_typeof(NEW.inputs->'heads'->side) = 'object'
                    AND (NEW.inputs->'heads'->side) ?& ARRAY['revision', 'state_hash']
                    AND (NEW.inputs->'heads'->side) - ARRAY['revision', 'state_hash'] = '{}'
                    AND jsonb_typeof(NEW.inputs->'heads'->side->'revision') = 'number'
                    AND (NEW.inputs->'heads'->side->>'revision') ~ '^[0-9]+$'
                    AND jsonb_typeof(NEW.inputs->'heads'->side->'state_hash') = 'string'
                    AND (NEW.inputs->'heads'->side->>'state_hash') ~ '^[0-9a-f]{64}$'
                    AND jsonb_typeof(NEW.inputs->'watermarks'->side) = 'number'
                    AND (NEW.inputs->'watermarks'->>side) ~ '^[0-9]+$', FALSE) THEN
                    RAISE EXCEPTION 'comparison heads and watermarks require exact typed fields';
                END IF;
            END LOOP;
            IF (NEW.inputs->'watermarks'->>'strategy')::numeric <> NEW.strategy_watermark
                OR (NEW.inputs->'watermarks'->>'benchmark')::numeric <> NEW.benchmark_watermark THEN
                RAISE EXCEPTION 'comparison input watermarks differ from their stored columns';
            END IF;
            IF EXISTS (
                SELECT 1 FROM jsonb_array_elements(NEW.inputs->'points') point(value)
                WHERE NOT COALESCE(
                    jsonb_typeof(point.value) = 'object'
                    AND point.value ?& ARRAY['as_of', 'strategy', 'benchmark']
                    AND point.value - ARRAY['as_of', 'strategy', 'benchmark'] = '{}'
                    AND jsonb_typeof(point.value->'as_of') = 'string'
                    AND jsonb_typeof(point.value->'strategy') IN ('object', 'null')
                    AND jsonb_typeof(point.value->'benchmark') IN ('object', 'null'), FALSE)
            ) THEN
                RAISE EXCEPTION 'comparison points require both account slots even when missing';
            END IF;
            identity := NEW.inputs->'pair';
            IF NOT COALESCE(
                jsonb_typeof(NEW.inputs) = 'object'
                AND NEW.inputs->>'contract' = 'comparison-input/v1'
                AND jsonb_typeof(identity) = 'object'
                AND identity ?& ARRAY[
                    'id', 'strategy_account_id', 'benchmark_account_id', 'instrument_id',
                    'currency', 'initial_cash', 'created_at', 'strategy_binding_hash',
                    'benchmark_binding_hash', 'policy_hash']
                AND identity - ARRAY[
                    'id', 'strategy_account_id', 'benchmark_account_id', 'instrument_id',
                    'currency', 'initial_cash', 'created_at', 'strategy_binding_hash',
                    'benchmark_binding_hash', 'policy_hash'] = '{}'
                AND identity->>'id' = pair.id
                AND identity->>'strategy_account_id' = strategy.id
                AND identity->>'benchmark_account_id' = benchmark.id
                AND identity->>'instrument_id' = strategy.instrument_id
                AND identity->>'currency' = strategy.currency
                AND identity->>'strategy_binding_hash' = strategy.binding_hash
                AND identity->>'benchmark_binding_hash' = benchmark.binding_hash
                AND identity->>'policy_hash' = pair.policy_hash,
                FALSE)
                OR EXISTS (
                    SELECT 1 FROM unnest(ARRAY[
                        'id', 'strategy_account_id', 'benchmark_account_id', 'instrument_id',
                        'currency', 'initial_cash', 'created_at', 'strategy_binding_hash',
                        'benchmark_binding_hash', 'policy_hash']) field(name)
                    WHERE jsonb_typeof(identity->field.name) IS DISTINCT FROM 'string'
                ) THEN
                RAISE EXCEPTION 'comparison inputs must bind both immutable account openings';
            END IF;
            IF (identity->>'initial_cash') !~ '^[0-9]+([.][0-9]+)?$'
                OR (identity->>'initial_cash')::numeric <> strategy.initial_cash
                OR (identity->>'created_at')::timestamptz <> pair.created_at THEN
                RAISE EXCEPTION 'comparison initial capital or creation time differs';
            END IF;
            IF NOT COALESCE(
                jsonb_typeof(NEW.payload) = 'object'
                AND NEW.payload->>'contract' = 'account-comparison/v1'
                AND NEW.payload->>'report_id' = NEW.id
                AND NEW.payload->>'pair_id' = NEW.pair_id
                AND NEW.payload->>'status' = NEW.status, FALSE)
                OR EXISTS (
                    SELECT 1 FROM unnest(ARRAY[
                        'contract', 'report_id', 'pair_id', 'start_at', 'end_at',
                        'known_at', 'published_at', 'status']) field(name)
                    WHERE jsonb_typeof(NEW.payload->field.name) IS DISTINCT FROM 'string'
                ) THEN
                RAISE EXCEPTION 'comparison payload metadata must match its stored envelope';
            END IF;
            IF (NEW.payload->>'start_at')::timestamptz <> NEW.start_at
                OR (NEW.payload->>'end_at')::timestamptz <> NEW.end_at
                OR (NEW.payload->>'known_at')::timestamptz <> NEW.known_at
                OR (NEW.payload->>'published_at')::timestamptz <> NEW.recorded_at THEN
                RAISE EXCEPTION 'comparison payload timestamps must match its stored envelope';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER account_comparison_binding BEFORE INSERT ON account_comparisons
            FOR EACH ROW EXECUTE FUNCTION validate_account_comparison();
        CREATE TABLE comparison_jobs (
            pair_id varchar(64) PRIMARY KEY REFERENCES simulation_benchmark_pairs(id),
            last_strategy_revision integer, last_benchmark_revision integer,
            last_strategy_valuation_sequence bigint, last_benchmark_valuation_sequence bigint,
            last_input_hash varchar(64),
            last_report_id varchar(64) REFERENCES account_comparisons(id),
            next_check_at timestamptz NOT NULL, last_checked_at timestamptz,
            status varchar(16) NOT NULL, reason_code varchar(64),
            CONSTRAINT comparison_job_revisions CHECK(
                (last_strategy_revision IS NULL OR last_strategy_revision >= 0)
                AND (last_benchmark_revision IS NULL OR last_benchmark_revision >= 0)),
            CONSTRAINT comparison_job_sequences CHECK(
                (last_strategy_valuation_sequence IS NULL OR last_strategy_valuation_sequence >= 0)
                AND (last_benchmark_valuation_sequence IS NULL
                    OR last_benchmark_valuation_sequence >= 0)),
            CONSTRAINT comparison_job_status CHECK(
                status IN ('waiting', 'ready', 'incomplete', 'blocked')),
            CONSTRAINT comparison_job_chronology CHECK(
                last_checked_at IS NULL OR last_checked_at <= next_check_at),
            CONSTRAINT comparison_job_hash CHECK(
                last_input_hash IS NULL OR last_input_hash ~ '^[0-9a-f]{64}$')
        );
        CREATE INDEX ix_comparison_jobs_due ON comparison_jobs(next_check_at, pair_id);
        CREATE FUNCTION validate_comparison_job_report() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND NEW.pair_id IS DISTINCT FROM OLD.pair_id THEN
                RAISE EXCEPTION 'comparison job pair identity is fixed';
            END IF;
            IF NEW.last_report_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM account_comparisons c WHERE c.id = NEW.last_report_id
                    AND c.pair_id = NEW.pair_id
            ) THEN
                RAISE EXCEPTION 'comparison job report must belong to its pair';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER comparison_job_report BEFORE INSERT OR UPDATE ON comparison_jobs
            FOR EACH ROW EXECUTE FUNCTION validate_comparison_job_report();
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM account_comparisons) THEN
                RAISE EXCEPTION 'cannot discard immutable comparison report history';
            END IF;
        END $$;
        DROP TABLE comparison_jobs;
        DROP FUNCTION validate_comparison_job_report();
        DROP TABLE account_comparisons;
        DROP FUNCTION validate_account_comparison();
    """)
