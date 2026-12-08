"""Freeze account roles and independently funded benchmark pair policies."""

from alembic import op

revision = "0016_benchmark_pairs"
down_revision = "0015_corporate_actions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE simulation_accounts
            ADD COLUMN role varchar(16) NOT NULL DEFAULT 'strategy';
        ALTER TABLE simulation_accounts ADD CONSTRAINT simulation_account_role
            CHECK(role IN ('strategy', 'benchmark'));
        -- preserve_simulation_opening already protects every field except the
        -- four mutable head fields. No opening, fact or command is rewritten.
        CREATE TABLE simulation_benchmark_pairs (
            id varchar(64) PRIMARY KEY,
            strategy_account_id varchar(36) NOT NULL REFERENCES simulation_accounts(id),
            benchmark_account_id varchar(36) NOT NULL REFERENCES simulation_accounts(id),
            created_at timestamptz NOT NULL, policy jsonb NOT NULL,
            policy_hash varchar(64) NOT NULL,
            CONSTRAINT benchmark_pair_strategy UNIQUE(strategy_account_id),
            CONSTRAINT benchmark_pair_benchmark UNIQUE(benchmark_account_id),
            CONSTRAINT benchmark_pair_roles CHECK(strategy_account_id <> benchmark_account_id),
            CONSTRAINT benchmark_pair_json CHECK(jsonb_typeof(policy) = 'object'),
            CONSTRAINT benchmark_pair_hashes
                CHECK(id ~ '^[0-9a-f]{64}$' AND policy_hash ~ '^[0-9a-f]{64}$')
        );
        CREATE TRIGGER immutable_benchmark_pair BEFORE UPDATE OR DELETE
            ON simulation_benchmark_pairs
            FOR EACH ROW EXECUTE FUNCTION reject_immutable_rewrite();
        CREATE FUNCTION validate_simulation_benchmark_pair() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            strategy simulation_accounts%ROWTYPE;
            benchmark simulation_accounts%ROWTYPE;
            plan jsonb;
        BEGIN
            SELECT * INTO strategy FROM simulation_accounts WHERE id = NEW.strategy_account_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'benchmark pair requires its strategy account';
            END IF;
            SELECT * INTO benchmark FROM simulation_accounts WHERE id = NEW.benchmark_account_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'benchmark pair requires its benchmark account';
            END IF;
            IF strategy.role <> 'strategy' OR benchmark.role <> 'benchmark'
                OR strategy.id = benchmark.id
                OR strategy.created_at <> NEW.created_at OR benchmark.created_at <> NEW.created_at
                OR strategy.currency <> benchmark.currency
                OR strategy.instrument_id <> benchmark.instrument_id
                OR strategy.initial_cash <> benchmark.initial_cash
                OR strategy.release_id <> benchmark.release_id
                OR strategy.data_mode <> 'fixture' OR benchmark.data_mode <> 'fixture'
                OR strategy.instrument_id NOT LIKE 'TEST:%'
                OR benchmark.instrument_id NOT LIKE 'TEST:%' THEN
                RAISE EXCEPTION 'benchmark pair requires matching independent account openings';
            END IF;
            IF NOT COALESCE(
                strategy.binding->>'role' = 'strategy'
                AND benchmark.binding->>'role' = 'benchmark'
                AND strategy.binding->>'pair_id' = NEW.id
                AND benchmark.binding->>'pair_id' = NEW.id
                AND jsonb_typeof(strategy.binding->'rules') = 'object'
                AND jsonb_typeof(benchmark.binding->'rules') = 'object'
                AND strategy.binding->'rules' = benchmark.binding->'rules', FALSE) THEN
                RAISE EXCEPTION 'benchmark pair requires frozen roles, pair identity and rules';
            END IF;
            IF NOT COALESCE(
                jsonb_typeof(NEW.policy) = 'object'
                AND NEW.policy ?& ARRAY[
                    'contract', 'strategy_binding_hash', 'benchmark_binding_hash', 'plan']
                AND NEW.policy - ARRAY[
                    'contract', 'strategy_binding_hash', 'benchmark_binding_hash', 'plan'] = '{}'
                AND NEW.policy->>'contract' = 'benchmark-pair/v1'
                AND jsonb_typeof(NEW.policy->'strategy_binding_hash') = 'string'
                AND jsonb_typeof(NEW.policy->'benchmark_binding_hash') = 'string'
                AND NEW.policy->>'strategy_binding_hash' = strategy.binding_hash
                AND NEW.policy->>'benchmark_binding_hash' = benchmark.binding_hash
                AND jsonb_typeof(NEW.policy->'plan') = 'object'
                AND NEW.policy->'plan' <> '{}'
                AND NEW.policy->'plan' = benchmark.binding->'benchmark'->'plan', FALSE) THEN
                RAISE EXCEPTION 'benchmark policy must bind both openings and its frozen plan';
            END IF;
            plan := NEW.policy->'plan';
            IF NOT COALESCE(
                plan ?& ARRAY[
                    'contract', 'policy', 'instrument_id', 'currency', 'created_at', 'rules',
                    'calendar', 'opens_at', 'closes_at', 'cutoff_at', 'quantity', 'cash_budget',
                    'reference', 'proof']
                AND plan - ARRAY[
                    'contract', 'policy', 'instrument_id', 'currency', 'created_at', 'rules',
                    'calendar', 'opens_at', 'closes_at', 'cutoff_at', 'quantity', 'cash_budget',
                    'reference', 'proof'] = '{}'
                AND plan->>'contract' = 'benchmark-plan/v1'
                AND plan->>'instrument_id' = benchmark.instrument_id
                AND plan->>'currency' = benchmark.currency
                AND plan->'rules' = benchmark.binding->'rules'
                AND jsonb_typeof(plan->'policy') = 'object'
                AND jsonb_typeof(plan->'rules') = 'object'
                AND jsonb_typeof(plan->'calendar') = 'object'
                AND jsonb_typeof(plan->'reference') = 'object'
                AND jsonb_typeof(plan->'proof') = 'object', FALSE)
                OR EXISTS (
                    SELECT 1 FROM unnest(ARRAY[
                        'instrument_id', 'currency', 'created_at', 'opens_at', 'closes_at',
                        'cutoff_at', 'quantity', 'cash_budget']) AS field(name)
                    WHERE jsonb_typeof(plan->field.name) IS DISTINCT FROM 'string'
                ) THEN
                RAISE EXCEPTION 'benchmark plan requires complete typed initial request inputs';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER benchmark_pair_binding BEFORE INSERT ON simulation_benchmark_pairs
            FOR EACH ROW EXECUTE FUNCTION validate_simulation_benchmark_pair();
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM simulation_benchmark_pairs)
                OR EXISTS (
                    SELECT 1 FROM simulation_accounts WHERE role <> 'strategy'
                        OR binding ? 'role' OR binding ? 'pair_id'
                ) THEN
                RAISE EXCEPTION 'cannot discard immutable benchmark or role-bound history';
            END IF;
        END $$;
        DROP TABLE simulation_benchmark_pairs;
        DROP FUNCTION validate_simulation_benchmark_pair();
        ALTER TABLE simulation_accounts DROP CONSTRAINT simulation_account_role;
        ALTER TABLE simulation_accounts DROP COLUMN role;
    """)
