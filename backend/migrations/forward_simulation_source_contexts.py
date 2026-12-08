"""0046 source contexts: normal mode/identity admission, never source approval.

Self-contained copies leave historical migrations unchanged. The frozen
subject timezone is used for capture; new financial sources separately
revalidate the current catalog through their admitted source boundary.
"""

# Preserve the copied historical SQL definition text, including long SQL lines.
# ruff: noqa: E501

HISTORICAL_SHA256 = {
    "0035_confirmation_source_events.py": "49f241e83d49c3dcc09b47f884c9bdd29b3712518c89442d736c0b0c35ed3ef8",
    "0036_valuation_source_events.py": "1f8f87772e477353d2c473cd67168f9328a1fca56ec1b0b2f20e1b5cdcb92d49",
    "0037_corporate_source_events.py": "c5d0dabc656c55a0529fca8591983ddd618d278f0d28dfbdec46e5017847b8a2",
    "0038_comparison_source_events.py": "9f2be26e188cbebabde9ecb6040e68b41c1c5824994b61cdc8029662846966af",
    "0039_decision_source_events.py": "e59f66c06fdaa25437bd2d01743472399e79a2c75e371943d5a78d03f684c08f",
}

UPGRADE_SQL = (
    """
CREATE FUNCTION platform_forward_account_v8_valid(a simulation_accounts) RETURNS boolean
LANGUAGE sql STABLE AS $$
 SELECT coalesce(
    a.role IN ('strategy','benchmark') AND a.currency ~ '^[A-Z]{3,8}$' AND
    a.binding->'environment'->>'contract' = 'forward-account/v8' AND
    a.binding->>'data_mode' = a.data_mode AND
    a.binding->>'instrument_id' = a.instrument_id AND
    a.binding->>'currency' = a.currency AND
    a.binding->>'initial_state' IN ('created','running') AND
    jsonb_typeof(a.binding->'name') = 'string' AND length(a.binding->>'name') BETWEEN 1 AND 80 AND
    a.binding->'subject' = jsonb_build_object(
        'id',a.instrument_id,'venue',split_part(a.instrument_id,':',1),'currency',a.currency,
        'timezone',a.binding->'subject'->>'timezone','data_mode',a.data_mode) AND
    EXISTS(SELECT 1 FROM pg_timezone_names z WHERE z.name=a.binding->'subject'->>'timezone') AND
    ((a.data_mode='fixture' AND a.instrument_id LIKE 'TEST:%' AND
      lower(current_database()) ~ '(^|_)test(_|$)') OR
     (a.data_mode='real' AND a.instrument_id NOT LIKE 'TEST:%')) AND
    EXISTS(SELECT 1 FROM instruments i WHERE i.id=a.instrument_id AND i.currency=a.currency AND
        i.venue=split_part(a.instrument_id,':',1) AND
        i.verification_status=CASE WHEN a.data_mode='fixture' THEN 'fixture' ELSE 'verified' END),
    false)
$$;

CREATE FUNCTION platform_forward_pair_v8_valid(
    p simulation_benchmark_pairs,s simulation_accounts,b simulation_accounts) RETURNS boolean
LANGUAGE sql STABLE AS $$
 SELECT coalesce(
    p.policy = jsonb_build_object(
        'contract','benchmark-pair/v1','strategy_binding_hash',s.binding_hash,
        'benchmark_binding_hash',b.binding_hash,'plan',b.binding->'benchmark'->'plan') OR
    p.policy = jsonb_build_object(
        'contract','benchmark-pair/v2','strategy_binding_hash',s.binding_hash,
        'benchmark_binding_hash',b.binding_hash,'definition',jsonb_build_object(
            'kind','independent_buy_and_hold',
            'activation','first_legal_session_after_explicit_enable','same_initial_cash',true)),
    false)
$$;
""",
    """CREATE OR REPLACE FUNCTION platform_confirmation_source_context(relation text, r jsonb) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE parent jsonb; account simulation_accounts%ROWTYPE; fact simulation_facts%ROWTYPE;
    pair simulation_benchmark_pairs%ROWTYPE; visible simulation_accounts%ROWTYPE;
    opening jsonb; result jsonb; decision timestamptz; due timestamptz;
    covers_from timestamptz; covers_through timestamptz;
BEGIN
    IF relation = 'confirmation_runs' THEN parent := r;
    ELSIF relation = 'confirmation_attempts' THEN
        SELECT to_jsonb(p) INTO parent FROM confirmation_runs p WHERE p.id = r->>'run_id';
        IF NOT FOUND THEN RAISE EXCEPTION 'confirmation source parent missing'; END IF;
    ELSE RAISE EXCEPTION 'confirmation source relation invalid'; END IF;
    PERFORM platform_task_source_identifier(parent->'id','uuid',false);
    PERFORM platform_task_source_identifier(parent->'account_id','uuid',false);
    PERFORM platform_task_source_identifier(parent->'order_id','hash',false);
    PERFORM platform_task_source_identifier(parent->'submit_fact_id','hash',false);
    SELECT * INTO account FROM simulation_accounts WHERE id = parent->>'account_id';
    IF NOT FOUND OR NOT platform_forward_account_v8_valid(account) OR
        account.binding->>'instrument_id' IS DISTINCT FROM account.instrument_id OR account.role NOT IN ('strategy','benchmark') OR
        NOT platform_forward_account_v8_valid(account) OR
        account.currency !~ '^[A-Z]{3,8}$' THEN
        RAISE EXCEPTION 'confirmation source account scope invalid';
    END IF;
    PERFORM platform_task_source_identifier(to_jsonb(account.binding_hash),'hash',false);
    IF NOT EXISTS(SELECT 1 FROM instruments i WHERE i.id = account.instrument_id
        AND i.currency = account.currency AND i.verification_status = CASE WHEN account.data_mode='fixture' THEN 'fixture' ELSE 'verified' END) THEN
        RAISE EXCEPTION 'confirmation source instrument scope invalid';
    END IF;
    SELECT * INTO fact FROM simulation_facts WHERE id = parent->>'submit_fact_id';
    IF NOT FOUND OR fact.account_id IS DISTINCT FROM account.id OR fact.operation != 'submit' OR
        jsonb_typeof(fact.payload->'request') IS DISTINCT FROM 'object' OR
        jsonb_typeof(fact.payload->'calendar') IS DISTINCT FROM 'object' OR
        jsonb_typeof(fact.payload->'calendar'->'sessions') IS DISTINCT FROM 'array' OR
        fact.payload->'request'->>'order_id' IS DISTINCT FROM parent->>'order_id' OR
        fact.payload->'request'->>'instrument_id' IS DISTINCT FROM account.instrument_id THEN
        RAISE EXCEPTION 'confirmation source original submit invalid';
    END IF;
    BEGIN
        decision := (fact.payload->'request'->>'decision_at')::timestamptz;
        due := (parent->>'due_at')::timestamptz;
        covers_from := (fact.payload->'calendar'->>'covers_from')::timestamptz;
        covers_through := (fact.payload->'calendar'->>'covers_through')::timestamptz;
        IF decision IS NULL OR due IS NULL OR NOT isfinite(decision) OR NOT isfinite(due) OR
            covers_from IS NULL OR covers_through IS NULL OR NOT isfinite(covers_from) OR
            NOT isfinite(covers_through) OR decision < covers_from OR
            decision >= covers_through THEN
            RAISE EXCEPTION 'confirmation source original submit invalid';
        END IF;
        SELECT s.value INTO opening FROM
            jsonb_array_elements(fact.payload->'calendar'->'sessions') WITH ORDINALITY s(value,n)
            WHERE (s.value->>'opens_at')::timestamptz > decision ORDER BY s.n LIMIT 1;
        IF NOT FOUND OR (opening->>'closes_at')::timestamptz IS DISTINCT FROM due OR
            (parent->>'created_at')::timestamptz < greatest(account.created_at,fact.processed_at) OR
            (parent->>'created_at')::timestamptz > due THEN
            RAISE EXCEPTION 'confirmation source original submit invalid';
        END IF;
    EXCEPTION WHEN OTHERS THEN RAISE EXCEPTION 'confirmation source original submit invalid'; END;
    IF account.role = 'benchmark' THEN
        SELECT * INTO pair FROM simulation_benchmark_pairs WHERE benchmark_account_id = account.id;
        IF NOT FOUND OR account.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'benchmark_binding_hash' IS DISTINCT FROM account.binding_hash THEN
            RAISE EXCEPTION 'confirmation source benchmark ownership invalid';
        END IF;
        SELECT * INTO visible FROM simulation_accounts WHERE id = pair.strategy_account_id;
        IF NOT FOUND OR visible.role != 'strategy' OR visible.id = account.id OR
            visible.instrument_id IS DISTINCT FROM account.instrument_id OR
            visible.currency IS DISTINCT FROM account.currency OR
            (visible.data_mode IS DISTINCT FROM account.data_mode OR NOT platform_forward_account_v8_valid(visible)) OR
            visible.release_id IS DISTINCT FROM account.release_id OR
            visible.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'strategy_binding_hash' IS DISTINCT FROM visible.binding_hash THEN
            RAISE EXCEPTION 'confirmation source benchmark ownership invalid';
        END IF;
    ELSE visible := account; END IF;
    result := jsonb_build_object(
        'account_id',account.id,'visible_account_id',visible.id,'account_role',account.role,
        'binding_hash',account.binding_hash,
        'pair_id',CASE WHEN account.role='benchmark' THEN pair.id END,
        'instrument_id',account.instrument_id,'currency',account.currency,'data_mode',account.data_mode,
        'submit_fact_id',parent->'submit_fact_id','order_id',parent->'order_id',
        'due_at',platform_task_source_utc(parent->>'due_at'));
    RETURN result;
END $$;""",
    """CREATE OR REPLACE FUNCTION platform_valuation_source_context(r jsonb) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE account simulation_accounts%ROWTYPE; visible simulation_accounts%ROWTYPE;
    pair simulation_benchmark_pairs%ROWTYPE; head simulation_facts%ROWTYPE; maximum bigint;
BEGIN
    PERFORM platform_task_source_identifier(r->'account_id','uuid',false);
    SELECT * INTO account FROM simulation_accounts WHERE id=r->>'account_id';
    IF NOT FOUND OR NOT platform_forward_account_v8_valid(account) OR
        account.binding->>'instrument_id' IS DISTINCT FROM account.instrument_id OR account.role NOT IN ('strategy','benchmark') OR
        NOT platform_forward_account_v8_valid(account) OR account.currency !~ '^[A-Z]{3,8}$' THEN
        RAISE EXCEPTION 'valuation source account scope invalid'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(account.binding_hash),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.state_hash),'hash',false);
    PERFORM platform_task_source_counter(to_jsonb(account.revision),0);
    IF NOT EXISTS(SELECT 1 FROM instruments i WHERE i.id=account.instrument_id
        AND i.currency=account.currency AND i.verification_status=CASE WHEN account.data_mode='fixture' THEN 'fixture' ELSE 'verified' END) THEN
        RAISE EXCEPTION 'valuation source instrument scope invalid'; END IF;
    SELECT coalesce(max(sequence),0) INTO maximum FROM simulation_facts WHERE account_id=account.id;
    IF maximum IS DISTINCT FROM account.revision::bigint THEN
        RAISE EXCEPTION 'valuation source head invalid'; END IF;
    IF account.revision > 0 THEN
        SELECT * INTO head FROM simulation_facts
            WHERE account_id=account.id AND sequence=account.revision;
        IF NOT FOUND OR head.result_hash IS DISTINCT FROM account.state_hash THEN
            RAISE EXCEPTION 'valuation source head invalid'; END IF;
        PERFORM platform_task_source_identifier(to_jsonb(head.id),'hash',false);
    END IF;
    IF account.role='benchmark' THEN
        SELECT * INTO pair FROM simulation_benchmark_pairs WHERE benchmark_account_id=account.id;
        IF NOT FOUND OR account.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'benchmark_binding_hash' IS DISTINCT FROM account.binding_hash THEN
            RAISE EXCEPTION 'valuation source benchmark ownership invalid'; END IF;
        SELECT * INTO visible FROM simulation_accounts WHERE id=pair.strategy_account_id;
        IF NOT FOUND OR visible.role!='strategy' OR visible.id=account.id OR
            visible.instrument_id IS DISTINCT FROM account.instrument_id OR
            visible.currency IS DISTINCT FROM account.currency OR
            (visible.data_mode IS DISTINCT FROM account.data_mode OR NOT platform_forward_account_v8_valid(visible)) OR
            visible.release_id IS DISTINCT FROM account.release_id OR
            visible.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'strategy_binding_hash' IS DISTINCT FROM visible.binding_hash THEN
            RAISE EXCEPTION 'valuation source benchmark ownership invalid'; END IF;
    ELSE visible := account; END IF;
    RETURN jsonb_build_object(
        'account_id',account.id,'visible_account_id',visible.id,'account_role',account.role,
        'binding_hash',account.binding_hash,
        'pair_id',CASE WHEN account.role='benchmark' THEN pair.id END,
        'instrument_id',account.instrument_id,'currency',account.currency,'data_mode',account.data_mode,
        'head_revision',account.revision,'head_state_hash',account.state_hash,
        'head_fact_id',CASE WHEN account.revision>0 THEN head.id END);
END $$;""",
    """CREATE OR REPLACE FUNCTION platform_corporate_source_context(r jsonb) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE account simulation_accounts%ROWTYPE; visible simulation_accounts%ROWTYPE;
    pair simulation_benchmark_pairs%ROWTYPE; head simulation_facts%ROWTYPE; maximum bigint;
    identity instruments%ROWTYPE;
BEGIN
    PERFORM platform_task_source_identifier(r->'account_id','uuid',false);
    SELECT * INTO account FROM simulation_accounts WHERE id=r->>'account_id';
    IF NOT FOUND OR NOT platform_forward_account_v8_valid(account) OR
        account.binding->>'instrument_id' IS DISTINCT FROM account.instrument_id OR account.role NOT IN ('strategy','benchmark') OR
        NOT platform_forward_account_v8_valid(account) OR account.currency !~ '^[A-Z]{3,8}$' THEN
        RAISE EXCEPTION 'corporate source account scope invalid'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(account.binding_hash),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.state_hash),'hash',false);
    PERFORM platform_task_source_counter(to_jsonb(account.revision),0);
    SELECT * INTO identity FROM instruments WHERE id=account.instrument_id;
    IF NOT FOUND OR identity.currency IS DISTINCT FROM account.currency OR
        identity.verification_status IS DISTINCT FROM (CASE WHEN account.data_mode='fixture' THEN 'fixture' ELSE 'verified' END) OR
        identity.venue IS DISTINCT FROM split_part(account.instrument_id,':',1) OR (account.binding->'subject'->>'timezone') IS NULL OR
        length((account.binding->'subject'->>'timezone')) NOT BETWEEN 1 AND 64 OR
        NOT EXISTS(SELECT 1 FROM pg_timezone_names z WHERE z.name=(account.binding->'subject'->>'timezone')) THEN
        RAISE EXCEPTION 'corporate source instrument scope invalid'; END IF;
    SELECT coalesce(max(sequence),0) INTO maximum FROM simulation_facts WHERE account_id=account.id;
    IF maximum IS DISTINCT FROM account.revision::bigint THEN
        RAISE EXCEPTION 'corporate source head invalid'; END IF;
    IF account.revision > 0 THEN
        SELECT * INTO head FROM simulation_facts
            WHERE account_id=account.id AND sequence=account.revision;
        IF NOT FOUND OR head.result_hash IS DISTINCT FROM account.state_hash THEN
            RAISE EXCEPTION 'corporate source head invalid'; END IF;
        PERFORM platform_task_source_identifier(to_jsonb(head.id),'hash',false);
    END IF;
    IF account.role='benchmark' THEN
        SELECT * INTO pair FROM simulation_benchmark_pairs WHERE benchmark_account_id=account.id;
        IF NOT FOUND OR account.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'benchmark_binding_hash' IS DISTINCT FROM account.binding_hash THEN
            RAISE EXCEPTION 'corporate source benchmark ownership invalid'; END IF;
        SELECT * INTO visible FROM simulation_accounts WHERE id=pair.strategy_account_id;
        IF NOT FOUND OR visible.role!='strategy' OR visible.id=account.id OR
            visible.instrument_id IS DISTINCT FROM account.instrument_id OR
            visible.currency IS DISTINCT FROM account.currency OR
            (visible.data_mode IS DISTINCT FROM account.data_mode OR NOT platform_forward_account_v8_valid(visible)) OR
            visible.release_id IS DISTINCT FROM account.release_id OR
            visible.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'strategy_binding_hash' IS DISTINCT FROM visible.binding_hash THEN
            RAISE EXCEPTION 'corporate source benchmark ownership invalid'; END IF;
    ELSE visible := account; END IF;
    RETURN jsonb_build_object(
        'account_id',account.id,'visible_account_id',visible.id,'account_role',account.role,
        'binding_hash',account.binding_hash,
        'pair_id',CASE WHEN account.role='benchmark' THEN pair.id END,
        'instrument_id',account.instrument_id,'currency',account.currency,'data_mode',account.data_mode,
        'venue',identity.venue,'timezone',(account.binding->'subject'->>'timezone'),
        'head_revision',account.revision,'head_state_hash',account.state_hash,
        'head_fact_id',CASE WHEN account.revision>0 THEN head.id END);
END $$;""",
    """CREATE OR REPLACE FUNCTION platform_comparison_source_context(r jsonb) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE pair simulation_benchmark_pairs%ROWTYPE; strategy simulation_accounts%ROWTYPE;
    benchmark simulation_accounts%ROWTYPE; identity instruments%ROWTYPE;
BEGIN
    PERFORM platform_task_source_identifier(r->'pair_id','hash',false);
    SELECT * INTO pair FROM simulation_benchmark_pairs WHERE id=r->>'pair_id';
    IF NOT FOUND THEN RAISE EXCEPTION 'comparison source pair missing'; END IF;
    SELECT * INTO strategy FROM simulation_accounts WHERE id=pair.strategy_account_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'comparison source strategy missing'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(strategy.instrument_id),'instrument',false);
    SELECT * INTO benchmark FROM simulation_accounts WHERE id=pair.benchmark_account_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'comparison source benchmark missing'; END IF;
    IF NOT platform_forward_account_v8_valid(strategy) OR
        strategy.id=benchmark.id OR strategy.role IS DISTINCT FROM 'strategy' OR
        benchmark.role IS DISTINCT FROM 'benchmark' OR
        NOT platform_forward_account_v8_valid(strategy) OR
        NOT platform_forward_account_v8_valid(benchmark) OR
        strategy.data_mode IS DISTINCT FROM benchmark.data_mode OR
        strategy.instrument_id IS DISTINCT FROM benchmark.instrument_id OR
        strategy.currency IS DISTINCT FROM benchmark.currency OR
        strategy.currency !~ '^[A-Z]{3,8}$' OR
        strategy.created_at IS DISTINCT FROM pair.created_at OR
        strategy.created_at IS DISTINCT FROM benchmark.created_at OR
        strategy.release_id IS DISTINCT FROM benchmark.release_id OR
        strategy.initial_cash IS DISTINCT FROM benchmark.initial_cash OR
        strategy.binding->>'role' IS DISTINCT FROM 'strategy' OR
        benchmark.binding->>'role' IS DISTINCT FROM 'benchmark' OR
        strategy.binding->>'pair_id' IS DISTINCT FROM pair.id OR
        benchmark.binding->>'pair_id' IS DISTINCT FROM pair.id OR
        strategy.binding->'benchmark'->>'status' IS DISTINCT FROM 'configured' OR
        benchmark.binding->'benchmark'->>'status' IS DISTINCT FROM 'configured' OR
        strategy.binding->'benchmark'->>'pair_id' IS DISTINCT FROM pair.id OR
        benchmark.binding->'benchmark'->>'pair_id' IS DISTINCT FROM pair.id OR
        benchmark.binding->'benchmark'->'strategy_decision' IS DISTINCT FROM 'false'::jsonb OR
        strategy.binding->'rules' IS DISTINCT FROM benchmark.binding->'rules' OR
        NOT platform_forward_pair_v8_valid(pair,strategy,benchmark) THEN
        RAISE EXCEPTION 'comparison source pair identity invalid'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(strategy.id),'uuid',false);
    PERFORM platform_task_source_identifier(to_jsonb(benchmark.id),'uuid',false);
    PERFORM platform_task_source_identifier(to_jsonb(strategy.binding_hash),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(benchmark.binding_hash),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(pair.policy_hash),'hash',false);
    SELECT * INTO identity FROM instruments WHERE id=strategy.instrument_id;
    IF NOT FOUND OR identity.currency IS DISTINCT FROM strategy.currency OR
        identity.verification_status IS DISTINCT FROM (CASE WHEN strategy.data_mode='fixture' THEN 'fixture' ELSE 'verified' END) OR
        identity.venue IS DISTINCT FROM split_part(strategy.instrument_id,':',1) OR (strategy.binding->'subject'->>'timezone') IS NULL OR
        length((strategy.binding->'subject'->>'timezone')) NOT BETWEEN 1 AND 64 OR
        NOT EXISTS(SELECT 1 FROM pg_timezone_names z WHERE z.name=(strategy.binding->'subject'->>'timezone')) THEN
        RAISE EXCEPTION 'comparison source instrument identity invalid'; END IF;
    RETURN jsonb_build_object(
        'pair_id',pair.id,'strategy_account_id',strategy.id,'benchmark_account_id',benchmark.id,
        'strategy_binding_hash',strategy.binding_hash,'benchmark_binding_hash',benchmark.binding_hash,
        'policy_hash',pair.policy_hash,'instrument_id',strategy.instrument_id,
        'currency',strategy.currency,'data_mode',strategy.data_mode,
        'created_at',platform_task_source_utc(pair.created_at::text),
        'venue',identity.venue,'timezone',(strategy.binding->'subject'->>'timezone'),
        'strategy',platform_comparison_source_side(strategy.id),
        'benchmark',platform_comparison_source_side(benchmark.id));
END $$;""",
    """CREATE OR REPLACE FUNCTION platform_decision_source_context(r jsonb) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE decision decision_windows%ROWTYPE; account simulation_accounts%ROWTYPE;
    resume simulation_facts%ROWTYPE; prefix simulation_facts%ROWTYPE;
    identity instruments%ROWTYPE; receipt decision_receipts%ROWTYPE; anchor jsonb;
BEGIN
    PERFORM platform_task_source_identifier(r->'id','hash',false);
    SELECT * INTO decision FROM decision_windows WHERE id=r->>'id';
    IF NOT FOUND THEN RAISE EXCEPTION 'decision source decision missing'; END IF;
    SELECT * INTO account FROM simulation_accounts WHERE id=decision.account_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'decision source account missing'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(account.instrument_id),'instrument',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.id),'uuid',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.release_id),'uuid',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.binding_hash),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.state_hash),'hash',false);
    PERFORM platform_task_source_counter(to_jsonb(account.revision),0);
    PERFORM platform_task_source_identifier(to_jsonb(decision.resume_fact_id),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(decision.calendar_hash),'hash',false);
    IF NOT platform_forward_account_v8_valid(account) OR
        account.role IS DISTINCT FROM 'strategy' OR
        NOT platform_forward_account_v8_valid(account) OR account.binding->>'instrument_id' IS DISTINCT FROM account.instrument_id OR
        account.currency !~ '^[A-Z]{3,8}$' OR
        account.release_id IS DISTINCT FROM decision.release_id OR
        account.binding->>'role' IS DISTINCT FROM 'strategy' OR
        account.binding->>'release_id' IS DISTINCT FROM account.release_id OR
        account.binding->>'instrument_id' IS DISTINCT FROM account.instrument_id OR
        account.binding->>'currency' IS DISTINCT FROM account.currency THEN
        RAISE EXCEPTION 'decision source account identity invalid'; END IF;
    SELECT * INTO identity FROM instruments WHERE id=account.instrument_id;
    IF NOT FOUND OR identity.currency IS DISTINCT FROM account.currency OR
        identity.verification_status IS DISTINCT FROM (CASE WHEN account.data_mode='fixture' THEN 'fixture' ELSE 'verified' END) OR
        identity.venue IS DISTINCT FROM split_part(account.instrument_id,':',1) OR (account.binding->'subject'->>'timezone') IS NULL OR
        length((account.binding->'subject'->>'timezone')) NOT BETWEEN 1 AND 64 OR
        NOT EXISTS(SELECT 1 FROM pg_timezone_names z WHERE z.name=(account.binding->'subject'->>'timezone')) THEN
        RAISE EXCEPTION 'decision source instrument identity invalid'; END IF;
    SELECT * INTO resume FROM simulation_facts WHERE id=decision.resume_fact_id;
    IF NOT FOUND OR resume.account_id IS DISTINCT FROM account.id OR
        resume.operation IS DISTINCT FROM 'resume' OR resume.sequence<1 OR
        resume.processed_at>decision.created_at OR
        resume.payload->'proof'->'calendar' IS DISTINCT FROM decision.calendar THEN
        RAISE EXCEPTION 'decision source original resume invalid'; END IF;
    PERFORM platform_task_source_counter(to_jsonb(resume.sequence),1);
    SELECT * INTO prefix FROM simulation_facts
        WHERE account_id=account.id ORDER BY sequence DESC LIMIT 1;
    IF NOT FOUND OR prefix.sequence<resume.sequence THEN
        RAISE EXCEPTION 'decision source registered prefix missing'; END IF;
    PERFORM platform_task_source_counter(to_jsonb(prefix.sequence),1);
    PERFORM platform_task_source_identifier(to_jsonb(prefix.id),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(prefix.result_hash),'hash',false);
    IF NOT (
        (prefix.sequence=account.revision AND prefix.result_hash=account.state_hash) OR
        (prefix.sequence=account.revision+1 AND prefix.id=resume.id AND
         prefix.operation='resume' AND prefix.previous_hash=account.state_hash)
    ) THEN RAISE EXCEPTION 'decision source registered prefix invalid'; END IF;
    -- _append registers a resume decision after inserting its fact but before advancing
    -- the replaceable account head. The exact one-fact case above is not generic lag.
    -- Its command is inserted only after the complete action; prove it post-commit.
    IF decision.status='no_trade' THEN
        SELECT * INTO receipt FROM decision_receipts WHERE window_id=decision.id;
        IF NOT FOUND OR receipt.account_id IS DISTINCT FROM account.id OR
            receipt.resume_fact_id IS DISTINCT FROM resume.id OR
            receipt.release_id IS DISTINCT FROM decision.release_id OR
            receipt.decision_close IS DISTINCT FROM decision.decision_close OR
            receipt.account_revision<resume.sequence OR receipt.account_revision>prefix.sequence OR
            receipt.consumed_at<decision.window_start OR receipt.consumed_at>=decision.window_end OR
            receipt.consumed_at>decision.last_checked_at OR
            NOT EXISTS(SELECT 1 FROM simulation_facts f WHERE
                f.account_id=account.id AND f.id=receipt.head_fact_id AND
                f.sequence=receipt.account_revision AND f.result_hash=receipt.state_hash) THEN
            RAISE EXCEPTION 'decision source no-trade anchor invalid'; END IF;
        PERFORM platform_task_source_identifier(to_jsonb(receipt.id),'hash',false);
        PERFORM platform_task_source_identifier(to_jsonb(receipt.head_fact_id),'hash',false);
        PERFORM platform_task_source_identifier(to_jsonb(receipt.state_hash),'hash',false);
        PERFORM platform_task_source_counter(to_jsonb(receipt.sequence),1);
        PERFORM platform_task_source_counter(to_jsonb(receipt.account_revision),1);
        anchor := jsonb_build_object(
            'receipt_id',receipt.id,'sequence',receipt.sequence,
            'account_revision',receipt.account_revision,'head_fact_id',receipt.head_fact_id,
            'state_hash',receipt.state_hash,
            'consumed_at',platform_task_source_utc(receipt.consumed_at::text));
    END IF;
    RETURN jsonb_build_object(
        'window_id',decision.id,'account_id',account.id,'release_id',decision.release_id,
        'resume_fact_id',resume.id,'binding_hash',account.binding_hash,
        'instrument_id',account.instrument_id,'currency',account.currency,'data_mode',account.data_mode,
        'calendar_hash',decision.calendar_hash,
        'decision_close',platform_task_source_utc(decision.decision_close::text),
        'window_start',platform_task_source_utc(decision.window_start::text),
        'window_end',platform_task_source_utc(decision.window_end::text),
        'opens_at',platform_task_source_utc(decision.opens_at::text),
        'execution_closes_at',platform_task_source_utc(decision.execution_closes_at::text),
        'created_at',platform_task_source_utc(decision.created_at::text),
        'venue',identity.venue,'timezone',(account.binding->'subject'->>'timezone'),
        'resume_revision',resume.sequence,
        'resume_processed_at',platform_task_source_utc(resume.processed_at::text),
        'prefix_revision',prefix.sequence,'prefix_state_hash',prefix.result_hash,
        'prefix_fact_id',prefix.id,'no_trade',anchor);
END $$;""",
)

DOWNGRADE_SQL = (
    """CREATE OR REPLACE FUNCTION platform_decision_source_context(r jsonb) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE decision decision_windows%ROWTYPE; account simulation_accounts%ROWTYPE;
    resume simulation_facts%ROWTYPE; prefix simulation_facts%ROWTYPE;
    identity instruments%ROWTYPE; receipt decision_receipts%ROWTYPE; anchor jsonb;
BEGIN
    PERFORM platform_task_source_identifier(r->'id','hash',false);
    SELECT * INTO decision FROM decision_windows WHERE id=r->>'id';
    IF NOT FOUND THEN RAISE EXCEPTION 'decision source decision missing'; END IF;
    SELECT * INTO account FROM simulation_accounts WHERE id=decision.account_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'decision source account missing'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(account.instrument_id),'instrument',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.id),'uuid',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.release_id),'uuid',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.binding_hash),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.state_hash),'hash',false);
    PERFORM platform_task_source_counter(to_jsonb(account.revision),0);
    PERFORM platform_task_source_identifier(to_jsonb(decision.resume_fact_id),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(decision.calendar_hash),'hash',false);
    IF current_database() !~ '(^|_)test(_|$)' OR
        account.role IS DISTINCT FROM 'strategy' OR
        account.data_mode IS DISTINCT FROM 'fixture' OR account.instrument_id NOT LIKE 'TEST:%' OR
        account.currency !~ '^[A-Z]{3,8}$' OR
        account.release_id IS DISTINCT FROM decision.release_id OR
        account.binding->>'role' IS DISTINCT FROM 'strategy' OR
        account.binding->>'release_id' IS DISTINCT FROM account.release_id OR
        account.binding->>'instrument_id' IS DISTINCT FROM account.instrument_id OR
        account.binding->>'currency' IS DISTINCT FROM account.currency THEN
        RAISE EXCEPTION 'decision source account identity invalid'; END IF;
    SELECT * INTO identity FROM instruments WHERE id=account.instrument_id;
    IF NOT FOUND OR identity.currency IS DISTINCT FROM account.currency OR
        identity.verification_status IS DISTINCT FROM 'fixture' OR
        identity.venue IS DISTINCT FROM 'TEST' OR identity.timezone IS NULL OR
        length(identity.timezone) NOT BETWEEN 1 AND 64 OR
        NOT EXISTS(SELECT 1 FROM pg_timezone_names z WHERE z.name=identity.timezone) THEN
        RAISE EXCEPTION 'decision source instrument identity invalid'; END IF;
    SELECT * INTO resume FROM simulation_facts WHERE id=decision.resume_fact_id;
    IF NOT FOUND OR resume.account_id IS DISTINCT FROM account.id OR
        resume.operation IS DISTINCT FROM 'resume' OR resume.sequence<1 OR
        resume.processed_at>decision.created_at OR
        resume.payload->'proof'->'calendar' IS DISTINCT FROM decision.calendar THEN
        RAISE EXCEPTION 'decision source original resume invalid'; END IF;
    PERFORM platform_task_source_counter(to_jsonb(resume.sequence),1);
    SELECT * INTO prefix FROM simulation_facts
        WHERE account_id=account.id ORDER BY sequence DESC LIMIT 1;
    IF NOT FOUND OR prefix.sequence<resume.sequence THEN
        RAISE EXCEPTION 'decision source registered prefix missing'; END IF;
    PERFORM platform_task_source_counter(to_jsonb(prefix.sequence),1);
    PERFORM platform_task_source_identifier(to_jsonb(prefix.id),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(prefix.result_hash),'hash',false);
    IF NOT (
        (prefix.sequence=account.revision AND prefix.result_hash=account.state_hash) OR
        (prefix.sequence=account.revision+1 AND prefix.id=resume.id AND
         prefix.operation='resume' AND prefix.previous_hash=account.state_hash)
    ) THEN RAISE EXCEPTION 'decision source registered prefix invalid'; END IF;
    -- _append registers a resume decision after inserting its fact but before advancing
    -- the replaceable account head. The exact one-fact case above is not generic lag.
    -- Its command is inserted only after the complete action; prove it post-commit.
    IF decision.status='no_trade' THEN
        SELECT * INTO receipt FROM decision_receipts WHERE window_id=decision.id;
        IF NOT FOUND OR receipt.account_id IS DISTINCT FROM account.id OR
            receipt.resume_fact_id IS DISTINCT FROM resume.id OR
            receipt.release_id IS DISTINCT FROM decision.release_id OR
            receipt.decision_close IS DISTINCT FROM decision.decision_close OR
            receipt.account_revision<resume.sequence OR receipt.account_revision>prefix.sequence OR
            receipt.consumed_at<decision.window_start OR receipt.consumed_at>=decision.window_end OR
            receipt.consumed_at>decision.last_checked_at OR
            NOT EXISTS(SELECT 1 FROM simulation_facts f WHERE
                f.account_id=account.id AND f.id=receipt.head_fact_id AND
                f.sequence=receipt.account_revision AND f.result_hash=receipt.state_hash) THEN
            RAISE EXCEPTION 'decision source no-trade anchor invalid'; END IF;
        PERFORM platform_task_source_identifier(to_jsonb(receipt.id),'hash',false);
        PERFORM platform_task_source_identifier(to_jsonb(receipt.head_fact_id),'hash',false);
        PERFORM platform_task_source_identifier(to_jsonb(receipt.state_hash),'hash',false);
        PERFORM platform_task_source_counter(to_jsonb(receipt.sequence),1);
        PERFORM platform_task_source_counter(to_jsonb(receipt.account_revision),1);
        anchor := jsonb_build_object(
            'receipt_id',receipt.id,'sequence',receipt.sequence,
            'account_revision',receipt.account_revision,'head_fact_id',receipt.head_fact_id,
            'state_hash',receipt.state_hash,
            'consumed_at',platform_task_source_utc(receipt.consumed_at::text));
    END IF;
    RETURN jsonb_build_object(
        'window_id',decision.id,'account_id',account.id,'release_id',decision.release_id,
        'resume_fact_id',resume.id,'binding_hash',account.binding_hash,
        'instrument_id',account.instrument_id,'currency',account.currency,'data_mode','fixture',
        'calendar_hash',decision.calendar_hash,
        'decision_close',platform_task_source_utc(decision.decision_close::text),
        'window_start',platform_task_source_utc(decision.window_start::text),
        'window_end',platform_task_source_utc(decision.window_end::text),
        'opens_at',platform_task_source_utc(decision.opens_at::text),
        'execution_closes_at',platform_task_source_utc(decision.execution_closes_at::text),
        'created_at',platform_task_source_utc(decision.created_at::text),
        'venue',identity.venue,'timezone',identity.timezone,
        'resume_revision',resume.sequence,
        'resume_processed_at',platform_task_source_utc(resume.processed_at::text),
        'prefix_revision',prefix.sequence,'prefix_state_hash',prefix.result_hash,
        'prefix_fact_id',prefix.id,'no_trade',anchor);
END $$;""",
    """CREATE OR REPLACE FUNCTION platform_comparison_source_context(r jsonb) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE pair simulation_benchmark_pairs%ROWTYPE; strategy simulation_accounts%ROWTYPE;
    benchmark simulation_accounts%ROWTYPE; identity instruments%ROWTYPE;
BEGIN
    PERFORM platform_task_source_identifier(r->'pair_id','hash',false);
    SELECT * INTO pair FROM simulation_benchmark_pairs WHERE id=r->>'pair_id';
    IF NOT FOUND THEN RAISE EXCEPTION 'comparison source pair missing'; END IF;
    SELECT * INTO strategy FROM simulation_accounts WHERE id=pair.strategy_account_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'comparison source strategy missing'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(strategy.instrument_id),'instrument',false);
    SELECT * INTO benchmark FROM simulation_accounts WHERE id=pair.benchmark_account_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'comparison source benchmark missing'; END IF;
    IF current_database() !~ '(^|_)test(_|$)' OR
        strategy.id=benchmark.id OR strategy.role IS DISTINCT FROM 'strategy' OR
        benchmark.role IS DISTINCT FROM 'benchmark' OR
        strategy.data_mode IS DISTINCT FROM 'fixture' OR
        benchmark.data_mode IS DISTINCT FROM 'fixture' OR
        strategy.instrument_id NOT LIKE 'TEST:%' OR
        strategy.instrument_id IS DISTINCT FROM benchmark.instrument_id OR
        strategy.currency IS DISTINCT FROM benchmark.currency OR
        strategy.currency !~ '^[A-Z]{3,8}$' OR
        strategy.created_at IS DISTINCT FROM pair.created_at OR
        strategy.created_at IS DISTINCT FROM benchmark.created_at OR
        strategy.release_id IS DISTINCT FROM benchmark.release_id OR
        strategy.initial_cash IS DISTINCT FROM benchmark.initial_cash OR
        strategy.binding->>'role' IS DISTINCT FROM 'strategy' OR
        benchmark.binding->>'role' IS DISTINCT FROM 'benchmark' OR
        strategy.binding->>'pair_id' IS DISTINCT FROM pair.id OR
        benchmark.binding->>'pair_id' IS DISTINCT FROM pair.id OR
        strategy.binding->'benchmark'->>'status' IS DISTINCT FROM 'configured' OR
        benchmark.binding->'benchmark'->>'status' IS DISTINCT FROM 'configured' OR
        strategy.binding->'benchmark'->>'pair_id' IS DISTINCT FROM pair.id OR
        benchmark.binding->'benchmark'->>'pair_id' IS DISTINCT FROM pair.id OR
        benchmark.binding->'benchmark'->'strategy_decision' IS DISTINCT FROM 'false'::jsonb OR
        strategy.binding->'rules' IS DISTINCT FROM benchmark.binding->'rules' OR
        pair.policy IS DISTINCT FROM jsonb_build_object(
            'contract','benchmark-pair/v1','strategy_binding_hash',strategy.binding_hash,
            'benchmark_binding_hash',benchmark.binding_hash,
            'plan',benchmark.binding->'benchmark'->'plan') THEN
        RAISE EXCEPTION 'comparison source pair identity invalid'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(strategy.id),'uuid',false);
    PERFORM platform_task_source_identifier(to_jsonb(benchmark.id),'uuid',false);
    PERFORM platform_task_source_identifier(to_jsonb(strategy.binding_hash),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(benchmark.binding_hash),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(pair.policy_hash),'hash',false);
    SELECT * INTO identity FROM instruments WHERE id=strategy.instrument_id;
    IF NOT FOUND OR identity.currency IS DISTINCT FROM strategy.currency OR
        identity.verification_status IS DISTINCT FROM 'fixture' OR
        identity.venue IS DISTINCT FROM 'TEST' OR identity.timezone IS NULL OR
        length(identity.timezone) NOT BETWEEN 1 AND 64 OR
        NOT EXISTS(SELECT 1 FROM pg_timezone_names z WHERE z.name=identity.timezone) THEN
        RAISE EXCEPTION 'comparison source instrument identity invalid'; END IF;
    RETURN jsonb_build_object(
        'pair_id',pair.id,'strategy_account_id',strategy.id,'benchmark_account_id',benchmark.id,
        'strategy_binding_hash',strategy.binding_hash,'benchmark_binding_hash',benchmark.binding_hash,
        'policy_hash',pair.policy_hash,'instrument_id',strategy.instrument_id,
        'currency',strategy.currency,'data_mode','fixture',
        'created_at',platform_task_source_utc(pair.created_at::text),
        'venue',identity.venue,'timezone',identity.timezone,
        'strategy',platform_comparison_source_side(strategy.id),
        'benchmark',platform_comparison_source_side(benchmark.id));
END $$;""",
    """CREATE OR REPLACE FUNCTION platform_corporate_source_context(r jsonb) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE account simulation_accounts%ROWTYPE; visible simulation_accounts%ROWTYPE;
    pair simulation_benchmark_pairs%ROWTYPE; head simulation_facts%ROWTYPE; maximum bigint;
    identity instruments%ROWTYPE;
BEGIN
    PERFORM platform_task_source_identifier(r->'account_id','uuid',false);
    SELECT * INTO account FROM simulation_accounts WHERE id=r->>'account_id';
    IF NOT FOUND OR account.data_mode IS DISTINCT FROM 'fixture' OR
        account.instrument_id NOT LIKE 'TEST:%' OR account.role NOT IN ('strategy','benchmark') OR
        current_database() !~ '(^|_)test(_|$)' OR account.currency !~ '^[A-Z]{3,8}$' THEN
        RAISE EXCEPTION 'corporate source account scope invalid'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(account.binding_hash),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.state_hash),'hash',false);
    PERFORM platform_task_source_counter(to_jsonb(account.revision),0);
    SELECT * INTO identity FROM instruments WHERE id=account.instrument_id;
    IF NOT FOUND OR identity.currency IS DISTINCT FROM account.currency OR
        identity.verification_status IS DISTINCT FROM 'fixture' OR
        identity.venue IS DISTINCT FROM 'TEST' OR identity.timezone IS NULL OR
        length(identity.timezone) NOT BETWEEN 1 AND 64 OR
        NOT EXISTS(SELECT 1 FROM pg_timezone_names z WHERE z.name=identity.timezone) THEN
        RAISE EXCEPTION 'corporate source instrument scope invalid'; END IF;
    SELECT coalesce(max(sequence),0) INTO maximum FROM simulation_facts WHERE account_id=account.id;
    IF maximum IS DISTINCT FROM account.revision::bigint THEN
        RAISE EXCEPTION 'corporate source head invalid'; END IF;
    IF account.revision > 0 THEN
        SELECT * INTO head FROM simulation_facts
            WHERE account_id=account.id AND sequence=account.revision;
        IF NOT FOUND OR head.result_hash IS DISTINCT FROM account.state_hash THEN
            RAISE EXCEPTION 'corporate source head invalid'; END IF;
        PERFORM platform_task_source_identifier(to_jsonb(head.id),'hash',false);
    END IF;
    IF account.role='benchmark' THEN
        SELECT * INTO pair FROM simulation_benchmark_pairs WHERE benchmark_account_id=account.id;
        IF NOT FOUND OR account.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'benchmark_binding_hash' IS DISTINCT FROM account.binding_hash THEN
            RAISE EXCEPTION 'corporate source benchmark ownership invalid'; END IF;
        SELECT * INTO visible FROM simulation_accounts WHERE id=pair.strategy_account_id;
        IF NOT FOUND OR visible.role!='strategy' OR visible.id=account.id OR
            visible.instrument_id IS DISTINCT FROM account.instrument_id OR
            visible.currency IS DISTINCT FROM account.currency OR
            visible.data_mode IS DISTINCT FROM 'fixture' OR
            visible.release_id IS DISTINCT FROM account.release_id OR
            visible.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'strategy_binding_hash' IS DISTINCT FROM visible.binding_hash THEN
            RAISE EXCEPTION 'corporate source benchmark ownership invalid'; END IF;
    ELSE visible := account; END IF;
    RETURN jsonb_build_object(
        'account_id',account.id,'visible_account_id',visible.id,'account_role',account.role,
        'binding_hash',account.binding_hash,
        'pair_id',CASE WHEN account.role='benchmark' THEN pair.id END,
        'instrument_id',account.instrument_id,'currency',account.currency,'data_mode','fixture',
        'venue',identity.venue,'timezone',identity.timezone,
        'head_revision',account.revision,'head_state_hash',account.state_hash,
        'head_fact_id',CASE WHEN account.revision>0 THEN head.id END);
END $$;""",
    """CREATE OR REPLACE FUNCTION platform_valuation_source_context(r jsonb) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE account simulation_accounts%ROWTYPE; visible simulation_accounts%ROWTYPE;
    pair simulation_benchmark_pairs%ROWTYPE; head simulation_facts%ROWTYPE; maximum bigint;
BEGIN
    PERFORM platform_task_source_identifier(r->'account_id','uuid',false);
    SELECT * INTO account FROM simulation_accounts WHERE id=r->>'account_id';
    IF NOT FOUND OR account.data_mode IS DISTINCT FROM 'fixture' OR
        account.instrument_id NOT LIKE 'TEST:%' OR account.role NOT IN ('strategy','benchmark') OR
        current_database() !~ '(^|_)test(_|$)' OR account.currency !~ '^[A-Z]{3,8}$' THEN
        RAISE EXCEPTION 'valuation source account scope invalid'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(account.binding_hash),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.state_hash),'hash',false);
    PERFORM platform_task_source_counter(to_jsonb(account.revision),0);
    IF NOT EXISTS(SELECT 1 FROM instruments i WHERE i.id=account.instrument_id
        AND i.currency=account.currency AND i.verification_status='fixture') THEN
        RAISE EXCEPTION 'valuation source instrument scope invalid'; END IF;
    SELECT coalesce(max(sequence),0) INTO maximum FROM simulation_facts WHERE account_id=account.id;
    IF maximum IS DISTINCT FROM account.revision::bigint THEN
        RAISE EXCEPTION 'valuation source head invalid'; END IF;
    IF account.revision > 0 THEN
        SELECT * INTO head FROM simulation_facts
            WHERE account_id=account.id AND sequence=account.revision;
        IF NOT FOUND OR head.result_hash IS DISTINCT FROM account.state_hash THEN
            RAISE EXCEPTION 'valuation source head invalid'; END IF;
        PERFORM platform_task_source_identifier(to_jsonb(head.id),'hash',false);
    END IF;
    IF account.role='benchmark' THEN
        SELECT * INTO pair FROM simulation_benchmark_pairs WHERE benchmark_account_id=account.id;
        IF NOT FOUND OR account.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'benchmark_binding_hash' IS DISTINCT FROM account.binding_hash THEN
            RAISE EXCEPTION 'valuation source benchmark ownership invalid'; END IF;
        SELECT * INTO visible FROM simulation_accounts WHERE id=pair.strategy_account_id;
        IF NOT FOUND OR visible.role!='strategy' OR visible.id=account.id OR
            visible.instrument_id IS DISTINCT FROM account.instrument_id OR
            visible.currency IS DISTINCT FROM account.currency OR
            visible.data_mode IS DISTINCT FROM 'fixture' OR
            visible.release_id IS DISTINCT FROM account.release_id OR
            visible.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'strategy_binding_hash' IS DISTINCT FROM visible.binding_hash THEN
            RAISE EXCEPTION 'valuation source benchmark ownership invalid'; END IF;
    ELSE visible := account; END IF;
    RETURN jsonb_build_object(
        'account_id',account.id,'visible_account_id',visible.id,'account_role',account.role,
        'binding_hash',account.binding_hash,
        'pair_id',CASE WHEN account.role='benchmark' THEN pair.id END,
        'instrument_id',account.instrument_id,'currency',account.currency,'data_mode','fixture',
        'head_revision',account.revision,'head_state_hash',account.state_hash,
        'head_fact_id',CASE WHEN account.revision>0 THEN head.id END);
END $$;""",
    """CREATE OR REPLACE FUNCTION platform_confirmation_source_context(relation text, r jsonb) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE parent jsonb; account simulation_accounts%ROWTYPE; fact simulation_facts%ROWTYPE;
    pair simulation_benchmark_pairs%ROWTYPE; visible simulation_accounts%ROWTYPE;
    opening jsonb; result jsonb; decision timestamptz; due timestamptz;
    covers_from timestamptz; covers_through timestamptz;
BEGIN
    IF relation = 'confirmation_runs' THEN parent := r;
    ELSIF relation = 'confirmation_attempts' THEN
        SELECT to_jsonb(p) INTO parent FROM confirmation_runs p WHERE p.id = r->>'run_id';
        IF NOT FOUND THEN RAISE EXCEPTION 'confirmation source parent missing'; END IF;
    ELSE RAISE EXCEPTION 'confirmation source relation invalid'; END IF;
    PERFORM platform_task_source_identifier(parent->'id','uuid',false);
    PERFORM platform_task_source_identifier(parent->'account_id','uuid',false);
    PERFORM platform_task_source_identifier(parent->'order_id','hash',false);
    PERFORM platform_task_source_identifier(parent->'submit_fact_id','hash',false);
    SELECT * INTO account FROM simulation_accounts WHERE id = parent->>'account_id';
    IF NOT FOUND OR account.data_mode IS DISTINCT FROM 'fixture' OR
        account.instrument_id NOT LIKE 'TEST:%' OR account.role NOT IN ('strategy','benchmark') OR
        current_database() !~ '(^|_)test(_|$)' OR
        account.currency !~ '^[A-Z]{3,8}$' THEN
        RAISE EXCEPTION 'confirmation source account scope invalid';
    END IF;
    PERFORM platform_task_source_identifier(to_jsonb(account.binding_hash),'hash',false);
    IF NOT EXISTS(SELECT 1 FROM instruments i WHERE i.id = account.instrument_id
        AND i.currency = account.currency AND i.verification_status = 'fixture') THEN
        RAISE EXCEPTION 'confirmation source instrument scope invalid';
    END IF;
    SELECT * INTO fact FROM simulation_facts WHERE id = parent->>'submit_fact_id';
    IF NOT FOUND OR fact.account_id IS DISTINCT FROM account.id OR fact.operation != 'submit' OR
        jsonb_typeof(fact.payload->'request') IS DISTINCT FROM 'object' OR
        jsonb_typeof(fact.payload->'calendar') IS DISTINCT FROM 'object' OR
        jsonb_typeof(fact.payload->'calendar'->'sessions') IS DISTINCT FROM 'array' OR
        fact.payload->'request'->>'order_id' IS DISTINCT FROM parent->>'order_id' OR
        fact.payload->'request'->>'instrument_id' IS DISTINCT FROM account.instrument_id THEN
        RAISE EXCEPTION 'confirmation source original submit invalid';
    END IF;
    BEGIN
        decision := (fact.payload->'request'->>'decision_at')::timestamptz;
        due := (parent->>'due_at')::timestamptz;
        covers_from := (fact.payload->'calendar'->>'covers_from')::timestamptz;
        covers_through := (fact.payload->'calendar'->>'covers_through')::timestamptz;
        IF decision IS NULL OR due IS NULL OR NOT isfinite(decision) OR NOT isfinite(due) OR
            covers_from IS NULL OR covers_through IS NULL OR NOT isfinite(covers_from) OR
            NOT isfinite(covers_through) OR decision < covers_from OR
            decision >= covers_through THEN
            RAISE EXCEPTION 'confirmation source original submit invalid';
        END IF;
        SELECT s.value INTO opening FROM
            jsonb_array_elements(fact.payload->'calendar'->'sessions') WITH ORDINALITY s(value,n)
            WHERE (s.value->>'opens_at')::timestamptz > decision ORDER BY s.n LIMIT 1;
        IF NOT FOUND OR (opening->>'closes_at')::timestamptz IS DISTINCT FROM due OR
            (parent->>'created_at')::timestamptz < greatest(account.created_at,fact.processed_at) OR
            (parent->>'created_at')::timestamptz > due THEN
            RAISE EXCEPTION 'confirmation source original submit invalid';
        END IF;
    EXCEPTION WHEN OTHERS THEN RAISE EXCEPTION 'confirmation source original submit invalid'; END;
    IF account.role = 'benchmark' THEN
        SELECT * INTO pair FROM simulation_benchmark_pairs WHERE benchmark_account_id = account.id;
        IF NOT FOUND OR account.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'benchmark_binding_hash' IS DISTINCT FROM account.binding_hash THEN
            RAISE EXCEPTION 'confirmation source benchmark ownership invalid';
        END IF;
        SELECT * INTO visible FROM simulation_accounts WHERE id = pair.strategy_account_id;
        IF NOT FOUND OR visible.role != 'strategy' OR visible.id = account.id OR
            visible.instrument_id IS DISTINCT FROM account.instrument_id OR
            visible.currency IS DISTINCT FROM account.currency OR
            visible.data_mode IS DISTINCT FROM 'fixture' OR
            visible.release_id IS DISTINCT FROM account.release_id OR
            visible.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'strategy_binding_hash' IS DISTINCT FROM visible.binding_hash THEN
            RAISE EXCEPTION 'confirmation source benchmark ownership invalid';
        END IF;
    ELSE visible := account; END IF;
    result := jsonb_build_object(
        'account_id',account.id,'visible_account_id',visible.id,'account_role',account.role,
        'binding_hash',account.binding_hash,
        'pair_id',CASE WHEN account.role='benchmark' THEN pair.id END,
        'instrument_id',account.instrument_id,'currency',account.currency,'data_mode','fixture',
        'submit_fact_id',parent->'submit_fact_id','order_id',parent->'order_id',
        'due_at',platform_task_source_utc(parent->>'due_at'));
    RETURN result;
END $$;""",
    "DROP FUNCTION platform_forward_pair_v8_valid(simulation_benchmark_pairs,simulation_accounts,simulation_accounts)",
    "DROP FUNCTION platform_forward_account_v8_valid(simulation_accounts)",
)
