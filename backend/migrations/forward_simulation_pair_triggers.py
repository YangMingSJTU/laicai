"""0046 pair/check triggers: retain immutable anchors and bind the current mode.

The original definitions are embedded for downgrade; historical migrations stay
byte-identical. Source authorization remains outside these identity checks.
"""

# Preserve the historical SQL bodies verbatim.
# ruff: noqa: E501

HISTORICAL_SHA256 = {
    "0016_benchmark_pairs.py": "08fd7d01384e3fff3778abf0009e7051fc484e078980488b6c6c57d8cbfb3627",
    "0017_comparison_reports.py": "d8a78bf1d8962afd09fcfa8314a597d53d515556608eebac5e322f218b73a927",
}

UPGRADE_SQL = (
    """CREATE OR REPLACE FUNCTION validate_simulation_benchmark_pair() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            strategy simulation_accounts%ROWTYPE;
            benchmark simulation_accounts%ROWTYPE;
            plan jsonb;
            definition jsonb := jsonb_build_object(
                'kind', 'independent_buy_and_hold',
                'activation', 'first_legal_session_after_explicit_enable',
                'same_initial_cash', true);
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
                OR NOT platform_forward_account_v8_valid(strategy)
                OR NOT platform_forward_account_v8_valid(benchmark)
                OR strategy.data_mode IS DISTINCT FROM benchmark.data_mode
                OR strategy.binding->'subject' IS DISTINCT FROM benchmark.binding->'subject' THEN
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
            IF NEW.policy->>'contract' = 'benchmark-pair/v2' THEN
                IF NOT COALESCE(
                    NEW.policy = jsonb_build_object(
                        'contract', 'benchmark-pair/v2',
                        'strategy_binding_hash', strategy.binding_hash,
                        'benchmark_binding_hash', benchmark.binding_hash,
                        'definition', definition)
                    AND strategy.binding->>'initial_state' = 'created'
                    AND benchmark.binding->>'initial_state' = 'created'
                    AND strategy.binding->>'name' = benchmark.binding->>'name'
                    AND strategy.binding->'benchmark' = jsonb_build_object(
                        'kind', 'buy_and_hold', 'status', 'configured',
                        'pair_id', NEW.id, 'definition', definition)
                    AND benchmark.binding->'benchmark' = jsonb_build_object(
                        'kind', 'buy_and_hold', 'status', 'configured', 'pair_id', NEW.id,
                        'strategy_decision', false, 'plan', NULL, 'definition', definition)
                    AND strategy.revision = 0 AND benchmark.revision = 0
                    AND NOT EXISTS (SELECT 1 FROM simulation_facts
                        WHERE account_id IN (strategy.id, benchmark.id)), FALSE) THEN
                    RAISE EXCEPTION 'pending benchmark requires two created definition-only openings';
                END IF;
                RETURN NEW;
            END IF;
            IF NOT COALESCE(
                strategy.binding->>'initial_state' = 'running'
                AND benchmark.binding->>'initial_state' = 'running', FALSE) THEN
                RAISE EXCEPTION 'initial benchmark plan requires running mechanism openings';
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
                    'contract', 'policy', 'instrument_id', 'currency', 'created_at', 'planned_at', 'rules',
                    'calendar', 'opens_at', 'closes_at', 'cutoff_at', 'quantity', 'cash_budget',
                    'reference', 'proof']
                AND plan - ARRAY[
                    'contract', 'policy', 'instrument_id', 'currency', 'created_at', 'planned_at', 'rules',
                    'calendar', 'opens_at', 'closes_at', 'cutoff_at', 'quantity', 'cash_budget',
                    'reference', 'proof'] = '{}'
                AND plan->>'contract' = 'benchmark-plan/v2'
                AND plan->>'instrument_id' = benchmark.instrument_id
                AND plan->>'currency' = benchmark.currency
                AND plan->'rules' = benchmark.binding->'rules'
                AND jsonb_typeof(plan->'policy') = 'object'
                AND jsonb_typeof(plan->'rules') = 'object'
                AND jsonb_typeof(plan->'calendar') = 'object'
                AND jsonb_typeof(plan->'reference') = 'object'
                AND jsonb_typeof(plan->'proof') = 'object'
                AND jsonb_typeof(plan->'planned_at') = 'string'
                AND (plan->>'created_at')::timestamptz = benchmark.created_at
                AND (plan->>'planned_at')::timestamptz >= benchmark.created_at
                AND jsonb_build_object(
                    'id', plan->'proof'->'inputs'->'request'->>'instrument_id',
                    'venue', plan->'proof'->'inputs'->'request'->>'venue',
                    'currency', plan->'proof'->'inputs'->'request'->>'currency',
                    'timezone', plan->'proof'->'inputs'->'request'->>'timezone',
                    'data_mode', plan->'proof'->'inputs'->'request'->>'data_mode')
                    = benchmark.binding->'subject', FALSE)
                OR EXISTS (
                    SELECT 1 FROM unnest(ARRAY[
                        'instrument_id', 'currency', 'created_at', 'opens_at', 'closes_at',
                        'cutoff_at', 'quantity', 'cash_budget']) AS field(name)
                    WHERE jsonb_typeof(plan->field.name) IS DISTINCT FROM 'string'
                ) THEN
                RAISE EXCEPTION 'benchmark plan requires complete typed initial request inputs';
            END IF;
            RETURN NEW;
        END $$;""",
    """CREATE OR REPLACE FUNCTION validate_account_comparison() RETURNS trigger LANGUAGE plpgsql AS $$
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
                OR NOT platform_forward_account_v8_valid(strategy)
                OR NOT platform_forward_account_v8_valid(benchmark)
                OR strategy.data_mode IS DISTINCT FROM benchmark.data_mode
                OR strategy.binding->'subject' IS DISTINCT FROM benchmark.binding->'subject'
                OR strategy.instrument_id <> benchmark.instrument_id
                OR strategy.currency <> benchmark.currency
                OR strategy.initial_cash <> benchmark.initial_cash
                OR strategy.release_id <> benchmark.release_id
                OR strategy.created_at <> pair.created_at OR benchmark.created_at <> pair.created_at
                OR NEW.start_at <> pair.created_at THEN
                RAISE EXCEPTION 'comparison requires matching mode-bound openings and their origin';
            END IF;
            IF NOT platform_forward_pair_v8_valid(pair, strategy, benchmark) THEN
                RAISE EXCEPTION 'comparison pair policy differs from immutable openings';
            END IF;
            IF NOT COALESCE(
                strategy.binding->>'pair_id' = pair.id
                AND benchmark.binding->>'pair_id' = pair.id
                AND strategy.binding->>'role' = 'strategy'
                AND benchmark.binding->>'role' = 'benchmark'
                AND strategy.binding->'rules' = benchmark.binding->'rules'
                AND pair.policy->>'strategy_binding_hash' = strategy.binding_hash
                AND pair.policy->>'benchmark_binding_hash' = benchmark.binding_hash
                AND platform_forward_pair_v8_valid(pair, strategy, benchmark),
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
        END $$;""",
)

DOWNGRADE_GUARD_SQL = """DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM simulation_benchmark_pairs
        WHERE policy->>'contract' = 'benchmark-pair/v2'
           OR policy->'plan'->>'contract' = 'benchmark-plan/v2') THEN
        RAISE EXCEPTION 'cannot downgrade current immutable benchmark history';
    END IF;
END $$;"""

DOWNGRADE_SQL = (
    """CREATE OR REPLACE FUNCTION validate_simulation_benchmark_pair() RETURNS trigger LANGUAGE plpgsql AS $$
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
        END $$;""",
    """CREATE OR REPLACE FUNCTION validate_account_comparison() RETURNS trigger LANGUAGE plpgsql AS $$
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
        END $$;""",
)
