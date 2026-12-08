# Backend foundation

Implementation head: `0050_sensitive_access`, following `0049_operation_audit`
and `0048_stock_share_evidence`. Fresh current structure has 74 tables,
123 normal protections and 15 sequences, verified on new owned TEST targets.
The [login/logout acceptance](../docs/acceptance-sensitive-access-20261027.md)
covers independent registration, same-page history, normal API/browser and
database-unavailable feedback. Other sensitive entries remain in the plan.

The last recorded daily API/Worker version is0047/be5b94 on PG15433; see the
[original runtime acceptance](../docs/local-current0047-runtime-20261026.md).
This module did not migrate or restart it; those recorded PIDs are not a fresh
online check. Older acceptance counts and identities retain their original version.

## Calendar collection receipts: finite CLI/database acceptance

New normal metadata capture retains the original SDK-decoded stdout JSON, parent
request/receipt clocks and hashes. The0047 immutable receipt binds its original
calendar in the same transaction. It is not upstream wire evidence, publication
time or financial approval. Database `registered_at` is the INSERT clock, not a
commit timestamp; no old calendar receives a fabricated receipt.

```powershell
uv run --project backend python -m laicai.market.calendar_receipt_cli --help
uv run --project backend python -m laicai.market.calendar_receipt_cli collect
uv run --project backend python -m laicai.market.calendar_receipt_cli inspect --receipt $receiptId
```

The0047 acceptance used its explicitly verified target and original private
configuration. Current commands require the current schema; they do not imply
that a recorded daily target has been upgraded. Collect requires enabled normal market collection and existing
source/calendar approvals; a complete RR/read-only target preflight precedes
source IO. The write transaction and exact readback recheck its six-field identity.
Inspect reads only the explicit ID and complete calendar, with no source request,
lock, queue or latest fallback. Success follows transaction/session/pool cleanup,
including a bool-only witness for swallowed pool errors throughout owned lifetimes.
Default/help is inert; uncertain cleanup produces no successful ID.

The [finite normal-source/0047/backup-restore chain](../docs/acceptance-calendar-collection-receipts-20261026.md)
passed:19142 original SDK stdout bytes,365 metadata dates and242 sessions; exact
inspection, same-capture idempotence and a separately controlled transaction
failure retain the correct originals. Complete70/108/13 fingerprints,16 command
and native exit pairs, confirmed handle closes and normal PG smart-stop were
checked. Four main targets/archive remain retained; seven synthetic PG test
databases were separately cleaned. Final non-integration backend:25581 passed,
5 conditional skips; the first failed legacy-fixture run remains unchanged.

See the [module guide](../docs/calendar-collection-receipts.md). This is CLI/DB-only;
the old31 UI assets were archived unchanged and not validated for schema47. No
daily migration/restart or UI change occurred in that CLI/database case; the
subsequent runtime acceptance above is separate. The original packet-v1 six
blockers remain. Its historical f37 finite chain stays separate from subsequent
full-lifecycle pool-witness hardening and its217 pure checks.

## Private real-finance review candidate

The current `real_finance_packet_cli` exports candidate v2. It reads one explicit
510300 snapshot/view/receipt selection in a single RR/read-only transaction,
validates complete membership/calendar, exact retained SDK capture and fixed5/20 results,
then writes three new private originals: candidate JSON, a reference-only Markdown
index and a separate receipt. Reader/session/pool cleanup and exclusive file identity,
reopened bytes/hashes and aggregate16MiB admission precede the successful ID.
Existing directories and ACLs are never repaired or overwritten. Default/help is inert.

```powershell
uv run --project backend python -m laicai.execution.real_finance_packet_cli --help
uv run --project backend python -m laicai.execution.real_finance_packet_cli export --instrument XSHG:510300 --snapshot $snapshotId --view-context $viewContext --calendar-receipt $receiptId --output $newPrivateDirectory
```

The receipt must match the snapshot's exact original calendar, including the
complete rebuilt SDK capture and seal. Matching years/dates alone is insufficient.
Use a new child under an already verified private parent. Original source and
INSERT clocks stay in the payload; export clocks stay in the separate file receipt.
The current decoder accepts only v2; existing v1 originals remain untouched.
Implementation and the full non-integration backend suite passed:25639 tests,
5 conditional skips and1519 deselected integration cases. The
[v2 live isolated chain](../docs/acceptance-real-finance-review-candidate-v2-20261026.md)
passed:193 real bars in an initialization observation, exact first-pair stable
exports after a second distinct collection, and a closed mismatched-receipt refusal.
Thirteen original commands and normal owned-PG stop were independently checked;
two standalone empty/RR-read-only PG tests separately passed with zero skips
on another owned cluster, followed by normal PG stop and independent original-file
audit. Per-child ownership and cleanup remain the original fixture assertions;
the external before/after cluster inventory confirms no additional databases.
The daily API/Worker retains its separately recorded be5 startup identity.
See the [module guide](../docs/real-finance-review-packet.md) and
[historical v1 real-source acceptance](../docs/acceptance-real-finance-review-packet-20261026.md).
That earlier real backup/restored target kept `logical.test_scope=false` and its product
marker;193 rows,
two identical candidate/MD outputs and unchanged69/106/13 target snapshots were
verified. Ten command/native pairs and the owned PG stopped normally; the target
and archive remain retained. That case used execution sourcef37 while the daily
startup identity was e633; its original proof contains no restart or asset change.
The later0047 local runtime acceptance is separate.

Purpose remains `candidate_only`. Opening session/price/availability,
corporate-action as-of coverage, execution rules and exact-payload financial review
remain five blockers. The calendar SDK-decoded stdout is included, not upstream
wire evidence or historical commit/availability proof. Raw price responses are not
loaded/located, and public references were not reopened.
No provider, financial approval, business export right, UI or multi-day
acceptance follows from creating these private engineering files.

## Forward simulation v8: current implementation

The same-page simulation creator now checks server-owned execution terms, creates
an empty paired account atomically, and reconciles an unknown response using its
original command key. Explicit enable alone opens the future decision window and
the independent benchmark's first order. Accounts, financial jobs, proof readers
and scanner scope use the same frozen real/fixture identity contract. Real financial
source providers and approvals remain absent. The finite owned TEST natural-window
chain confirmed both original orders and actual restart deduplication; complete
product acceptance and real-market authorization remain open.
See the [implementation plan](../docs/forward-simulation-v8-plan-20261025.md) and
[finite acceptance](../docs/acceptance-forward-simulation-v8-20261025.md).

## Restored-copy read-only preview

The current source implements an explicit current-version backup-to-new-database
preview. It binds the complete target identity, runs only the normal local API with
RR/read-only business transactions, and shows a permanent restored-copy banner.
The three locking observation/prediction history routes are closed with403 and
honest unread notices; their normal readers and SQL locks remain unchanged.
Collection, account writes and exports stay disabled. No Worker is started.

From the repository root, use the existing explicit `LAICAI_BACKUP_*` configuration
(`ENABLED`, private `ROOT`, `PG_BIN_DIR`, and secret `RESTORE_ADMIN_URL`) and a current
capability-marked frontend build. Authentication follows the existing Settings;
configure the original password mode before a password-protected preview. Set
`$backupId` to the sealed archive's32hex ID and `$descriptor` to the absolute
`descriptor.json` returned by start; use a free local port:

```powershell
uv run --project backend python -m laicai.platform.restore_preview_cli --help
uv run --project backend python -m laicai.platform.restore_preview_cli start --backup-id $backupId --port 28059
uv run --project backend python -m laicai.platform.restore_preview_cli stop --descriptor $descriptor
```

Default/help performs no runtime IO. Start always restores another target; stop
uses its original control identity and retains the restored database. An unknown
outcome retains the private operation journal and safe operation ID; do not adopt
another listener, delete a retained target or infer success from process absence.

The [finite normal TEST acceptance](../docs/acceptance-restore-preview-20261025.md)
passed52 TCP bodies, four built widths with168 original bodies/8 same-response
copies/12 viewed images, complete69-table/106-protection/13-sequence equality and
normal lifecycle cleanup. Instrumented native clone consumption corroborates
complete original CDP bodies; it cannot replace missing bytes or prove old failures'
cause. Closed report tables/provenance were not expanded, and full-page sticky
header/skip-link capture artifacts are documented. This is not completeT20,
Worker recovery, multi-day processing or real financial permission.

API8000 then loaded the e633 source and31-file build after the
[normal same0046 cutover](../docs/local-current0046-t20-runtime-20261026.md) at
17:48UTC on October25 (October26 local time). The original PG/database identity,
research-only queues and disabled real-finance gates remain; no migration ran.
Twelve commands exited0 with native0,21 helper-held closes confirmed their BOOL,
and37 actual HTTP bodies plus the current stock page were checked. The private
personal backup has TOC-only verification; fullT20 and multi-day proof remain open.

## Personal application: historical October25 v8 startup

At14:31UTC, the same new personal database was normally migrated from0045 to0046,
and API8000 plus a research-only platform/research Worker were started with the
then-current `f81d4d…` source and the verified31-file frontend. Original services stopped
cooperatively. The69-table migration changed data only in `alembic_version`;
existing193 ETF revisions and stock v3 facts remain. A private custom backup was
checked with `pg_restore --list` only, not restore-tested. Subsequent read-only HTTP
reopened37 actual bodies (6 API,1 HTML,30 asset responses), and the current market
and simulation pages were viewed. See the [v8 runtime increment](../docs/local-forward-v8-runtime-20261025.md).
This is not four-width/filled-account UI, a new collection, real simulation permission
or multi-day proof. The original0045 startup and earlier increments below are historical.

The [current local runtime](../docs/local-current-runtime-20261025.md) started normally
at07:00:16UTC using a new empty0045 database on private PostgreSQL15433.
Open the [built market page](http://127.0.0.1:8000/?page=market); API8000 serves the
frontend directly, with no5173 Vite server. The normal research-only Worker uses
platform/research queues, concurrency1, and the same frozen source/configured target.
The new source capture contains193 ETF price revisions, one initialization snapshot,
fund information/distribution and stock profile/daily snapshots. No retained database
or TEST market fixture was copied. Registered releases, predictions/evaluations and
simulation accounts were zero at the07:03UTC read-only observation.

The [cash-source runtime increment](../docs/local-cash-runtime-20261025.md) records
subsequent normal collection and the07:22UTC cooperative API/Worker restart.
Actual HTTP shows510300's historical cash yield2.943992% using the10-23 price4.178,
stock notices/revision plus the separate interim report confirmation, and enabled
fund collection/60-second monitoring. Current controls/configuration are referenced
by the private root's `active-runtime.json`; original startup files remain historical.

At 08:40 UTC, a normal v3 profile CLI collection and normal API/research-Worker
restart loaded EPS TTM and average ROE into that personal database. The current
financial card shows the explicit 2026 Q2 source report: EPS 65.142936 yuan/share and
average ROE ratio 0.179543 (17.9543%). Original v2 rows and v1 schedule keys remain;
there are two profile snapshots and two receipts. Ten actual HTTP200 bodies and
the running page were checked at 08:43 UTC. The later 08:47 UTC read-only original-key
recheck has its own clock and saved SQL strings, not a backfill of that observation.
See the [financial-metrics acceptance and runtime increment](../docs/acceptance-stock-financial-metrics-20261025.md).

The earlier14:25 Beijing no-listener observation remains historical. The first failed
startup script and its unknown initdb outcome remain separate from the fresh passing
retry; the first HTTP-header capture unknown also remains unchanged. These observations
are not multi-day acceptance, natural next-due execution, actual formal issuance/maturity,
annual stock implementation/payment/TTM proof or real simulation permission.

## Current account read batching and shared benchmark reader

Account reconstruction preloads complete commands for at most32 facts at a time,
retaining the original full-prefix, environment, source-receipt and financial checks.
The two same-page benchmark projections share one fresh account-bound reader;
initial admission and each of the three explicit refreshes issue one benchmark GET.
The [finite owned0045 acceptance](../docs/acceptance-account-read-performance-20261025.md)
used67 strategy facts and the original benchmark submission: separately instrumented
TestClient command SQL counts were4/6; normal TCP-to-built UI passed four widths
with108 actual response bodies and unchanged69 tables/106 protections/13 sequences.
This is neither TCP SQL instrumentation, constant-cost reads, API RSS, reference-scale
performance, real simulation permission nor completeT16/T19 acceptance.

The2026-10-25 [independent personal-use review](../docs/baostock-prediction-use-review-20261025.md)
admits only the existing510300 source/evidence pair for private local direction research.
Derived exports and real financial gates stay closed. Natural formal issuance and
actual trading-day maturity remain unverified; policy/unit passes do not prove them.

Local availability was independently checked at2026-10-25 06:25UTC: ports8000/5173
had no listener; old Worker42224/40576 process objects had exited on October23.
These newly opened query handles do not replace historical original-handle or
lifespan receipts. Retained daily database identity was not queried or changed.
A separate current-version instance started at07:00:16UTC on a new0045 target;
see the current runtime record above. That does not relabel the old process or database.

## Independent stock cash evidence (0045)

600519 cash evidence has its own immutable snapshots/receipts and closed
`GET /api/v1/instruments/XSHG:600519/stock-cash-evidence`. Empty means
`not_collected`, never zero distributions. The GET uses one RR/read-only
transaction, accepts no query parameters and neither collects nor queues work.
Four original PDFs keep notice terms separate from the annual report's explicit
2025 interim confirmation. Annual implementation, payment, full economic coverage
and stock TTM remain unverified. The existing stock distribution section shows
core terms directly; original sources and revision details expand on the same page.

The finite CLI is independent of the Worker and defaults off. Only against an
explicitly selected current database, enable `LAICAI_STOCK_CASH_EVIDENCE_ENABLED=1`
for `uv run --project backend python -m laicai.market.stock_cash_evidence_cli collect --display-only`.
It performs no migration. Source IO is outside DB sessions; success requires the
transaction, session and pool to close normally. An unconfirmed result must be
investigated, not treated as rollback or blindly recollected. See the
[module plan](../docs/stock-cash-evidence-plan-20261024.md) for limits and acceptance scope.

The [finite normal-chain acceptance](../docs/acceptance-stock-cash-evidence-20261024.md)
passed a new 0045 database, normal CLI, actual TCP and four built-UI widths.
`backend/.venv/Scripts/python.exe scripts/accept_stock_cash_evidence_pg.py --run`
allocates only new owned TEST databases on an unused private 15432 cluster and
an unused 8044 API; help/default allocate nothing. The original parent300s/case220s
budgets include four storage cases before the source/browser case. No existing
occupant or retained database is adopted. Unknown outcomes retain their data and
credential; success checks originals before removing only its own five TEST
databases and smart-stopping PG. The first failed run remains unknown and retained,
with a separate verified PG-only normal stop. This is not a daily cutover, Worker,
economic coverage, annual implementation, payment, TTM or authentication acceptance.

## Recent finite acceptance

The [timeline performance acceptance](../docs/acceptance-incident-timeline-performance-20261024.md)
reuses only the snapshot schema validator and projects at most 20 public entries
after revalidating the complete original prefix on every request. Hidden events,
ACK copies and cross-fault progress anchors still reject; there is no trusted-result
cache or SQL 20-row admission shortcut. From the repository root, run
`backend/.venv/Scripts/python.exe scripts/accept_incident_timeline_pg.py --run`.
Only exact `--run` creates a new owned PostgreSQL 17 cluster on unused 15432; the
parent budget is 300 seconds and the case 220. Default/help allocate nothing. The normal
API runs in a same-process Uvicorn thread on its own held ephemeral loopback socket,
not an independent API child. Seven runtime gates stay closed; 201 synthetic
Findings use the normal writer, with no Worker, source collection, browser or build
requirement. The finite actual TCP run, full-prefix equivalence and independent
cleanup passed; mixed Python heap is not API RSS or a hardware/SLA result.
Unknown outcomes preserve their database and credentials; successful runs remove
only their owned TEST database and temporary credential, smart-stop PG normally,
and preserve data directories and raw evidence. Daily0033 and real permissions stay
unchanged; constant-cost reads, full T19 and multi-day operation are not implied.

The [persistent Worker alert/recovery acceptance](../docs/acceptance-worker-alert-recovery-20261024.md)
passed one controlled TEST post-read delivery failure, the original 60-second retry,
normal API monitoring and four pre-opened built-page projects. Current attention and
fixed-list cutoffs remain distinct; a count decrease alone never proves recovery.
From the repository root, build the current frontend first, then run
`backend/.venv/Scripts/python.exe scripts/accept_worker_alert_recovery_pg.py --run`.
Only exact `--run` creates a new owned PG17 cluster on unused 15432 and normal API
on unused 8044; the parent pytest cap is 420 seconds, browser 280, API 300.
Default/help allocate nothing. It never adopts occupied ports or daily data.
Both financial chains and four supported strategy/comparison exports are verified;
hidden benchmark provenance is not a strategy-export document. Successful resources
exit normally and only the owned TEST database is removed. Unknown outcomes retain
their databases/credentials and original receipts, even after a separate later stop.
This finite case is not multi-day, real-source, amount-UI or full T18/T19 acceptance.

The separate [current partial-fill product restore acceptance](../docs/acceptance-current-worker-partial-backup-20261024.md)
passed original 900-request/500-fill/400-cancel accounting, dividend/split and fixed
reports through normal product backup/restore, then five original 15-minute due
rechecks. Four normal `--once` Workers exited naturally; this is not a persistent
loop, TCP/browser or multi-day claim. From the repository root,
`backend/.venv/Scripts/python.exe scripts/accept_current_worker_partial_backup_pg.py --run`
creates only a new owned PG17 cluster on unused 15432. The 90-second source and
1050-second target wait/Worker bounds are separate; outer pytest cap is 1500 seconds.
Unknown outcomes preserve resources; never reuse its retained databases or reclaim
an occupied port. The first parent failure and its later stop remain separate.

The independent [SSE regular-session reference](../docs/exchange-session-reference.md)
stores four pinned official originals and actual receipt clocks. Its explicit finite
CLI is `python -m laicai.market.exchange_schedule_cli collect --reference-only`.
Only use a new or explicitly approved current target. The same-page source inventory
has a separate manual expansion; its GET does not collect, write or grant permissions.
Regular sessions are not actual opening/liquidity evidence or complete exceptional closures.

Independent [local security records](../docs/security-audit.md) add one immutable
table, not an incident/monitor alias. The existing write-origin guard captures
only its three explicit denials; it preserves the original 403 and never logs raw
requests or credentials. Open Settings and expand 本机安全记录 for a private,
manual, same-page history. `GET /api/v1/system/security-audit?limit=20` uses one
RR/read-only transaction and a 15-minute fixed cursor context; page-and-anchor
verification is not an independent replay of the complete history.

Four owned PG/ASGI cases passed on the historical 0043 66-table/100-protection/13-sequence
schema. Run `backend/.venv/Scripts/python.exe scripts/accept_security_audit_pg.py --run`
from the repository root for a fresh bounded cluster; this is not a TCP/Worker
test and never adopts daily or retained databases. All earlier recovery evidence
below retains its original 0042 schema/counts.

Cash-source recovery adds one immutable event chain, an explicit preview/apply/result
CLI and one-use consumption inside the normal Worker due check. It never rewrites
the original unknown result. The inherited local lifetime guard and original
database/source anchors must match before a future check is authorized.
Six actual owned PostgreSQL cases passed with 65 tables/97 protections/13 sequences;
three Windows OS cases and one guarded upstream collection passed separately.
The strict v2 status and inline recovery display passed a separate finite
[acceptance](../docs/acceptance-fund-cash-recovery-status-20261023.md): seven owned
PG cases, eight actual in-process ASGI read states, original-byte cross-stack
parsing and twenty four-width built-browser cases. GET never probes guards or
collects; registered intent is not current readiness. A later owned
[real-process acceptance](../docs/acceptance-fund-cash-recovery-process-20261023.md)
passed actual recovery CLI commands and two normal finite pre-due Workers:
the original pending keys/intent stayed fixed and the permit was not consumed.
Only the separate collection CLI recorded `not_due`; Worker scans recorded
`returned`, not a source result. A later independent
[natural-due acceptance](../docs/acceptance-fund-cash-recovery-natural-20261024.md)
passed one original due time and one restart in another owned0042 database;
it does not establish multi-day operation. See
[scope and commands](../docs/fund-cash-recovery-plan.md). The 0041 storage
counts below describe that earlier stage, not the current schema.

The explicit `scripts/accept_fund_cash_recovery_pg.py --run --natural` profile
passed the separate original0042 due boundary above. A new run still admits only 90-120 real
seconds before the original next 00:05 Beijing, before resource access; outside
that window exits2, not success. New preparation/wait bounds are separate from
the 90-second finite Worker stage (65+20 caps) and unchanged source50/55 limits.
See the [execution plan](../docs/fund-cash-recovery-natural-plan-20261023.md).

Fund cash source storage adds two immutable tables, without prices, rates or
account writes. `fund_cash_sources.collect_and_publish(engine)` performs the
bounded collection outside a database session, then commits facts and receipts.
`load_source` is SELECT-only; its caller owns the RR/read-only transaction. Exact
retries preserve the first receipt and registration time; a bad latest head never
falls back. Source UTC strings retain seven fractional digits. Registration is
separate and validated at its original instant, not against a new read TTL.

Two owned PostgreSQL runs passed all 12 cases, including normal live collection,
commit and independent readback. All 24 temporary databases were removed and
independently checked by name and OID. Current fresh structure is 64 tables,
95 protections and 13 sequences. Storage alone does not prove rate or UI delivery.
The subsequent independent `cash-yield` GET requires an exact public ViewContext
and one RR/read-only snapshot, revalidating its own saved price seal and latest
source receipt. It preserves the actual quote cutoff while separately capping
public knowledge at the earlier quote cutoff or price-day end. No GET collects.
Normal source/provider/publisher-to-GET and historical original-HTTP-to-built-UI
checks passed; this is not TCP/browser, automatic scheduling or daily0033 cutover.
See the [implementation plan](../docs/cash-yield-plan-20261023.md).

ETF saved-seal reads validate the complete original calendar and member dates
before passing only each bar's matching original session to the unchanged frozen
bar verifier. Calendar metadata, source/price/hash/time checks and the returned
full calendar stay unchanged. No cross-request trust cache or new migration is
introduced. See the [performance plan](../docs/market-seal-performance-plan-20261023.md).

From the repository root, a detached synthetic CPU comparison is reproducible:

```powershell
backend/.venv/Scripts/python.exe scripts/benchmark_market_seals.py --bars 190 1250 --samples 7 --warmup 1 --reference
```

It retains every monotonic sample and reports nearest-rank P95 (with seven
samples this is the maximum), not HTTP latency, real five-year market coverage
or the PRD capacity target. Optional `--output` requires a fresh direct file
under repository `artifacts/`; inputs stay within the writer's 5000-row limit.

The [finite acceptance](../docs/acceptance-market-seal-performance-20261023.md)
separately records one owned0040 PG/TestClient baseline. To repeat its resource
case, explicitly set `LAICAI_MARKET_SEAL_PERFORMANCE_PG=1`,
`LAICAI_E2E_DATABASE_ISOLATED=1` and a private
`LAICAI_MARKET_SEAL_PERFORMANCE_TEST_ADMIN_URL` using loopback15432/laicai and
logical placeholder `laicai_test_market_seal_performance_admin`, then run
`backend/.venv/Scripts/python.exe -m pytest backend/tests/test_market_seal_performance_pg.py`.
Never print the URL or use a
daily/retained database. The test creates/migrates its random marked TEST target,
preserving it if cleanup cannot be confirmed. Optional fresh absolute
`LAICAI_MARKET_SEAL_PERFORMANCE_PG_OUTPUT` stays under repository artifacts.
The measured 3×20 requests exclude 3×3 warmups and three separate RO witnesses;
response parsing/hashing, disk output and catalog fingerprints are outside the
timer. Full50/10/10 capacity, normal TCP, browser and batch goals remain unverified.

Current ETF bars and ready stock-daily reads require a same-response
`market-coverage/v1` projection; not-collected stock explicitly returns null.
Original facts and hashes stay immutable. ETF overview/bars now revalidate the
selected snapshot's own complete publication seal in RR/READ ONLY, independently
of its possibly older formal strategy. Shared source-completion rules distinguish
complete, later completed sessions absent from this snapshot, and unknown beyond
the original calendar. Real BaoStock uses 17:30 Beijing, not the fixture's
calendar-close-plus-30-minute rule.
Historical prices survive status expiry; invalid anchors fail closed. No new
schema, collector or permissions were added. See the [contract](../docs/market-coverage-state-contract.md)
and [finite acceptance](../docs/acceptance-market-coverage-state-20261023.md).

The same bars/stock-daily response now also requires `session_projection`:
null for unavailable/unknown, otherwise `market-session-projection/v1` with
every exact later completed date from that original calendar. It inherits the
same coverage anchor, checked time and deadline; no extra query or collection
is initiated. Complete coverage uses an empty list. Missing members inside a
sealed snapshot still reject; never insert null prices or derive dates from
weekdays. The full 10000-session bound is distinct from the 5000-Bar bound.
Unavailable bars alone explicitly carries null; other empty sections do not.
See the [new finite acceptance](../docs/acceptance-market-session-projection-20261023.md).

```powershell
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_market_session_projection.py backend/tests/test_market_coverage.py backend/tests/test_market_all_range.py
```

`test_market_coverage_pg.py` has four pure cases and an independently opted-in
owned0040/TestClient case. It requires `LAICAI_MARKET_COVERAGE_PG=1`,
`LAICAI_E2E_DATABASE_ISOLATED=1` and a privately set
`LAICAI_MARKET_COVERAGE_TEST_ADMIN_URL`: only loopback15432/laicai with logical
placeholder `laicai_test_market_coverage_admin` is admitted. The random marked
TEST database is created/migrated normally and removed only after confirmed exit;
never supply a daily/retained target. Optional fresh absolute
`LAICAI_MARKET_COVERAGE_PG_OUTPUT` stays inside repository artifacts. The recorded
17 GETs preserve all 62 tables/91 protections/13 sequences; clocks and stock
prices are explicitly engineering fixtures, not live collection. Actual saved
HTTP DTO replay separately requires `LAICAI_MARKET_COVERAGE_CROSSSTACK=1`, isolation
and that exact output directory; default skips never read ignored artifacts.

Current snapshot all-range reads passed a separate owned0040/TestClient acceptance:
normal migration CLI, historical TEST publications400→401 and20 actual GETs.
Fixed old contexts retain400 rows; interval=all with omitted context selects401,
while default3m remains unchanged. Explicit empty/blank contexts reject rather
than selecting latest. Research withdrawal preserves prices but hides all MA
and strategy IDs; history errors explicitly retain no-store. No Worker, source,
listener or daily0033 reload was part of this case. See the
[finite acceptance](../docs/acceptance-market-all-range-20261022.md).

`test_market_all_range_pg.py` defaults to pure tests plus an explicit integration
skip. Its owned-resource case requires `LAICAI_MARKET_ALL_RANGE_PG=1`,
`LAICAI_E2E_DATABASE_ISOLATED=1` and a privately configured
`LAICAI_MARKET_ALL_RANGE_TEST_ADMIN_URL`. Only loopback15432/laicai with the logical
placeholder `laicai_test_market_all_range_admin` is admitted; never print the URL.
It creates a random ownership-marked TEST database, uses normal migrations and
cleans only that target after confirmed reader/session exits. An optional fresh
absolute `LAICAI_MARKET_ALL_RANGE_PG_OUTPUT` must stay within repository artifacts.
Do not point this test at existing daily/retained databases.

`test_market_long_history_pg.py` independently exercises explicit TEST weekdays
over five calendar years. Default runs perform 55 pure checks and skip the single
owned-PG node; collection does not connect to a database. Its resource case needs
`LAICAI_MARKET_LONG_HISTORY_PG=1`, `LAICAI_E2E_DATABASE_ISOLATED=1` and a privately
configured `LAICAI_MARKET_LONG_HISTORY_TEST_ADMIN_URL`: only the complete
`postgresql+psycopg` URL at loopback port 15432, role `laicai`, and logical placeholder
`laicai_test_market_long_history_admin`, password and no query/PG overrides is
accepted. Never print that URL or supply a daily/retained database. Optional fresh
absolute `LAICAI_MARKET_LONG_HISTORY_PG_OUTPUT` stays under repository artifacts.
The test creates/migrates a random marked 0040 target, normally publishes 1305→1306,
then runs 20 normal TestClient GETs using a separate application engine. It retains
actual response bytes and per-GET 62-table/protection/sequence fingerprints; old
full prefixes survive append and TEST research withdrawal. Only its exact owned
target is removed after confirmed lifecycle/session exits; unknown preserves it.
The 5000/5001 boundary is pure preparation, not HTTP 5000 or real five-year coverage.
No Worker, TCP listener, browser, natural collection or daily 0033 cutover is part
of this test. See the [plan](../docs/market-long-history-pg-plan-20261023.md) and
[finite acceptance](../docs/acceptance-market-long-history-pg-20261023.md).

At that historical 0040 stage, fresh databases had 62 public tables and 91 enabled non-internal
triggers and 13 sequences. The independent stock-daily module and its current
acceptance limits are documented below; historical 0039 results remain 0039.
That revision also implemented the shared stock-daily due check and strict 14/v4
scan contract, without another migration. Its finite normal-Worker first collection,
distinct not-due restart, actual API and four-width UI passed in a new owned TEST
database; see the [acceptance](../docs/acceptance-stock-daily-refresh-20261021.md).
Natural 17:35 due, continuous/multi-day operation and daily0033 cutover remain unverified.

The recorded 0040 seven-source `stock-profile/v2` plus independent daily chain also
passed a fresh owned TEST run: normal research-only Worker collection, a distinct
not-due restart, normal8045 API and four real built-browser projects. The finite
case passed in77.73s; current profile PG60 and final non-integration backend16075
passed (1390 deselected, not passes). These overlapping results are not added.
See the [current-chain acceptance](../docs/acceptance-stock-profile-current-chain-20261021.md).
This is not raw replay of all seven source responses, natural12-hour renewal,
continuous/multi-day operation or a daily0033 cutover.

Recorded0039 normal-API natural delivery passed a separate owned TEST run: source
created after actual cycle1 HTTP confirmation, exact atomic delivery in cycle2,
four real browser projects, normal lifespan shutdown and independent DB/port
cleanup. API held77.299385s; final non-integration backend14725 passed/1369
deselected. See the [result](../docs/acceptance-api-monitor-natural-delivery-20261021.md)
and [plan](../docs/api-monitor-natural-delivery-plan-20261021.md). This does not
complete T18/T19, change daily0033 or establish a true20-row pagination boundary.

The finite entry is
`python backend/tests/current_api_monitor_acceptance.py --once --with-ui` from
the root using the existing backend venv. It requires
`LAICAI_CURRENT_API_MONITOR_ACCEPTANCE=1`,
`LAICAI_E2E_DATABASE_ISOLATED=1`, `LAICAI_API_MONITOR_LIVE_E2E=1` and the privately
set `LAICAI_CURRENT_API_MONITOR_TEST_ADMIN_URL`: only the loopback15432/laicai
logical placeholder `laicai_test_api_monitor_admin` is accepted. Actual databases
are newly owned random TEST names; this is never a daily-service launcher.
Omit `--with-ui` for backend-only evidence, explicitly UI not_run. Never print
the private URL. Unknown commit/exit/session outcomes retain the owned database.

Recorded0039 G v2 passed an actual owned nonempty restore and 908-second normal
Worker run. Five naturally due checks produced exact source IDs48–52 while the
old47-row prefix, 50 stable tables and complete financial/report/export history
stayed fixed. Root independently confirmed both databases/OIDs, three Workers
and parent processes removed. Full non-integration backend passed14377/1369
deselected. See the [result](../docs/acceptance-current-worker-journal-restore-20261021.md)
and [plan](../docs/current-worker-journal-restore-plan-20261021.md).
This Worker-only result does not establish API monitor delivery, restored UI,
multi-day stability or full T18/T19. Daily0033 is unchanged in schema/processes;
its natural stock refresh retries recorded SOURCE_REJECTED, not v2 success.

Earlier0039 per-window source capture,
fixed registered-prefix and original-consumption proofs passed finite acceptance:
13 owned PG cases, 1 final actual-DTO cross-stack case, 11 offline browser cases;
backend14312 passed, frontend4428 passed/12 skipped (overlapping scopes).
See the [result](../docs/acceptance-decision-source-lifecycle-20261021.md),
[plan](../docs/decision-source-lifecycle-plan-20261021.md) and
[contract](../docs/decision-source-lifecycle.md). That finite source acceptance did
not establish Worker processing; the separate recorded0039 G result above
covers only its stated restore/recheck scope, not a new 0040 run. Full T19 and multi-day operation remain
unaccepted; daily0033/loaded services remain unchanged.

Earlier0038 pair-comparison lifecycle passed
finite acceptance: 8 owned PG cases, 1 final actual-DTO cross-stack case and
11 offline browser cases. Complete and incomplete reports are faithfully reproduced;
returning to old report A after incomplete B is legitimate, not a new report.
Full non-integration backend passed13420; frontend passed4334/11 skipped, with
overlapping scopes not added. See the [result](../docs/acceptance-comparison-source-lifecycle-20261021.md),
[plan](../docs/comparison-source-lifecycle-plan-20261021.md) and
[contract](../docs/comparison-source-lifecycle.md). Daily0033 is not upgraded;
that stage did not cover decision-window sources, current-head Worker or full T19.

Earlier0037 company-action lifecycle passed
finite acceptance: 7 owned PG cases, 1 final actual-DTO cross-stack case and
11 offline browser cases; see the [result](../docs/acceptance-corporate-source-lifecycle-20261021.md),
[plan](../docs/corporate-source-lifecycle-plan-20261021.md) and
[contract](../docs/corporate-source-lifecycle.md). Earlier0036 valuation source capture,
fixed-prefix/original-report proofs and same-page history passed finite acceptance:
7 owned PG cases, 1 actual public-DTO cross-stack check and 11 offline browser cases.
See the [result](../docs/acceptance-valuation-source-lifecycle-20261021.md) and
[contract](../docs/valuation-source-lifecycle.md). Confirmation0035 source capture,
write-time public projection, immutable-prefix proofs and same-page history are
implemented; the finite owned PostgreSQL group passed 10, actual public DTO
cross-stack passed 1 and offline browser checks passed 10. See the
[result](../docs/acceptance-confirmation-source-lifecycle-20261021.md) and
[contract](../docs/confirmation-source-lifecycle.md). This is not cold-network API,
current-head Worker persistence or complete T19 acceptance. Daily0033 and loaded services
remain unchanged; the 0034 results below retain their original version and scope.

The single current G tool is v2 with an exact source-journal delta proof and a
separate [actual0039 acceptance](../docs/acceptance-current-worker-journal-restore-20261021.md).
Its current code targets 0040; the recorded experiment is not relabeled or proof
of an actual 0040 restored-Worker run.
Daily0033 is never used for this experiment. The old0034 result below retains its
original version and scope.

Earlier 0034 T18G passed actual nonempty report restore and subsequent normal
Worker processing in two new owned TEST databases. Before startup all 55 tables,
71 protections and 13 sequence states matched; the restored Worker then ran
904.74 seconds until all five original 15-minute financial checks naturally
became due. Financial/report/export history and 46 stable tables stayed unchanged;
only closed operational deltas were accepted. Both database OIDs781979/783325,
test processes and tools were independently confirmed removed; daily0033 stayed
unchanged. The first rejected run remains failed; its missing metadata allowance
was corrected and tested before the fresh second experiment. The final overlapping
offline group passed461; full non-integration backend passed11523/1326 deselected.
No production financial code, frontend, migration, dependency or schedule changed.
See the [T18G result](../docs/acceptance-current-worker-report-restore-20261021.md)
and [finite plan/command](../docs/current-worker-report-restore-plan-20261021.md).
This does not prove restored UI/downloads, multi-day stability, real permissions
or daily financial activation; T18 remains open.

Earlier 0034 T18F now also passed one new owned TEST integer-split experiment.
The normal Worker confirmed both original orders, processed the originally
sealed dividend and 2:1 split, then valued the independent current-close raw50.5
sample and compared the accounts. Original fill/entitlement quantities remain
300/900; final holdings are 600/1800 with unchanged cash and total costs.
One actual restart kept all 15 facts, 18 commands, four valuation reports,
two comparisons and fixed exports unchanged. Both comparisons retain four
missing historical closes; this is not real performance or a complete curve.
The two Workers and new database OID777979 were independently confirmed removed,
daily 0033 unchanged. The overlapping offline boundary group passed 604;
the full non-integration backend passed 11062, with 1326 deselected.
No production financial code, frontend, migration or schedule changed.
See the [T18F result](../docs/acceptance-current-worker-split-20261021.md)
and [finite plan/command](../docs/current-worker-split-plan-20261021.md).
This F evidence alone does not prove restored processing; see T18G above.
Multi-day stability and daily financial activation remain open.

Fresh0040 T18E has separately passed the same Worker-to-GET-route-to-built-UI
chain in a new owned TEST database: bilateral original confirmations, cash
dividend, nonempty valuation/comparison, restart, four browser projects and 16
actual downloads. After stopping the API, all 62 tables, 91 protections, 13
sequences and financial snapshots matched. The 343 offline tests and actual
resource cleanup are recorded in the [current result](../docs/acceptance-current-worker-ui-current-20261023.md).
The preview uses a test lifespan; this does not verify normal runtime identity,
automatic monitoring, multi-day processing or daily0033 activation.

Earlier 0034 T18E also passed the real same-page API/UI boundary in another
new owned TEST experiment. Two normal Workers produced the financial chain;
the current normal GET handlers and built frontend then passed all four viewports
and 16 actual hashed downloads. Financial row locks stayed intact: GET/HEAD and
SQL-side-effect guards are not PostgreSQL READ ONLY. After the bounded API stopped,
all 55 tables, structure/protection, 13 sequence states and financial snapshots
matched the stopped-Worker baseline. The owned API/Workers/database were cleaned,
daily 0033 and its processes unchanged. A two-declaration holding-ID CSS fix has
old-build red and new-build five-width regression evidence. Final backend:
10652 passed, 1326 deselected; overlapping new boundary tests: 339 passed.
Frontend: 3857 passed, 7 opt-in skipped; real browser: 4 passed; separate synthetic
layout: 15 passed. See the [T18E result](../docs/acceptance-current-worker-ui-20261021.md)
and [finite workflow](../docs/current-worker-ui-plan-20261020.md).
This does not complete T18, real simulation, multi-day, split or restored processing.

Earlier 0034 TEST nonempty valuation/comparison acceptance passed in two new
owned databases. Normal Workers confirmed the original orders, processed the
dividend and produced current-close reports; each scenario restarted once.
The priced endpoint has equity 100540/101620; the missing-price endpoint keeps
nulls. Both comparisons preserve four missing historical closes and remain
incomplete. All financial facts, immutable reports, sealed inputs and fixed
strategy/comparison exports stayed unchanged. The four Workers and both databases
were cleaned, with daily 0033 untouched. Final non-integration backend tests:
10313 passed, 1326 deselected; the overlapping offline group passed 720. No UI,
HTTP download, real performance, split, multi-day or restored Worker claim is
made. See the [T18D result](../docs/acceptance-current-worker-valuation-20261020.md)
and [bounded command](../docs/current-worker-valuation-plan-20261020.md).
The prior [T18C actual backup/restore](../docs/acceptance-current-worker-restore-20261020.md)
and [T18B dividend](../docs/acceptance-current-worker-dividend-20261020.md)
evidence remains independent; no retained database is adopted or upgraded.

As of 2026-10-25 this is a single-version personal application. The only supported
code schema head is `0046_forward_simulation`, following `0045_stock_cash_evidence`, `0044_exchange_schedule`, `0043_security_audit`, `0042_fund_cash_recovery`, `0041_fund_cash_sources`, `0040_stock_daily_display`, `0039_decision_source_events`, `0038_comparison_source_events`, `0037_corporate_source_events`, `0036_valuation_source_events`, `0035_confirmation_source_events`, `0034_stock_distribution_queries`, `0033_stock_profiles`,
`0032_fund_profiles`,
`0031_task_source_deliveries`,
`0030_task_source_events`,
`0029_alert_ledger`, `0028_decision_receipts`,
`0027_fund_distributions`, `0026_strategy_observations`
and the normal `0017_comparison_reports` business chain. The retired `0018`–`0025` revisions
are not migration ancestors. Historical multi-version execution
services, routers and product-reader APIs have been removed. Do not connect the
retained `0018`–`0025` experimental databases or downgrade them. Business history,
financial manifests and immutable reports remain; mismatched environments are
rejected, not silently recalculated. Retired service documentation is archived
locally and removed from the working tree. See
[the cleanup record](../docs/single-version-cleanup.md).

On October20 the user's fresh-database choice was applied to the historical target
`laicai_local_20261020` (OID 648138): normal migration reached 0033 with 53 public
tables and empty business/queue state. Daily API 8000, frontend 5173 and a single
research-only Worker used that database and the0033 schema baseline at that time. The API had
loaded the stock-semantics update (actual PID24964, launcher33728); the
Worker42224/40576 then retained earlier code because reload was policy-blocked. Both
were observed exited on October25; this does not retrofit an original graceful-exit witness.
Do not reload current0045 code into that unchanged daily0033 database, migrate
it for a test, relabel it or bypass an execution-policy block. Historical five-gate checks
matched, and all13 `worker_scan.v3.*` components were readable; old12/v2 records
are not a fallback. The temporary candidate API on 8041 is stopped.
During that October20 run the normal Worker collected 190 real ETF bars, one October 20 formal fixed-MA
observation, official fund/distribution profiles and a fresh seven-source stock
batch. Stock collection succeeded at 17:41:24 Beijing time; its next check at
05:41:24 the next day is a persisted plan, not proof of execution. Stock quote
and valuation fields still explicitly refer to October 19, not live prices.
At that historical start user releases/accounts were empty and real prediction/simulation
was closed. Current personal-use source policy is described above; no actual formal
issuance/maturity or real financial enablement follows from that policy.
See [the historical startup record](../docs/current-local-start-20261020.md).
The old 0032 Worker/API were ownership- and idle-checked, then stopped through
normal permitted operations after the user's explicit direction; an earlier
blocked operation was not bypassed. Their database `laicai_local_20261019` was
only read for cutover checks, never upgraded, copied or deleted. Its earlier
restart and next-due acceptance remain [historical evidence](../docs/current-local-start-20261019.md),
not evidence about the new database. Do not recreate the new target or reuse
its exclusive preparation receipt. New-target restart retention, next-due
checks, multi-day recovery and financial execution remain unverified.
The former daily database and retained account-chain source remain untouched
(previously recorded at 0028); they were not read, upgraded or copied for this
startup. Current code correctly rejects their old schema.
Do not upgrade a retained source just to satisfy a test.
Use a new owned isolated database, or an explicitly approved backup-and-upgrade
workflow. Historical retained-read acceptance commands below describe their
recorded 0028 baseline, not current-code readiness on an unupgraded database.

Python 3.12, FastAPI, PostgreSQL, SQLAlchemy/psycopg, Alembic and Procrastinate.
The catalog/watchlist module supports persistent local favorites. The research pipeline
adds immutable daily-bar revisions, calendar/input snapshots, MA observations and
persistent, fenced worker attempts. BaoStock anonymous daily ETF data now supports
real `XSHG:510300` research; its independent calendar review and publication rule
are documented in [the source review](../docs/baostock-source-review.md).
Synthetic financial tests do not prove real account execution or trading.

## Stock daily display (0040; finite acceptance passed)

`0040_stock_daily_display` normally follows 0039 and adds only independent
`stock_daily_snapshots` and `stock_daily_receipts`, with four immutability
triggers and no new sequence. Normal publication changes only the fixed stock's
daily display capability and verification status, not ETF observations,
financial facts or research/simulation permissions. Content snapshots and later
collection receipts have independent deterministic IDs; reuse preserves original
snapshot times, while each new receipt preserves its actual collection times.

The fixed source is `baostock-600519-daily-display/v1`: exact `sh.600519`,
unadjusted daily prices in CNY/share, volume in shares and amount in CNY.
It checks the complete reviewed 2026 calendar and rows from 2026-01-05 through
the most recent date completed by 17:30 Asia/Shanghai at actual collection start.
Suspended rows keep their status and zero volume/amount; missing dates are not
filled. Source receipt times are not upstream publication timestamps. This is
personal local display only, not live quotes, total return or redistribution.

`LAICAI_STOCK_DAILY_DISPLAY_ENABLED=0` is the independent default. After privately
setting `LAICAI_DATABASE_URL` to a separately approved current0040 target, this
explicit command from the repository root makes one shared due check; it does
not force collection, bypass a busy lease or migrate the database:

```powershell
$env:LAICAI_STOCK_DAILY_DISPLAY_ENABLED = "1"
.\backend\.venv\Scripts\python.exe -m laicai.market.stock_daily_collection --once
```

The same gate now controls the current Worker's independent `stock_daily`
producer in the complete 14/v4 scan. CLI and Worker use the same persisted plan
and physical lease; `busy`/`not_due` are successful command exits, not successful
collections. Neither HTTP GET nor a page refresh collects. No DB transaction is
held during source IO. The 45-second transport budget includes bounded exit
confirmation; an unconfirmed
child is quarantined rather than silently followed by another collection.
Never reload current0040 code into the unchanged daily0033 database or enable
this entry against daily/retained data to satisfy an acceptance test.

`GET /api/v1/instruments/XSHG:600519/stock-daily` reads the latest saved receipt
in one RR/READ ONLY transaction, without flush, source IO or queued work, and
returns `Cache-Control: no-store`. Optional `snapshot_id` and `receipt_id` must
be supplied together and bind the same saved history; a missing or mismatched
anchor is rejected, not replaced with latest. Bad newest data never falls back.
The closed `stock-daily-read/v1` envelope has six fields:
`contract`, `instrument_id`, `availability`, `reason_code`, `snapshot`, `receipt`.
Before collection, availability is `not_collected` and both objects are null.
Ready snapshots contain `id`, three original UTC timestamps and `fact`; receipts
contain `id`, `ordinal`, `snapshot_id`, three UTC timestamps and `evidence_digest`.
The fact includes every normalized row, its raw-row hash and source review hash.

Finite acceptance passed: the final newly owned run collected 190 actual rows
through normal `collect_and_publish`, replayed the stored fact/receipt, then
passed normal8045 API reads and four real built-browser projects. Main price
and curve share one fact; local range changes keep daily GET count at one.
Eight actual viewport images were checked, including a complete single-line
amount at 305px. Backend non-integration15126 passed; frontend4620 passed/12
conditionally skipped; owned PG5 passed, with overlapping scopes not added.
All fifteen newly created test databases and temporary API sessions/processes
were independently confirmed removed; daily0033 and its loaded services remain.
Original failed receipts stay failed, including the legitimate equal-timestamp
locator failure and the stale PowerShell schema literal fixed by a sync regression.
This did not exercise the CLI argument layer, daily automatic refresh, research,
simulation, TTM, deployment or T24 overall. See the [finite result](../docs/acceptance-stock-daily-display-20261021.md),
[implementation plan](../docs/stock-daily-display-plan-20261021.md)
and [independent source review](../docs/baostock-stock-daily-review-20261021.md).

### Stock daily scheduled checks (finite actual acceptance passed)

The existing Worker and finite CLI share `stock_daily_refresh.sweep`, using
`stock_daily_refresh.v1.schedule/result/receipt` in `PlatformMetadata` and the
independent physical-session advisory lease `(600519,40)`. No new table,
sequence, service or financial permission is added. Keep
`LAICAI_STOCK_DAILY_DISPLAY_ENABLED=0` unless explicitly approved on the target;
set it consistently on API and Worker. Configuration-off is not display withdrawal.

The first check is due immediately. Success schedules the strictly next
09:35 UTC/17:35 Beijing, including weekends; a non-trading-day check does not
invent a bar. Failures back off 15/30/60/120/240/360 minutes from the attempt,
capped at six failures. The normal 60-second scan is not a collection interval
or a 17:35 SLA. An unfinished attempt shows `in_progress` for 90 seconds, then
`unconfirmed` before retry, or `overdue` once due. GET never repairs state.

Pending state commits before source IO. New facts/receipts and successful state
commit atomically after fresh ownership, permission and time checks. The new
receipt's registration must not exceed completion, including A→B→A snapshot
reuse. Confirmed rollback uses a freshly sampled failure-completion clock;
unknown COMMIT or source exit is never relabeled as ordinary failed collection.
Original snapshot and receipt clocks are not replaced.

`GET /api/v1/instruments/XSHG:600519/stock-daily-refresh` rejects query parameters
and returns `Cache-Control: no-store`. After schema health, it reads one RR/READ
ONLY snapshot without autoflush, source IO, repair or queue writes. The closed
`stock-daily-refresh/v1` DTO has exactly 15 fields: `contract`, `instrument_id`,
`checked_at`, `expires_at`, `collection_enabled`, `state`, `last_attempt_at`,
`last_finished_at`, `last_success_at`, `next_attempt_at`, `consecutive_failures`,
`outcome`, `reason_code`, `snapshot_id`, `receipt_id`. TTL is at most 60 seconds
and ends sooner at a state boundary. Bad state/newest facts are rejected even
with collection off; later failed/pending checks may retain an earlier success.

Same-page status stays separate from quote/receipt dates; failed or expired
status does not erase valid quotes, while explicit403 display withdrawal removes
the daily display. A fresh owned database separately passed normal Worker first
collection, a distinct not-due restart, actual API and four real browser projects;
see the [finite acceptance](../docs/acceptance-stock-daily-refresh-20261021.md).
This does not prove continuous Worker, natural next-due or multi-day operation.
Earlier finite0040 display and actual0039 artifacts retain their scope. Do not
switch daily0033 for this test.
See the [implementation/acceptance plan](../docs/stock-daily-refresh-plan-20261021.md).

## Stock profile display

Migration `0033_stock_profiles` normally follows 0032, registers exact
`XSHG:600519` as an unverified stock and adds immutable `stock_profile_snapshots`
and `stock_profile_receipts`. Stock display has its own contract, catalog entry,
read-only GET and same-page UI. Company identity, rounded reported shares,
quote/PE/PB, explicit 2026 Q2 financials and the first page of source-reported
distribution records retain their own dates, units and source receipts. Implementation
and payment status are unverified. Exact market
cap, personal after-tax cash and complete TTM yield remain unknown.

`GET /api/v1/instruments/XSHG:600519/stock-profile` accepts no query parameters.
After current-schema preflight it uses one RR/READ ONLY snapshot, with no source
IO or task writes. Unknown identities return 404, malformed queries 422, profile
withdrawal 403 and invalid storage 503; bad newest data never falls back to older
good data. Unchanged facts keep their original snapshot and receipt time while a
later collection has its own immutable receipt. Publication changes only the
profile display capability, not verification, ETF history, research or simulation.
ETF-style stock overview/bars/observations remain unavailable; the independent
stock-daily display described above does not publish into that research chain. ETF profile,
profile-refresh and distributions reject stock identities.

The only current wire envelope is `stock-profile-read/v3`. Its
`stock-profile-projection/v2` profile declares `source_contract=stock-profile/v3`;
all seven evidence parsers are `600519-display-profile/v3`.
Every projected record requires `status=reported`, `implementation_status=unverified`
and `payment_status=unverified`. Publication accepts only source v3 and preserves
same-date records. Historical v1/v2 validators retain original ID validation only;
there is no legacy public read or relabeling. A valid v2-only history returns the
current not-collected state. Once v3 exists, an old or unknown physical tail rejects.
The instrument lock allocates the next global ordinal across source generations.

The existing profit row supplies required `eps_ttm`/`eps_ttm_unit=yuan_per_share`
and `roe_average`/`roe_average_unit=ratio` fields;
average ROE is multiplied by 100 only for percentage display, not annualized or
weighted. All four keys are mandatory. Signed/zero values remain exact decimal
strings, a present report may be `not_reported`, and no report requires `no_rows`.
The card remains explicit 2026 Q2 and never recomputes PE. Original values and units
are available in the same-page disclosure; copied models are revalidated before
admission or hashing.

Refresh uses `stock_profile_refresh.v3.schedule/.result/.receipt`, while the
`stock-profile-refresh/v2` GET names `source_contract=stock-profile/v3`. Preserve the
old v1 keys. A previous unknown, or a v2 predecessor missing its old terminal keys,
blocks a new sweep; a namespace change does not resolve uncertainty. Source access
still uses the same physical lease, seven requests, 50/55-second deadline, 12-hour
success interval and failure backoff. No migration or extra source operation was added.
The [finite v3 acceptance](../docs/acceptance-stock-financial-metrics-20261025.md)
separates the synthetic TEST predecessor, new real CLI collection and personal-runtime
switch. Natural next-due, multi-day, stock TTM and financial permissions remain separate.
Final non-integration backend validation passed 24,436 with 5 skips and 1,493 deselections;
frontend 374 related checks and the four normal-API browser projects passed separately.

The historical v2 semantics correction passed 452 offline/source, 174 final history/reader and 125 independent
source-review checks as separate, overlapping scopes; the full non-integration backend run
passed 9,359 (four later diagnostic
regressions are not included). Frontend 3,797/6 opt-in skips, actual semantics PG5,
historical PG52, one actual-DTO cross-stack check and 31 combined browser cases passed.
See [the semantics acceptance](../docs/acceptance-stock-profile-semantics-20261020.md).
At that historical semantics stage API8000 reloaded normally (actual PID24964,
launcher33728), but reloading the daily Worker was policy-blocked:42224/40576
retained earlier loaded code. One v2 source attempt returned `SOURCE_UNAVAILABLE`
without a batch; its cause remains unknown. That failed receipt stays failed.
The later current0040 owned TEST result below does not reload, upgrade or
relabel this daily0033 database or its processes.

### Current v3 collection and bounded transport

The parent shares one55-second deadline: the existing50-second collection/work
budget plus at most5 seconds for confirmed exit. Launch, IPC reads and final
admission count against it; no unbounded wait or Popen-context exit is used.
Unknown termination retains the exact error/owned handle and quarantines further
collections in that parent. The child uses a50-second absolute watchdog through
SDK framing, parsing and stdout flush. Failed socket closure exits while holding
the shared lock; the OS reclaims both. Bootstrap pins this checkout and installed
packages without executing `.pth`. Closed stage/kind diagnostics never expose
source messages, URLs, bodies or credentials.

`STOCK_PROFILE_CLEANUP_UNCONFIRMED` leaves the committed attempt pending, never
ordinary failed. CLI/probe return only a static `unconfirmed` result and exit3;
secondary IPC or SQL-lease cleanup errors cannot replace the original unknown.
After confirmed publication rollback, failure completion samples a fresh clock;
clock regression preserves uncertainty. Profile receipts contain source
`received_at`, not a separately invented daily-style `recorded_at`.

The historical fresh 0040 run used normal `python -m laicai.worker --once --research-only`
twice with only profile/daily collection enabled. It saved a newly collected v2
batch and independent daily receipt, then kept both receipts and schedules through
the distinct not-due restart. Actual API reads and1440/1024/390/305 browser projects
used those saved facts;305 is an engineering companion, not a real320 device.
This proves controlled collection and immutable-batch validation, not independent
replay of the seven raw responses. PE/PB, financial period, daily prices and source
times remain independent; reported distributions do not prove implementation,
payment, complete TTM or research/simulation permission.

`LAICAI_STOCK_PROFILES_ENABLED=0` is the default. Setting it to 1 permits the
single Worker's independent `stock_profiles` scan and explicit finite command
below, after separately confirming an approved current 0045 target, not the
unchanged daily 0033 database. Both use the same
lease and persisted due schedule; `--once` is not a force option and can return
`busy` or `not_due` without source IO. Use matching API/Worker flags; API
configuration-off is not display-capability withdrawal. This grants no HTTP
collection or schema upgrade. Never use the retained, unchanged 0032 DB:

```powershell
$env:LAICAI_STOCK_PROFILES_ENABLED = "1"
uv run --project backend python -m laicai.market.stock_profile_collection --once
```

`GET /api/v1/instruments/XSHG:600519/stock-profile-refresh` is a pure-read,
query-free 15-key `stock-profile-refresh/v1` telemetry DTO. Seven controlled
states distinguish configuration-off, no record, in-progress, unconfirmed,
scheduled, retry-wait and overdue. Snapshot/receipt IDs and last-success time
are jointly present or absent. Success waits 12 hours; unsuccessful attempts
back off 15–360 minutes, with a capped counter displayed as `6+`. Original fact
receipt time, later immutable source receipt and check completion stay separate.
Read validation binds the existing, validated receipt to its exact snapshot.
For a successful `published`/`unchanged` record, the batch and all seven source
receipt times must fall within `[last_attempt_at, last_success_at]`; a valid hash
or an old receipt alone cannot prove current success. Failed/pending attempts
may retain their earlier successful reference. `published` can reuse snapshot A
after A→B→A, so it does not necessarily mean a new snapshot was created.
The stock-refresh feature itself added no migration. The application head is now
0040, including the independent query and stock-daily modules; daily runtime remains 0033. See the
[stock check contract](../docs/stock-profile-refresh.md).

The current 14-component/v4 Worker inserts real-scope `stock_profiles` after
`fund_profiles`, then independently gated `stock_daily`; producer, status reader,
incident references and frontend all require that complete set and explicit
`stock_daily_enabled`. Old 13/v3 or 12/v2 metadata is not a fallback. A returned scan
may mean not-due, busy or failed collection, never successful source collection
by itself. The daily runtime uses 0033/13-v3; the old 0032 processes are
stopped and their database remains unchanged.

The earlier automatic-check engineering stage passed 8,607 backend non-integration tests (1,303 deselected),
35 owned-PG checks and 3,657 frontend tests (3 opt-in skips). The final PG artifact
is `artifacts/stock-profile-refresh-pg-final-20261020.xml`, including 16 old-receipt
success-window rejection cases. Final cross-stack, browser, fingerprint and
cleanup evidence is scoped in the
[check acceptance](../docs/acceptance-stock-profile-refresh-20261020.md).
The owned 8040 UI was viewed at three widths with same-page details and 13 scans.
Exactly one real check returned `SOURCE_REJECTED`: Beijing time 16:56:50 attempt,
16:57:08 finish and 17:11:50 next attempt. The earlier
`login/client_transport_rejected` probe and TCP reachability do not diagnose a
remote outage. The real `2026-10-20T07:04:22.734433Z` batch remains unchanged,
not a new success.
Subsequent current-runtime cutover and a fresh complete normal-Worker batch
were verified on the new 0033 database; see the startup record above. Final
regressions passed 8,624 backend and 3,675 frontend cases plus 25 navigation
browser checks. Natural due checks, restart-plan preservation and multi-day
recovery remain unverified on that new database.

The earlier display-only acceptance passed 13 new-owned-database storage tests, 4 actual
route/PostgreSQL tests, 8,262 backend non-integration tests and 3,550 frontend
tests; 3 existing frontend opt-in tests were explicitly skipped. The independent UI
used the captured real batch received at `2026-10-20T07:04:22.734433Z`, preserving
its dates; a later source read returned `STOCK_PROFILE_SOURCE_UNAVAILABLE`, not a
fresh success.
Neither capture-based UI nor finite tests prove continuous stock collection or a
stock route on the then-running 0032 API. See the
[display acceptance](../docs/acceptance-stock-profile-display-20261020.md) and
[implementation sequence](../docs/stock-profile-implementation.md).

Actual 1440/1024/390px browser views and expanded financial/source sections were
checked without horizontal overflow. An extra 320px probe found a known 15px
overflow and is not counted as passing. The owned 8040 acceptance API and its
marked temporary database were cleaned up after an unchanged full fingerprint;
the original 8000/5173 processes were not restarted during that earlier stage.

The subsequent [narrow-layout acceptance](../docs/acceptance-narrow-layout-20261020.md)
fixes that 320px boundary and expanded catalog/account layouts. Its real Windows
checks and 15 offline layout + 25 navigation cases are separate from the earlier
source/display acceptance; no database, Worker or data permission was changed.

The opt-in storage and HTTP suites use both `LAICAI_STOCK_PROFILE_ACCEPTANCE=1`
and `LAICAI_E2E_DATABASE_ISOLATED=1`, plus private
`LAICAI_STOCK_PROFILE_TEST_ADMIN_URL`: role `laicai`, loopback port15432, logical
placeholder `laicai_test_stock_profile_admin`, without URL options. The helper
opens only postgres and its new random ownership-checked test database, normally
migrates it and cleans up that exact target. The placeholder is never opened;
retained/daily databases and live providers are not test targets.
`LAICAI_STOCK_PROFILE_DTO_CAPTURE=1` records actual public TestClient responses in
JUnit. The frontend cross-stack uses `stock-profile-http-pg-20261020.xml`; failed
or skipped suites are not acceptance. No listening API or Worker is started.

### Separate source-only probe

An explicit finite public read uses no database and never publishes a snapshot:

```powershell
uv run --project backend python -m laicai.market.stock_profile_probe --once
```

It accepts no identity, date or URL arguments. A credential-free direct base
interpreter loads only this environment's pinned site-packages with `-I -S`,
avoiding the extra Windows venv launcher. It has a 50-second internal budget and
55-second parent deadline; SDK access shares the
existing cross-process source lock. Fixed SSE requests reject redirects and
responses over 256 KiB; private temporary IPC rejects output over 64 KiB before
loading the payload. The source child never reads DB configuration. A closed
receipt reports `published=false`, not a data capability or source approval.

Source-only opt-in verification is separate from PostgreSQL integration tests:

```powershell
$env:LAICAI_STOCK_PROFILE_SOURCE_ACCEPTANCE = "1"
uv run --project backend pytest backend/tests/test_stock_profile_source_live.py
```

The opt-in performs real anonymous source reads, not fixtures. Do not run it
repeatedly or concurrently to chase transient results. See the
[source review](../docs/stock-profile-source-review-20261020.md) and
[finite acceptance](../docs/acceptance-stock-profile-source-20261020.md).

## Independent stock distribution query source module

`sse-stock-distribution-query/v1` is separate from the existing seven-source
stock profile. It reads both complete pagination rounds for the fixed
`XSHG:600519` public SSE query, then the parent independently parses every
original response. It does not write a database, enqueue work, expose an API or
change the current page. No SDK, credentials, proxy environment or third-party
packages enter its standard-library-only direct child.

```powershell
.\backend\.venv\Scripts\python.exe -m laicai.market.stock_distribution_query_probe --help
.\backend\.venv\Scripts\python.exe -m laicai.market.stock_distribution_query_probe --once
```

The explicit `--once` makes real anonymous public HTTP reads, not fixture reads.
The query has a 40-second child budget and 45-second parent deadline, at most
eight pages per round, 64 KiB per response and 512 KiB across both rounds.
Missing pages, changed full rows, unexpected metadata or exhausted budgets reject
the whole batch. No third round or transient-error retry is attempted.
Termination confirmation is finite and reserved within the parent budget. Exit
code 3 with `cleanup_unconfirmed` explicitly means child exit was not confirmed;
the receipt may include its local PID. Recheck ownership and creation time before
any manual process action; never treat a PID alone as authority to stop it.

Stable enumeration is only `listing_complete_for_query`, not an atomic server
snapshot, complete economic history or implementation/payment proof. `NUM` is
query position, not an event ID; same-date records remain distinct. Gross cash
is CNY per share, not per ten shares. TTM cash/yield and economic coverage remain
unknown. The reviewed parameters select main-board A shares, not implemented
events. See the [query contract and next modules](../docs/stock-distribution-query.md)
and the [source semantic addendum](../docs/stock-profile-source-review-20261020.md#同日晚间补充分页与状态语义).

Offline tests are in `test_stock_distribution_query*.py`. The separate source
test requires `LAICAI_STOCK_DISTRIBUTION_QUERY_SOURCE_ACCEPTANCE=1`; it never
starts a Worker or opens a database. Do not repeatedly run either real-read
entry point to chase success. The storage/read code and actual history-page
preview below have separate finite acceptance; automatic refresh is not granted
by this probe or that preview.
The [finite acceptance](../docs/acceptance-stock-distribution-query-20261020.md)
records that separate real read and the old `implemented` overstatement found
at that stage. The later [semantics correction](../docs/acceptance-stock-profile-semantics-20261020.md)
fixed the reads, writer code and UI of that stage without changing original facts;
daily Worker loading and real v2 collection were still unverified at that point.
The current v3 path and later personal-runtime result are documented above.

## Saved independent query history: storage and read API

`0034_stock_distribution_queries` normally follows 0033 and only adds
`stock_distribution_query_snapshots` and `stock_distribution_query_receipts`:
55 public tables at revision0034 (current0040 has62), with four new UPDATE/DELETE/TRUNCATE
immutability triggers. Nonempty history blocks downgrade. It does not rewrite
the catalog, financial manifests, profile's seven sources or 13/v3 scan contract.

Publication locks the exact instrument, reuses semantic snapshot A after A→B→A,
and appends a separate receipt for a later collection. Exact retries preserve
original source and database registration times. New receipts use actual UTC
after locking and the unchanged admission window; historical reads validate the
original registration, not pretend that old evidence was collected again.

Only an explicitly configured, approved current target may run the finite writer:

```powershell
$env:LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED = "1"
uv run --project backend python -m laicai.market.stock_distribution_query_collection --once
```

The default-off gate is independent of Settings and Worker scans. This is not a
new scheduler, HTTP refresh or permission to upgrade daily/retained data. It
does not hold a DB transaction while the bounded source child runs.

`GET /api/v1/instruments/XSHG:600519/stock-distributions?limit=5` reads saved data
in one RR/READ ONLY transaction without flush, source IO or queued work. Follow
`next_cursor` with the same limit: it binds instrument, query scope, snapshot,
receipt and offset; the checksum is not an authorization signature. Complete
bounded payloads are checked before slicing. Bad latest data fails closed; an
anchored old page never silently follows a new receipt. Same-date rows and all
raw row fields remain distinct, with reported/unverified status and no TTM claim.

Finite verification passed 8 storage PG tests, 4 HTTP PG tests (the final four
read tests were rerun, not four additional cases), 78 ordinary targeted tests
and one explicit Node cross-stack check, 79 in total. The latter requires
`LAICAI_STOCK_DISTRIBUTION_QUERY_CROSSSTACK=1` and a separately captured public-DTO
artifact; a clean default checkout skips it rather than reading ignored files.
Its explicit one-test result is not a default-test pass. Final backend non-integration: 9600 passed/1326
deselected; default frontend: 3857 passed/7 skips; explicit cross-stack: 1 passed separately. Independent offline browser tests12
and combined browser tests43 passed. Four responsive client widths were
1425/1009/375/305px, with eight screenshots inspected; 305px is an engineering
condition, not a real 320px classic-scrollbar claim. These overlapping scopes
are not additive; deselected and skipped tests do not count as passes.

One new actual source-to-page run used normal `collect_and_publish`, not the CLI
argument layer: two rounds, two pages each, nine records, committed in fresh
0034 owned DB `laicai_test_process_2b3c89de015e40a39952a084383ecbfb` (OID 762086).
The actual in-app browser continued five rows to nine and expanded original
fields and both proof rounds; profile data stayed honestly uncollected and no
quote/TTM was fabricated. The browser DB fingerprint stayed unchanged. API1716
exited, port8042 stopped listening, and both owned DB name and OID were independently
confirmed absent. The receipt is `accepted_and_owned_resources_cleaned`; see
[actual desktop](../docs/assets/stock-distribution-query-live-20261020.png),
[proof](../docs/assets/stock-distribution-query-live-proof-20261020.png) and
[finite history-module acceptance](../docs/acceptance-stock-distribution-history-20261020.md).
This does not prove the CLI parameter entry end to end, automatic refresh,
implementation/payment, economic coverage or TTM. The temporary preview is gone;
that historical daily0033 database was not upgraded, reloaded or switched. Independent
query success did not replace the then-unverified seven-source v2 collection or
Worker loading; later current-version results remain separate.

## Strategy workspace

The strategy workspace now persists drafts, validations, immutable releases and
separate scheduling/visibility metadata. Registered dual-MA and price-momentum
observations share the worker and sealed market inputs; their immutable facts and
same-page read APIs are separate from the fixed market MA history. Historical backtests use the shared
execution kernel, with sealed datasets and versioned reports. One explicit reviewed
profile now permits personal local, limited historical research for `XSHG:510300`,
2026-02-02 through 2026-06-30; it does not approve real exports, predictions or
forward account execution. See [the real backtest acceptance](../docs/acceptance-real-backtest-20261011.md).

## Reported fund profile

Migration `0032_fund_profiles` adds an independent immutable display snapshot.
The existing `/api/v1/instruments/XSHG:510300/profile` GET now reads the exact
reported profile, or returns an honest unavailable section. It accepts no query
parameters; profile withdrawal is 403, unknown identity 404, malformed queries
422 and storage errors 503. After schema preflight all data reads share one
RR/READ ONLY transaction, without external IO or financial reads.

The first reviewed source is the 2026H1 official interim report. Net assets,
units, NAV and annual fee rates are reported values, not live prices, current
rates, full holding costs or permissions. A disabled research capability does
not block independent display; publication never reopens a disabled profile.
See [contract and finite command](../docs/fund-profiles.md),
[source review](../docs/sse-fund-profile-source-review-20261019.md) and
[acceptance](../docs/acceptance-fund-profiles-20261019.md).

`LAICAI_FUND_PROFILES_ENABLED=1` permits the explicit finite
`python -m laicai.market.profile_collection --once` command and the single
Worker's independent `fund_profiles` scanner. Set it consistently on API/Worker.
Successful automatic checks wait 12 hours; unsuccessful attempts back off from
15 minutes to 6 hours. Unchanged reports preserve their original snapshot and
receipt time; check completion is recorded independently. This grants no HTTP
collection, provider permission or schema upgrade. Confirm the approved
current-schema target first; never point
it at an unapproved retained/daily database. No new dependency or financial
environment relabeling is needed.

`GET /api/v1/instruments/XSHG:510300/profile-refresh` projects closed refresh
telemetry in a single RR/READ ONLY transaction, without query parameters or IO.
The current Worker/scan/incident/frontend contract requires all 14 components,
including independently gated fund profiles, stock profiles and stock daily,
using only `worker_scan.v4.*` metadata without 13/v3 or 12/v2 fallback. A returned
scan does not prove collection succeeded; see the separate attempt/last-success
state. Publication and completion commit together; uncertain commits are not
overwritten as failures. See [refresh contract](../docs/fund-profile-refresh.md).

`tests/test_sse_profiles.py`, `test_profile_storage.py`, `test_profile_routes.py`,
`test_profile_migration.py` and `test_profile_collection.py` are pure/ASGI tests.
`LAICAI_FUND_PROFILE_SOURCE_ACCEPTANCE=1` opts into one bounded public network
test in `test_fund_profile_source_live.py`, with no database. The separate
`test_fund_profiles_pg.py` uses the reviewed new-owned-database capture flags
below; optional `LAICAI_FUND_PROFILE_SOURCE_JUNIT` supplies the actual source
batch and `LAICAI_FUND_PROFILE_DTO_CAPTURE=1` captures public DTOs in JUnit.
The frontend cross-stack test requires `LAICAI_FUND_PROFILE_CROSSSTACK=1` and
the exact source/PG artifacts named by that test. Tests are not daily service
or continuous update evidence.

`test_profile_refresh_contract.py` and `test_profile_refresh_lease.py` cover pure
state/ownership boundaries. `test_profile_refresh_pg.py` uses the same reviewed
new-owned-database flags as profile storage, with injected bounded collectors;
it starts no Worker/API process. Its JUnit public DTO capture is consumed under
`LAICAI_FUND_PROFILE_REFRESH_CROSSSTACK=1`. The optional
`LAICAI_FUND_PROFILE_REFRESH_JUNIT` is an artifact basename, not a service or
database address. Browser acceptance is offline using built assets:
`npx playwright test --config=playwright.fund-profile-refresh-offline.config.ts`.

## Task source journal and delivery

Migration `0030_task_source_events` adds an immutable installation marker and SQL
row-edge journal for research/registered-observation and backtest Runs/Attempts.
It captures selected normalized INSERT/UPDATE fields in the business transaction,
not complete aggregates, Python assignments or commit timestamps. Invalid
identity text is rejected before journal insertion; arbitrary requests, tokens,
queue arguments and provider errors are not copied. There is no historical
backfill. Source event ID allocation order is not a committed delivery prefix.

Migration `0031_task_source_deliveries` adds atomic immutable receipts. The
opt-in API monitor first drains at most 100 committed, unreceipted edges in a
READ COMMITTED transaction, then samples the remaining source kinds separately.
It never uses MAX source ID or mutable task rows to reconstruct prior state.
The three journal-owned kinds stop both sampling and absence writes. Their
versioned snapshots continue existing incident/timeline APIs and preserve legacy
bytes and ACKs. Only exact immutable outputs plus delivered Run/Attempt success
can prove recovery; insufficient/incomplete or reused results remain unverified.
Delivery backlog and other-source sampling have separate scoped outcomes; a
successful read with pending delivery is not a read failure. No new HTTP route, listening
service or Worker is required, and monitoring remains disabled by default.
Do not claim continuous operation or a five-minute delivery target from finite tests.
See [contract](../docs/task-source-journal.md) and
[finite acceptance](../docs/acceptance-task-source-capture-20261019.md).
Delivery, finite production-monitor orchestration and offline same-page evidence
are recorded in [the delivery acceptance](../docs/acceptance-task-source-delivery-20261019.md).

The delivery PG suite is `tests/test_task_source_delivery_pg.py`; it uses the
same explicit flags, private logical admin target and new-owned-database helper
described below. Existing retained/daily databases are not test targets.

The opt-in `tests/test_task_source_capture_pg.py` requires both
`LAICAI_TASK_SOURCE_CAPTURE_ACCEPTANCE=1` and `LAICAI_E2E_DATABASE_ISOLATED=1`, plus
private `LAICAI_TASK_SOURCE_TEST_ADMIN_URL` using role `laicai`, loopback port15432
and the logical placeholder `laicai_test_task_capture_admin`, with no URL options.
The reviewed helper connects only to postgres and normally migrates new random,
ownership-checked TEST databases; the placeholder is never opened. Each is
normally dropped after its finite test. Never use a retained/daily database or
print the private URL. No Worker, listening API or provider process is started.

## Market selected registered strategy

Three uncached GETs under `/api/v1/market-strategies` provide the instrument's
complete paginated release directory, exact `/{release_id}` summary and
`/{release_id}/observations` history. All require `instrument_id` and
`scope=real|fixture`; archives require explicit `include_archived=true`.
Directory/history `limit` is 1–20; `context` and `cursor` freeze a specific cohort.
Unknown/duplicate queries, cross-scope identities and mismatched contexts fail
closed. The only contract is `market-strategies/v1`.

After schema health preflight, each projection uses one RR/READ ONLY snapshot
and plain SELECTs, not the locking strategy history endpoint. Latest raw facts
are validated before use, never prefiltered to borrow an older valid result.
Initialization, insufficient samples, expiry, old revisions and quote-only
history do not become current signals. Strategy selection is independent of
the selected account/report and does not write financial facts, start a Worker
or introduce another migration. The current application head is 0040; see [contract](../docs/market-strategy-selection.md)
and [finite acceptance](../docs/acceptance-market-strategy-selection-20261019.md).

Pure tests: `pytest tests/test_market_strategies.py tests/test_market_strategy_routes.py`.
The finite `tests/test_market_strategy_selection_pg.py` uses the two capture
flags and private logical admin target documented above, creates only new
ownership-checked TEST databases, and cleans them up normally. Optional
`LAICAI_MARKET_STRATEGY_DTO_CAPTURE=1` records public successful DTOs in the
chosen JUnit artifact, not database credentials or private task tokens.
`LAICAI_MARKET_STRATEGY_CROSSSTACK=1` enables the frontend cross-stack test;
its source names the exact captured final artifact. No retained/daily database,
listening service, main lifespan or Worker participates in this acceptance.

## Market selected-experiment summary

Three uncached GET endpoints under `/api/v1/market-experiments` expose only an
explicitly selected instrument/release/strategy-account. The directory path has
no trailing slash. Required `instrument_id` and `scope=real|fixture` are closed,
unique query parameters; archived accounts/releases need `include_archived=true`.
Directory and `/{account_id}/reports` pages use `limit` (1–20), fixed `context`
and `cursor`. Summary `/{account_id}` also requires `release_id`.

The default summary selects the verified **current** report, never latest
history or a last-good fallback. An explicit `report_id` pins a historical or
currently reused report; optional `start_at`/`end_at` must both be exact saved
endpoints of that explicit report. Pending/blocked current status remains
independent of a deliberately selected fixed report. All metrics and points use
one report. Decimal maximum drawdown covers only its complete saved daily points.

After a separate schema-only health preflight, projection reads share one
repeatable-read/read-only transaction, verify actual database identity and use
plain SELECT reconstruction, not the locking account/detail APIs. Empty fixture
directories still require an actual TEST database and TEST identity. Real
simulation stays disabled; no endpoint creates accounts/reports or loads a
financial provider. There is no new schema migration or frozen financial edit.

Pure/API tests: `pytest tests/test_market_experiments.py tests/test_market_experiment_routes.py`.
The finite `test_market_experiments_pg.py` additionally requires
`LAICAI_MARKET_EXPERIMENT_ACCEPTANCE=1`, `LAICAI_E2E_DATABASE_ISOLATED=1`, and a
private `LAICAI_TEST_DATABASE_URL` for the exact retained source documented in
the current-chain section. It fingerprints that source only, normally prepares
one newly owned random TEST database and drops only that verified owned database;
it never upgrades the source, starts a listening API or starts a Worker.
See [contract](../docs/market-experiment-contract.md) and
[acceptance scope](../docs/acceptance-market-experiments-20261019.md).

## Exact strategy detail navigation

Account/version links select an exact release, instrument and explicit real/TEST
scope in the existing strategy entry. The read-only page never selects the latest
draft or offers save/publish/start actions. Archived releases remain readable.
Fixed market MA is a different contract, not a registered release UUID.

The fixed rule endpoint below now returns static rules without a context, not a
latest observation. With an explicit context it uses RR/read-only access to the
original view and input references; fixture observations require a TEST identity
and actual isolated database. Empty observation remains null. This does not
replay input mathematics, assert freshness or approve account execution.

`test_exact_strategy_focus_pg.py` requires `LAICAI_STRATEGY_FOCUS_ACCEPTANCE=1`,
`LAICAI_E2E_DATABASE_ISOLATED=1` and a privately supplied `LAICAI_TEST_DATABASE_URL`
selecting an isolated source. It normally migrates only an owned random database,
publishes two synthetic observations and an archived release, then verifies old
context/exact-release GETs and full unchanged fingerprints. No listener, Worker,
provider or retained-source upgrade is started. See [acceptance](../docs/acceptance-exact-strategy-focus-20261016.md).

## Site-wide task alerts

`GET /api/v1/system/alerts` reads existing market research, registered observation,
backtest and order-confirmation task/attempt facts, plus current corporate-action,
valuation and paired-comparison diagnostics, prediction maturity/revisions, and
registered decision-window diagnostics.
Parameters: `scope=real|fixture` (default real),
`status=active|all` (default active), `limit=1..20` and an optional opaque `cursor`.
The response includes a check time, exact nine-kind coverage, original counts for
`active/recovered/closed/waiting`, mandatory `attention` and at most 20 items.
The active filter and top badge use attention active + waiting, not the raw
four-state counts. Historical missed counts are separate and can overlap a
current continuation gap; do not add these dimensions. Ordinary evidence waiting
is information, not an execution failure. Repeatable-read/read-only transactions never enqueue, retry or repair
tasks. Task recovery requires an explicit later success of the same task; research cancellation
closes an alert without claiming recovery. Confirmation has no cancelled run
state and never infers closure from an order. The 15-minute cursor fixes the initial
check time, actual database identity, all candidates and verified attention context;
control/head/normal-window changes also return 409 even if raw alerts do not change.
Only current integer v2 cursors are accepted; v1 is not a compatibility fallback.
No raw requests, tokens, exceptions or connection information are returned.

This current-task projection is not a full alert ledger: discarded historical
failures cannot be restored. Independent platform observations and exact-version
acknowledgement are described below; complete source-transition history,
security and all-worker coverage remain incomplete. Independent
scanner freshness is described below; it is not a task-success or health verdict.
No alerts is not an all-system health verdict. See [acceptance](../docs/acceptance-system-alerts-20261012.md).

Pure/API tests: `pytest tests/test_alerts.py tests/test_alert_pagination.py tests/test_alert_routes.py`.
The separate `tests/test_alerts_readonly_pg.py` requires both
`LAICAI_ALERTS_READONLY_ACCEPTANCE=1` and `LAICAI_E2E_DATABASE_ISOLATED=1`, plus a
privately supplied `LAICAI_DATABASE_URL` selecting exactly role `laicai`, host
`127.0.0.1`, port `15432`, database `laicai_test_current_chain_accepted20261011`,
with no URL options. It checks the existing retained manifest, read-only queries,
four original financial exports and unchanged full database fingerprints. It
never seeds, migrates or launches an API/Worker. Do not point it at personal data
or reseed the retained database. Run with `--tb=short` to keep diagnostics bounded.

Confirmation uses a separate two-SELECT projection in the same read snapshot,
without frozen account replay or financial-source changes. Its subject contains
the visible strategy account, actual strategy/benchmark role, order, original
due time and next planned check. Hidden benchmarks require an immutable valid
pair; missing pair/owner/submit fact fails closed. No token, lease, raw evidence,
financial payload or amount projection is read. A complete ordered attempt chain
may prove task recovery, never a fill or released money; success followed by a
higher attempt is contradictory and rejected.

Fixture financial reads first require the existing actual-database isolation
gate; violations return static `ALERTS_FIXTURE_ISOLATION_REQUIRED` 403, not partial
research results. `tests/test_confirmation_alerts_readonly_pg.py` additionally
requires `LAICAI_CONFIRMATION_ALERTS_READONLY_ACCEPTANCE=1` and both flags above.
It preserves the original 45-table fingerprint and four exports; it does not
manufacture nonempty incidents in retained history. Pure/HTTP and strict GET
browser fixtures cover nonempty states separately. See
[confirmation acceptance and current runtime limits](../docs/acceptance-confirmation-alerts-20261016.md).
The old daily API has not loaded this new contract; a ready database alone does
not prove the module or a continuous Worker is running.

Current corporate-action/valuation diagnostics use a separate two-SELECT loader.
Their `account_job` subject identifies the visible strategy owner, actual role,
currency, current/last-seen revisions and next planned check; other kinds
have a null subject. Source blocked/incomplete with reviewed missing evidence is
information-level waiting; integrity/transport/storage/unknown causes are active
blocking diagnostics. Ordinary ready/waiting cursors do not create alerts.
These overwritten cursors have no attempt or recovery history. A stale revision
or overdue next plan never proves the current head was checked or the Worker is
online. Hidden benchmarks use a validated pair and never expose their account UUID.

`tests/test_account_job_alerts_readonly_pg.py` requires the third explicit flag
`LAICAI_ACCOUNT_JOB_ALERTS_READONLY_ACCEPTANCE=1` and both original flags above.
It checks exact minimal columns, actual scope parameters, RR/read-only SQL and
the original full fingerprints/exports. Nonempty diagnostics are separately
tested with explicit fakes, not inserted into retained history. HTTP 403/404 must
withdraw old subjects even when the refusal body is HTML or empty. See
[current diagnostics acceptance](../docs/acceptance-account-job-alerts-20261016.md).

Paired comparison uses one unlocked scalar SELECT, with separate current/checked
account revisions and global valuation sequence watermarks for each side. Nonzero
watermarks must resolve to that side's exact report anchor; they are not counts.
Newer valuation checks are shown without implying a refreshed comparison. The
mutable comparison job has no attempt, first-failure or recovery history; an
incomplete result is active, not automatically normal evidence waiting.

Prediction maturity uses two batched SELECTs to validate original frozen inputs
and complete immutable evaluation revisions. Due-without-evaluation is a derived
wait; missing evidence and anomalous data remain distinct. A later evaluated
version can resolve a prior issue at the same real timestamp if its ID differs
and version is higher. It is not a task attempt, forecast hit or account recovery.
Public subjects omit prices, scores, raw payloads and private revision text.
No current draft/approval retro-gates old records, and GET never evaluates them.

The reminder link opens the existing strategies page with exact
`prediction_release`, `prediction_scope=formal|backfill` and
`prediction_mode=real|fixture`. It reads the specified release only, including
archived releases; invalid/partial/duplicate targets do not fall back to the
first release. The focused view is read-only, preserves global mode, and does
not promise the individual prediction is on page one. 403/404 or invalid prediction
responses withdraw old records on append as well as refresh. See
[comparison/prediction acceptance](../docs/acceptance-extended-alerts-20261016.md).

`tests/test_extended_alerts_nonempty_pg.py` additionally requires
`LAICAI_EXTENDED_ALERTS_NONEMPTY_ACCEPTANCE=1`, `LAICAI_E2E_DATABASE_ISOLATED=1`
and a private `LAICAI_TEST_DATABASE_URL`: PostgreSQL/psycopg, role `laicai`,
127.0.0.1:15432, no URL options, database with a separate `test` name segment.
It fingerprints that source but seeds only a new owned random database using
the normal migration helper. Committed TEST comparison and prediction history
is read through actual RR/read-only HTTP, then fingerprinted unchanged. Cleanup
checks the exact database/OID/owner/comment and drops only its own temporary
database. No API/Worker process is launched; the migration subprocess is finite.
Run with `--tb=short`; unapproved flags skip explicitly, setup failures fail closed.

### Decision-window diagnostics

Decision-window diagnostics use one additional unlocked scalar SELECT: original
window/account/release/resume identity and clocks, no financial payloads or
calendar content. All persisted candidate windows are retained, including missed
outcomes from old epochs or archived/paused accounts; latest-only summaries must
not hide them. Exact `(status, reason)` pairs distinguish normal prerequisites
from integrity failures. At the original exclusive end, an unchanged active
registration creates a derived overdue warning, not a written missed event.

The 12-field `decision_window` subject preserves the original opportunity,
last check and next plan, plus the separate successor-coverage marker. A no-trade
or submitted result with that marker retains its outcome; its reference check
time is not a fabricated gap-detection time, nor proof that later epochs have no
window. Historical missed results retain their original active state and remain
non-retryable; current attention is a separate projection described below.
Independent platform observation publication and acknowledgement never rewrite
these source facts. Complete financial recovery is not inferred from absence.

### Current attention and historical missed outcomes

`AlertPage.attention` uses `platform-alert-attention/v1`: full counts for current
active, current waiting and historical missed, plus one matching attention item per
returned raw item. Research/backtest terminal missed runs are historical; an old
missed attempt in a still-running/retrying run is not automatically historical.

Affected decision accounts are fully reconstructed read-only, once per account,
with all their windows, not just alerts/latest/first-page rows. Original release,
resume calendar, hashes, window identities and bounds must validate. A same-epoch
later non-superseded normal registration can resolve only the old attention gap;
unfinished current windows stay visible even with newer registrations. Paused,
stopped, archived or old-epoch notices leave current attention but remain in
all records. None of this means recovery, consumption, execution or background
availability. Supersession may legitimately precede the original window start.

Fixture scope requires the actual isolated database gate even with zero candidates.
Decision attention currently supports verified TEST strategy accounts only; a real
decision candidate fails closed rather than claiming unsupported financial coverage.
Invalid sources yield unavailable, never a healthy zero. Read cost includes complete
source validation and affected account histories; a 20-item response is not a
constant-cost query. No provider calls, business locks or financial writes occur.

Pure tests: `pytest tests/test_alert_attention.py tests/test_alert_attention_sources.py tests/test_alert_attention_pages.py tests/test_alert_attention_routes.py`.
`test_alert_attention_pg.py` additionally requires
`LAICAI_ALERT_ATTENTION_ACCEPTANCE=1`,
`LAICAI_DECISION_WINDOW_ALERTS_NONEMPTY_ACCEPTANCE=1`,
`LAICAI_E2E_DATABASE_ISOLATED=1` and the private TEST URL requirements below.
It normally seeds/migrates only an owned random database, verifies RR/read-only
actual HTTP and unchanged raw snapshots/incident watermark, then cleans only its
own database. It never upgrades the retained source or launches services. See
[acceptance](../docs/acceptance-alert-attention-20261016.md).

Run `pytest tests/test_decision_window_alerts.py tests/test_decision_window_alert_contract.py tests/test_decision_window_alert_routes.py`.
The additional `tests/test_decision_window_alerts_nonempty_pg.py` requires
`LAICAI_DECISION_WINDOW_ALERTS_NONEMPTY_ACCEPTANCE=1`,
`LAICAI_E2E_DATABASE_ISOLATED=1`, and the same private test URL requirements as
the preceding nonempty comparison/prediction test. It migrates/seeds only a new
owned temporary database, commits normal account/resume/dispatch history, then
reads through a separate RR/read-only HTTP connection. Source and temporary
fingerprints remain unchanged by GET; ownership-checked cleanup drops only its
temporary database. No API/Worker process or network provider is started. See
[decision-window acceptance](../docs/acceptance-decision-window-alerts-20261016.md).

## Append-only incident observations and acknowledgement

Migration `0029_alert_ledger` adds two platform-only tables. A binding owns an
append-only event chain; observed, not-reported and acknowledged events preserve
the original public task/scan snapshot. First detection is the platform's actual
first observation, not a reconstructed source failure time. This sampled history
is always `history_complete=false`; absent rows do not prove recovery.

`GET /api/v1/system/incidents?scope=real|fixture&status=unacknowledged|all&limit=20`
is RR/read-only. Its 15-minute cursor pins a committed event-prefix watermark;
later events and acknowledgements never alter previous pages. Shared scanners
have one stream, visible from either allowed scope. Fixture access still requires
the actual isolated database gate.

`POST /api/v1/system/incidents/{incident_id}/acknowledgements` takes
`scope`, `expected_event_id` and UUID `request_id`. It is local-only, checks peer,
Host, Origin and bounded JSON before validation, and commits before responding.
Retry an unknown outcome using the identical command and UUID; a changed head
returns 409 and requires review. Acknowledgement never repairs a task, releases
money, changes financial revisions or reduces the current-task badge.

The optional API-side `LAICAI_INCIDENT_MONITOR_ENABLED=1` observer is independent
of the Worker/browser and does not schedule business tasks. It defaults to 0;
enable only after an approved backup and normal 0029 upgrade. All platform
writers hold one transaction lock before event identity allocation through
commit, so the watermark is a committed prefix. Shutdown waits for the real
observer thread before disposing its engine. GET never starts observation.

### Serving-API monitoring status

`GET /api/v1/system/incident-monitor?scope=real|fixture` reports only the API
serving that request (`authority=serving_api`), not other instances, the Worker
or global health. It reads verified actual database identity in RR/read-only
mode and a process-lifetime immutable state snapshot; it never reads sources or
incident rows, publishes events, or changes fixed history. Fixture scope requires
the actual isolated TEST gate, including disabled/empty states.

The only current response is closed `platform-incident-monitor/v2`; v1 is not a
fallback. Each `last_commit` preserves independent `source_outcome` (sampled or
unavailable) and `delivery_outcome` (no_pending or pending), projected only for
the requested scope. `delivery_pending` means a confirmed cycle with successful
other-source reads and visible unreceipted journal edges. Actual source failure
takes the primary label when both occur, but neither axis hides the other.
The later publisher's own RR snapshot determines scoped pending edges, never
the consumer's earlier aggregate `has_more`. `no_pending` excludes uncommitted
transactions and commits outside that snapshot; it is not full history or health.

Queued, actual executor entry, return, busy, unconfirmed failure, stopping/stopped
and late remain distinct. Enqueueing is not running. A confirmed platform commit
can include failed source collection, and zero new events can still be a valid
sample. Busy does not prove another observer is online or undo an earlier
consumer transaction in the same call. Failure does not prove
rollback: the function's return may be lost after a real commit. `last_commit`
is an independently preserved confirmation, not evidence the current call worked.
Confirmation clocks are observed return times, not physical DB commit timestamps.

Each API incarnation starts without inherited samples. Current normal phases
become late at 180 seconds by either UTC or monotonic elapsed time; pending work
is not killed or relabelled as business failure. Responses expire within 60
seconds, cut earlier at the stale boundary. GET captures its state clocks under
the runtime lock, not before identity SQL; completions during that SQL do not
cause a false clock refusal. Read errors never become a healthy zero.

The page shows a compact independent hint without altering current-task counts.
Same-page details, history and ACK remain independent. Monitoring response errors
or expiry remove current positive evidence; access/capability refusal and invalid
200s withdraw only this monitor namespace. No multi-instance lease, persisted
monitor history, full source transitions or continuous-runtime proof is claimed.

Pure/API: `pytest tests/test_incident_monitor_schemas.py tests/test_incident_monitor_state.py tests/test_incident_monitor_routes.py tests/test_incident_monitor.py tests/test_incident_collection.py`.
The current `test_monitor_delivery_axes_pg.py` uses the new-owned-database task
capture flags and private admin target documented above. It verifies actual
finite publication, per-scope backlog and read-only status routes, without an
API listener or Worker. The earlier `test_incident_monitor_status_pg.py` requires
`LAICAI_MONITOR_STATUS_ACCEPTANCE=1` plus the incident isolation flags/private TEST
URL below. It normally migrates only an owned random database and runs five
finite in-process cycles with held interval gates, actual commit/lock contention,
source-failure/response-loss injection and read-only ASGI status requests. No API
listener, Worker or unbounded sampler is launched; the retained source is never
upgraded. See [bounded acceptance](../docs/acceptance-monitor-status-20261016.md).

Existing TEST valuation incidents additionally accept a separate controlled
`platform-valuation-check/v1` snapshot. Two batch SELECTs and the fixture identity
gate verify the exact ready cursor, actual account head, original complete report
hashes and fact anchor. An older report/prefix may be reused; do not select MAX
report or infer recovery from absence/time passing. Invalid candidates publish
only an opaque fingerprint and platform reference. Old snapshots/hashes remain
unchanged. This is hash/anchor verification, not numerical replay, current NAV,
cash verification or trading approval. No new migration or financial source edit.
`test_incident_valuation_pg.py` also requires `LAICAI_VALUATION_INCIDENT_ACCEPTANCE=1`
and the incident isolation flags below; it creates only its own TEST database.
See [actual scope and evidence](../docs/acceptance-valuation-incidents-20261016.md).

The same event chain accepts closed `platform-corporate-check/v1` and
`platform-comparison-check/v1` snapshots for existing TEST diagnostics. Corporate
proof is an exact original receipt's hash/metadata plus a later ready check;
receipt `recorded_at` is the source clock, not platform insertion time. Comparison
proof is explicitly `hash_and_heads`: exact referenced report hashes, both heads
and per-side global valuation MAX including incomplete reports. Neither is a
financial replay, completed settlement, all-point reference verification or
current-freshness verdict. Reused old references are valid; a later valuation
check invalidates an older comparison cursor. No providers or business writes.
The retired mutable-sampler PG suite `test_incident_financial_checks_pg.py` has
been removed, not given a permissive skip or weaker writer. Current company-action
v4 and comparison v5 source suites replace that runtime path; each needs its own
normal-writer owned-database acceptance. Historical read/hash contracts remain.
See the preserved [historical acceptance](../docs/acceptance-financial-checks-20261016.md).

Pure/ASGI verification: `pytest tests/test_incident_schemas.py tests/test_incident_store.py tests/test_incident_pages.py tests/test_incident_routes.py tests/test_incident_collection.py tests/test_incident_monitor.py`.
Actual `test_incidents_pg.py` and `test_incidents_http_pg.py` additionally require
`LAICAI_INCIDENTS_ACCEPTANCE=1`, `LAICAI_E2E_DATABASE_ISOLATED=1`, and private
`LAICAI_TEST_DATABASE_URL` selecting role `laicai`, 127.0.0.1:15432, no options,
and a separate `test` database-name segment. They fingerprint the source, create
and normally migrate only owned random TEST databases, then clean up only those
databases after identity/ownership checks. No API/Worker process or provider is
started. Controlled findings and one finite collector call are not continuous
runtime or five-minute visibility acceptance. See [scope and evidence](../docs/acceptance-incident-observations-20261016.md).

`test_incident_upgrade_restore_pg.py` is a separate actual backup/restore upgrade
acceptance, requiring `LAICAI_INCIDENT_UPGRADE_ACCEPTANCE=1` plus isolation and
the exact retained-source private test URL. It dumps 0028 read-only, restores to
a new empty owned random database, proves the exact copy, then normally upgrades
only the clone to0029. Old business/queue rows, catalog, sequences, protections
and four frozen financial exports remain identical; only the migration receipt
and two new platform tables differ. Source/daily databases are not upgraded.
Exports use their original SELECT FOR UPDATE semantics only on the clone, not
the retained source. The 53 offline lifecycle guards and one actual PG case
passed; see [upgrade evidence and temporary-backup limits](../docs/acceptance-incident-upgrade-20261016.md).

### Same-page event timeline

`GET /api/v1/system/incidents/{incident_id}/events` requires `head_event_id` and
`watermark` from the selected parent record, plus `scope=real|fixture`,
`limit=1..20` and optional `cursor`. The server verifies the complete selected
stream prefix once, then returns newest ordinal first. Each entry includes its
global sequence, event type, previous ID and then-current controlled record;
historical acknowledgements never apply to a newer event. A changed parent head
is 409, an invisible/not-yet-created object is 404; no fallback to the latest head.
The first timeline read captures a new check time, while continuation pages pin
that time, database, scope, head, watermark and total. All GETs remain RR/read-only.
Stored snapshots, hashes, schema and financial manifests are unchanged.

Run `pytest tests/test_incident_timeline_pages.py tests/test_incident_timeline_routes.py tests/test_incident_timeline_store.py` for pure/ASGI boundaries.
The additional `test_incident_timeline_http_pg.py` requires
`LAICAI_INCIDENT_TIMELINE_ACCEPTANCE=1` and both incident/isolation flags above.
It uses only a new owned database, controlled platform findings, actual read-only
HTTP and Shanghai session time-zone presentation; source0028 remains untouched.
This is not continuous business processing or a load/performance acceptance.
Final related backend/API/restoration guards passed 2,396 tests; current-code
actual platform PG/HTTP passed four cases, and the separate nonempty clone
upgrade passed one. Frontend passed 2,184 unit tests and the combined strict
browser fixtures passed 69. Scope, cache-withdrawal red/green evidence, screenshots
and runtime limits are in [timeline acceptance](../docs/acceptance-incident-timeline-20261016.md).

### Current normal API pagination acceptance

The separate [0040 finite acceptance](../docs/acceptance-incident-pagination-service-20261022.md)
used a new owned TEST database, normal research writers and per-source delivery:
the normal8046 API and existing dist passed list20+2 and timeline20+13 at four
widths. Old prefixes, exact ACK/idempotency/conflicts, full read fingerprints and
independent process/database cleanup passed. No Worker, external provider I/O
or monitor ran; the closed TEST failure provider was exercised normally.

From `backend`, `pytest tests/test_current_incident_pagination_service.py` runs
61 pure checks and skips one resource case by default. Actual backend execution
requires `LAICAI_INCIDENT_PAGINATION_SERVICE_LIVE=1`,
`LAICAI_E2E_DATABASE_ISOLATED=1` and the dedicated
`LAICAI_INCIDENT_PAGINATION_TEST_ADMIN_URL`. Its database-name placeholder is
`laicai_test_incident_pagination_admin`; the existing lease connects to maintenance
`postgres` and creates only its own random database. Never point this at daily
or retained business targets. Without a browser callback the helper reports only
`backend_verified`, not full acceptance. The four actual browser projects require
their own sealed manifest and `LAICAI_INCIDENT_PAGINATION_LIVE_E2E=1`; a default
skip or test listing is not a live pass. Unknown cleanup retains the owned target.
This does not establish natural retries, automatic delivery or multi-day operation.

## Independent scanner freshness

`GET /api/v1/system/scans?scope=real|fixture` is separate from task-alert counts,
sorting and fixed pagination. Its exact 14 components cover collection, registered
observation, market research, distributions, fund profiles, stock profiles,
stock daily, backtests, predictions and five financial scanners. A profile plus
scope/shared fixed `worker_scan.v4.*` keys are read in a
repeatable-read/read-only snapshot. Fixture reads require an actual isolated
test database, never read real component records, and do not turn shared scans
into private TEST job success. Old two-key timestamps are not fallback evidence.

Current Worker-only isolated tools explicitly close six runtime gates:
`LAICAI_MARKET_COLLECTION_ENABLED`, `LAICAI_FUND_DISTRIBUTIONS_ENABLED`,
`LAICAI_FUND_PROFILES_ENABLED`, `LAICAI_STOCK_PROFILES_ENABLED`,
`LAICAI_STOCK_DAILY_DISPLAY_ENABLED` and `LAICAI_INCIDENT_MONITOR_ENABLED`.
Monitor-specific API acceptance explicitly enables its own monitor gate while
keeping all five source gates off.
The independent `LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED` CLI gate remains
separate. API/Worker scan calls must supply `stock_daily_enabled` explicitly;
missing arguments are not inferred as false. Current-tool offline14/v4 results
do not relabel earlier actual13/v3 evidence or prove a new long-running Worker.

The server establishes its snapshot before strict UTC time. Pending, running,
returned, raised and controlled partial discovery/dispatch errors are distinct;
the 180-second anchor is the cycle start, call start or actual completion as
appropriate. The response expires within 60 seconds or at the earliest threshold.
Clients deduct request time and use monotonic expiry; failed/expired readings
withdraw old completion. Collector configuration mismatches are not disabled
or fresh. No consumer health, business success or incident history is inferred.

Worker startup checks database/environment before acquiring one live PostgreSQL
session advisory lock. A second owner is refused, never timestamp-taken-over;
the original held connection and lock are checked between stages. Exit waits
for the in-flight scan thread before releasing ownership. Every cycle atomically
replaces the profile and all 14 initial policies; phase writes match the exact
run/cycle/profile/previous value. Research-only skips five financial stages;
real databases do not claim approved financial scheduling. Metadata failure does
not manufacture freshness. No migration or frozen financial source changed.

Run `pytest tests/test_scan_records.py tests/test_system_scans.py tests/test_worker_presence.py tests/test_worker_scans.py tests/test_worker_guard.py tests/test_research_scan_observer.py` for pure/fake boundaries. The additional
`tests/test_scans_readonly_pg.py` requires `LAICAI_SCANS_READONLY_ACCEPTANCE=1`
and both existing alerts/isolation flags above, with the same exact retained
TEST database. It checks real RR/read-only scan SQL, fixture isolation, original
exports and unchanged full fingerprints, without seed, migration or processes.
Original financial exports retain their own locking semantics; only scan/task
projection queries are asserted RR/read-only.

`tests/test_full_scans_pg.py` requires `LAICAI_FULL_SCANS_ACCEPTANCE=1`,
`LAICAI_E2E_DATABASE_ISOLATED=1` and private `LAICAI_TEST_DATABASE_URL` with role
`laicai`, 127.0.0.1:15432, no options and a separate `test` name segment. It
fingerprints the source, normally migrates only a new owned random TEST database,
then tests real session conflict/release, stub scan cycles, generation fences and
actual RR/read-only HTTP. It is not business dispatch or queue consumption. Only
the migration helper launches a finite subprocess; no API/Worker is started.
Cleanup verifies name/OID/owner/comment and drops only its own temporary database.
Use `--tb=short`; missing flags skip explicitly, setup failures fail closed.

On 2026-10-13 a temporary loopback API verified daily real states late/missing
and fixture privacy, then was stopped. The subsequent daily 8000 replacement
call was rejected before execution: the original ready API remains and does not
yet expose scans. Do not reroute the frontend to bypass that block. Worker is
still absent. On 2026-10-16 both retained APIs remain ready but scans404; neither
was restarted. See [current acceptance](../docs/acceptance-full-scans-20261016.md)
and [historical runtime limits](../docs/acceptance-system-scans-20261013.md).

## Run locally

Run commands from `backend/`; root `README.md` documents the complete application.

```powershell
uv sync --frozen
uv run python -m laicai.server --host 127.0.0.1 --port 8000
```

`laicai.server` is the sole supported daily API launcher. It installs closed JSON
logging before runtime imports, disables raw access/TRACE output, and uses static
unexpected-error responses. The Worker configures the same sink. Do not replace
it with bare Uvicorn or install extra raw handlers. This is not authentication,
TLS, a durable security ledger, or proof that either process is running. See the
[operational logging contract](../docs/safe-operational-logging.md).
The Windows start script verifies the current module and repository interpreter;
cooperative stop binds the original private launch ticket and held server/launcher
PID, native birth and image identities. It does not adopt unmanaged old processes.
Historical factory previews below are separate acceptance fixtures, not covered
daily launchers. `--no-access-log` alone does not suppress exception tracebacks.

The Windows `start-backend.ps1` additionally requires PowerShell 7 and a complete,
explicit PostgreSQL URL without query parameters or PG environment overrides.
It compares current source/schema/configured-target fingerprints and a stable
API instance around readiness, then rechecks listener ownership. A mismatch
rejects reuse without stopping the occupant. `GET /api/v1/runtime` reads only
startup-frozen memory with `Cache-Control: no-store`; unavailable identity is a
static 503. Its target hash is not an actual PG/OID or authentication proof;
neither fingerprint establishes Worker identity. The settings UI fetches only
on a button click and compares schema only. See the
[finite acceptance](../docs/acceptance-local-runtime-identity-20261021.md).
PowerShell7 `pwsh -NoProfile -File scripts/stop-backend.ps1 -Port 8000` uses the
original private control under `%LOCALAPPDATA%\LaicaiApiControl`. Stop requires
neither current source/configuration nor database readiness. It waits for normal
drain, lifecycle result, both native exit0 observations and port release; a client
timeout retains unknown without killing or replacing the original STOP. The
server result alone is not a native exit proof. This stops only the API; Worker
control and active-monitor acceptance remain separate. See the
[finite normal-process acceptance](../docs/acceptance-local-api-control-20261024.md).
Do not start the current code against the retained daily0033 database.

For a controlled Windows Worker, run from the repository root:

```powershell
pwsh -NoProfile -File scripts/start-worker.ps1
pwsh -NoProfile -File scripts/stop-worker.ps1 -ControlDirectory '<exact original directory>'
```

Start defaults to research queues; `-FullQueues` is explicit and retains the
original safety guard. Keep the exact private directory printed on startup.
Worker tickets live under `%LOCALAPPDATA%\LaicaiWorkerControl`, independently of
the API. Stop selects only that original instance and ignores the current DB
configuration. It calls the real consumer's `Worker.stop()`, preserves unlimited
job drain and the 60-second scan, and waits for scanner, queue registration,
opened pools, presence and engine cleanup. The client separately verifies both
original native exits. Timeout preserves unknown and the same STOP; it never
kills or adopts a process. Logs are unique `artifacts/worker-<launch_id>.*.log`.
The new-owned0045 idle/job-drain/restart acceptance preserves the single original
health job and events, exact operational changes and cleanup. It does not prove
a blocked scanner, active API monitor, full queues or multi-day operation. See
the [finite Worker acceptance](../docs/acceptance-local-worker-control-20261024.md).

The API can start without a database: `/api/v1/health` is live with
`database.status=not_configured`, while `/api/v1/ready` returns 503.
Set `LAICAI_DATABASE_URL` to a `postgresql+psycopg://` URL for a dedicated local
database, then initialize it and run the separate worker:

```powershell
uv run python -m laicai.platform.migrate
uv run python -m laicai.worker
```

Migration is an explicit operation, never an API/worker startup side effect.
Business migrations run through Alembic; initial queue SQL comes from the locked
Procrastinate package. Existing queue schema/version mismatches fail closed and
require a reviewed migration; upgrades never drop/re-create job tables.

The three formal migration/disclosure/dataset CLIs now have
[finite safe-output acceptance](../docs/acceptance-formal-cli-safety-20261022.md).
Each configures the existing stderr sink before runtime imports, admits arguments
without echo and discards direct in-process runtime prints without retaining them.
Successful migration text, disclosure dict repr and single dataset ID remain;
the ID is emitted only after transaction, session-close and pool-dispose confirmation.
Disclosure busy/not_due/waiting still exit0: command completion is not collection
success. Failures use static JSON; uncertain outcomes never claim rollback.
Business `migrate.main()` remains argument/logging independent. No new migration,
source permission or daily cutover follows. Full non-integration backend16860
passed/1413 deselected includes220 new checks; nine fresh processes prove only
help/bad-argv/unconfigured admission, not actual registration or migration.

In another terminal, `uv run python -m laicai.worker --enqueue-check` queues a
harmless receipt test. `--once` scans persisted windows, drains its configured queues
and exits. Use `--research-only` to exclude financial scans and simulation jobs.
A continuous worker scans on startup and every minute; retry slots are
15 minutes within an explicit close+30m to close+6h window. Set
`LAICAI_MARKET_COLLECTION_ENABLED=1` to enable the reviewed BaoStock source;
the worker validates instrument identity and the local calendar before registration.
The HTTP process only reads stored results and never fetches source data.
Windows uses a selector event loop; Linux containers
remain the production baseline because Windows signal handling is limited.

Optional `LAICAI_STATIC_DIR` points to a built frontend directory with `index.html`.
Only known SPA entries and `/assets` are served; unknown API paths remain 404.
`LAICAI_DB_CONNECT_TIMEOUT` defaults to 3 seconds and accepts 1–10.

## Verify

```powershell
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```

Real PostgreSQL tests are opt-in: first migrate a dedicated disposable test
database using `LAICAI_DATABASE_URL`, then set `LAICAI_TEST_DATABASE_URL` to that
same URL and run `uv run pytest -q`. Tests append UUID-tagged queue jobs and
receipts; watchlist tests own unique synthetic instrument IDs and only remove
their own rows. Without this variable real-database integration checks are explicitly skipped;
SQLite is never used as a substitute. Upstream Starlette/AnyIO deprecation
warnings are currently visible, not suppressed.

The process smoke checks start and stop two fresh API instances and two fresh
worker instances per tested worker mode. Each test case now creates its own
random `laicai_test_process_<uuid>` empty database using `template0`, then runs the
existing business/queue migrations with both database environment variables bound
to that new database. The declared suite database must have a separate `test`
name segment; its business rows and pending queues are not used or cleared.
The test role needs `CREATEDB` and access to the `postgres` maintenance database;
creation/initialization failures are errors, never skips or fallback to the suite
database. Initialization is outside the unchanged 15-second consumption deadline.
After its children stop, cleanup compares the exact random name, database OID,
owner and unique database comment before dropping only its own database. It does
not force-drop databases or terminate unrelated sessions; mismatches fail closed.
Subprocess environments have fully redacted diagnostic representations.
They bind temporary API ports to the loopback address only. Research
tests additionally enqueue real PostgreSQL jobs and run a separate fixture-only
worker twice, verifying immutable results after restart. The test entrypoint lives
outside the distributable package and refuses non-test databases.

For an explicitly Worker-free check, run
`pytest tests/test_process_database_postgres.py tests/test_process_smoke.py -k "not test_worker_restarts_and_consumes_new_health_jobs"`.
This verifies real migration, API restart, source preservation and owned cleanup;
it does not prove Worker consumption or continuous operation. Inventory tests
load the shared restore verifier by a fixed repository-relative file location,
so collection from `backend/` needs no repository-root `PYTHONPATH`.

## API boundaries

T17A adds independent immutable account valuations (`0013_account_valuations`,
`0014_valuation_sequence`). `GET /api/v1/simulations/accounts/{id}/valuation-reports`
accepts `scope`, `limit` and an opaque `cursor`; reads never refresh a valuation.
Each report binds an account fact prefix, `as_of`, `known_at`, source receipts and
its own calculation manifest. Sequence watermarks keep later publications out of
an in-progress history read. Missing or unresolved inputs produce incomplete
totals, not zero prices. Cash includes frozen cash; do not add the frozen amount again.

The worker checks up to 50 eligible fixture accounts each minute, including
paused, stopped and archived ones. Checks normally repeat after 15 minutes and
on head revision changes. Immutable reports are deduplicated by account state,
valuation time, inputs and runtime; checks cannot change financial history.
Financial providers and approval policy are server-only, independently configured,
and empty by default. Financial execution currently supports isolated `TEST:`
accounts only. Company-action posting and independent benchmarks are described below.

`valuation_audit.verify` is an explicit read-only recomputation check, not part of
the GET handler. It requires the report's exact valuation manifest to match the
current application; an incompatible environment is explicitly rejected. Stored
reports and bindings remain immutable. Use different databases for future-clock
suites and final browser/restore evidence.

- `GET /api/v1/instruments` reads the registered `XSHG:510300` identity. Without
  a configured database it returns the explicit unverified candidate; a configured
  unavailable database returns 503. Metadata collection verifies the ETF identity
  before updating its name and capabilities. Optional `q` (80 characters), `asset_type` and `venue`
  filters perform case-insensitive search; an unmatched search returns no items.
- `GET /api/v1/market-categories` exposes explicit memberships, not inferred venue
  or permission rules. Four core categories remain visible even when empty;
  extra categories require configuration. Optional `category_id` on instruments
  filters memberships; unknown/hidden categories return 404 and invalid
  configuration returns 503. Categories need no database migration.
- Explicit `research.status="disabled"` restricts public views to sealed quotes:
  strategy/context references and MA values are null; observations report
  `RESEARCH_DISABLED`. Registered-rule validation/start/scheduling/publication
  recheck this, including stale identities and disable-after-claim races.
  Pausing/stopping and history remain available; metadata refresh does not remove
  the restriction. This is a public projection over the existing internal MA
  publication seal, not independent quote ingestion.
- `GET /api/v1/watchlist` reads PostgreSQL memberships; `PUT /api/v1/watchlist/{id}`
  adds one idempotently and returns its original `added_at`; `DELETE` removes only
  the membership, never the identity or market data. IDs include venue and symbol;
  two venues sharing a symbol remain independent. A retired catalog identity can
  still be removed from saved favorites, but cannot be newly added.
- Missing/unreachable databases or pending migrations return an explicit 503,
  never a successful empty watchlist. Unknown identities return 404; demo IDs
  cannot be saved. PUT/DELETE only accept local hosts and trusted local/same-origin
  browser origins; these checks are not user authentication or public-deployment security.
- `overview`, `bars` and `observations` read published immutable snapshots when
  present; otherwise they return explicit unavailable states. Decimal values are
  strings. Quote/strategy contexts remain frozen across chart and history requests.
- Pass the opaque overview `view_context.id` unchanged to bars and observations;
  context mismatch returns 409. Observations use stable cursors, at most 20 records
  per page, with source/bar references and original MA results.
- `profile` remains unavailable. `distributions` independently reads immutable
  reviewed SSE cash-distribution disclosures; no missing field becomes zero.
- `GET /research/collection-status`, `/research/runs` and `/research/runs/{id}`
  under `/api/v1` expose gate and task/attempt diagnostics, never tokens, credentials
  or provider payloads. Registry configuration is not proof that a worker is online.
- `GET /api/v1/strategies/ma-5-20?instrument_id=...&data_mode=real|fixture&context=...`
  returns the closed `fixed-market-strategy/v1` contract and exactly the specified
  view. Without `context`, it returns `rules_only` with null observation/context
  and no database access. No latest or old-contract fallback is retained.
- `/api/v1/strategies/templates`, `/drafts`, `/releases` and `/instances` implement
  registered-rule research configuration. Writes require local origins, command
  idempotency keys and revision checks. Publishing never enables a job or trades.
  Archiving only hides a release; it never deletes history or changes run intent.
- `GET /api/v1/strategies/releases/{id}/runtime` reads the mode-specific worker
  heartbeat, current instance revision and per-release scan/job evidence. Saved
  running intent is not proof of an online worker. A heartbeat older than three
  minutes removes the online assertion; failed/missed/blocked jobs remain explicit.
- `GET /api/v1/strategies/releases/{id}/observations` reads registered-rule facts.
  Pass its opaque `context` and `next_cursor` unchanged for stable 20-row pages.
  Release/config/code/mode, read cutoff and sequence watermark are bound together.
  Inputs expose sealed snapshot/calendar hashes and source review references,
  never raw provider responses. Both endpoints are read-only and never calculate
  or enqueue work.
- `/api/v1/backtests/datasets`, `/runs` and `/reports/{id}` expose historical research
  separately from forward simulation. Only trusted internal adapters can register
  execution datasets: there is no raw price/event upload or approval override API.
  A run freezes the release, full dataset interval, independent benchmark budget,
  costs, rules, environment and input hashes. The worker computes outside a transaction;
  report insertion and success commit together. Cancellation and lease tokens prevent
  stale results. Recovery retries at most three attempts with a five-minute lease.
- Report exports support derived JSON/configuration and NAV CSV only. Source prices,
  calendar members and corporate-action payloads remain sealed in the database.
  Real derived exports require an explicit reviewed policy; fixture exports are labelled.
  Corrections reference an earlier report and require a reason; old reports remain.
- `POST /api/v1/simulations` always returns 403. Unknown IDs return 404.

### Reviewed real historical dataset

`research/backtests/baostock_dataset.py` registers only the fixed H1 profile from an
exact sealed real market context. Source/calendar reviews, raw and normalized bar
hashes, snapshot binding, identity, units, receipt times and complete sessions are
rechecked; approval labels cannot authorize altered prices, costs, cash or coverage.
Experiment capital and registered strategy parameters are separately frozen from
the user's validated request; they do not rewrite the approved dataset template.
With `LAICAI_DATABASE_URL` set, run from `backend/`:

```powershell
uv run python -m laicai.research.backtests.baostock_dataset --context "<view_context.id>"
```

The registered release must use a 180-minute after-close delay. Actual October
receipts remain intact and historical publication times remain unknown:
`assume_after_close` is limited research, not historical-known or forward performance.
Daily open at 09:30 is an execution proxy. Retrospective action coverage ends June
30; no-events lists cannot be extended to future dates. All costs and liquidity
parameters are research assumptions. The frozen maximum order quantity is enforced
on buys and sells; oversized requests are rejected, never silently truncated.

Public reports retain a frozen basis summary while redacting raw evidence. UTC
response timestamps do not modify frozen facts. Capability-disabled instruments
are checked at create/replay, claim and publication; historical reads remain.
JSON/CSV exports for this real source return `DERIVED_EXPORT_NOT_ALLOWED`.

The opt-in `backend/tests/test_backtest_live.py` uses only a separately restored
real database named `laicai_test_backtests_live…`, `LAICAI_TEST_DATABASE_URL`,
`LAICAI_BACKTEST_LIVE_ACCEPTANCE=1` and `LAICAI_E2E_DATABASE_ISOLATED=1`.
It runs two finite research-only workers and an independent Decimal oracle;
market/observation/prediction/account histories must stay unchanged. Never run
future-clock or synthetic-price suites against it. Current-core changes require
a new isolated database; old frozen manifests and histories are not rewritten.

### Prediction targets and maturity

An optional `prediction_target` freezes a 1–60-session close-to-close, unadjusted
price-direction target with positive/negative Decimal thresholds. Equality belongs
to bullish/bearish respectively; values between the thresholds are neutral. Old
releases without this field remain trend observations and never enter hit rates.
Publishing a target does not generate a prediction or create an account.

- `GET /api/v1/predictions/releases/{release_id}?scope=formal|backfill` returns the
  full-cohort summary and the first 20 records. Pass its opaque `context` and
  `next_cursor` unchanged for subsequent pages; both prediction and evaluation
  sequence watermarks are frozen. Real/fixture and formal/backfill remain separate.
- `GET /api/v1/predictions/{id}/evaluations?context=...` reads append-only evaluation
  revisions; `/export?context=...&format=json|csv` exports derived values only.
  Both starting-input and maturity-price source permissions must allow real exports.
- There is no public prediction upload, clock override, evaluation command, or
  manual end-price import. The independent worker sweeps once per minute. Durable
  rotating cursors prevent gated records from starving healthy ones; interrupted
  work remains eligible on the next cycle. Issuance/revision locks ensure idempotence.
- Formal issuance requires running intent, a published immutable snapshot, an
  approved source/calendar, the configured after-close window, and a valid formal
  registered observation for the same release, snapshot and current instance
  revision. Real prediction use additionally requires its own exact source/hash
  approval; that approval map is currently empty. Daily research approval alone
  cannot authorize predictions. Historical
  backfill retains its actual generation time and cannot become a formal prediction.
- Pending, due-but-not-processed, missing, anomalous and valid outcomes stay distinct.
  Only valid matured samples form the hit-rate denominator. The starting price stays
  frozen; corrected end prices create a new version with a reason, not a new prediction.
- New issuance and issuer-idempotency retries fresh-read and SHARE-lock the instrument
  capability; quote-only research returns `RESEARCH_DISABLED`. Formal lock order is
  release → instance → instrument, with the new-issuance clock sampled afterwards.
  Existing permitted retries keep their paused/stopped semantics; historical reads
  and maturity evaluation remain available. See
  [the capability acceptance](../docs/acceptance-prediction-capabilities-20261011.md).
- A pure sealed-input contract checks calendar columns/content/reviewed sessions,
  contiguous snapshot positions and counts, the fixed market seal, each bar's
  source coverage/receipt/units/Decimal values, and the original canonical hashes.
  The new helper fingerprint participates in new issuance input hashes; existing
  frozen calculation schemas and market history are not relabelled. Maturity is
  independently resolved from the original calendar, not the row's claimed due time.
  Safe, known malformed price revisions append an unscored anomalous evaluation;
  unavailable source permission or unsafe clocks explicitly defer instead.
- Read pages expose `issuance.status=blocked|not_checked`, a reason and a current
  `checked_at`. This is a capability hint, separate from the statistics' frozen
  `as_of`; `not_checked` never means ready or Worker-online. Each row includes safe
  `source_refs` and `export_permission`; page and download use the same fail-closed
  input/maturity permission projection. GET never issues, evaluates or fetches prices.

The [2026-10-11 source-use review](../docs/baostock-prediction-use-review-20261011.md)
did not establish permission for real formal predictions or derived export. The
[October25 independent review](../docs/baostock-prediction-use-review-20261025.md)
now admits only the original510300 source/evidence pair for private local direction
research; export and real financial permissions are unchanged. Actual formal
issuance and maturity still require fresh sealed inputs and their real legal windows.
For the historical real-input gate acceptance, explicitly set
`LAICAI_PREDICTION_REAL_ACCEPTANCE=1`, `LAICAI_E2E_DATABASE_ISOLATED=1` and the dedicated
`LAICAI_TEST_DATABASE_URL` pointing to `laicai_test_predictions_real20261011`, restored
from the T14 backup (or its explicitly named `laicai_test_predictions_real_restore20261011`
recovery copy), then run `backend/tests/test_prediction_real.py`. It validates
183 real sealed bars and preserves business fingerprints; the only configuration
write is a disabled target-defined release. No prediction or Worker is started.
The GET-only browser harness uses `LAICAI_T22_REAL_READONLY_E2E=1` and the isolation
flag with `playwright.prediction-real-readonly.config.ts` against parent-owned 8030.

Migration `0009_predictions` adds immutable facts and contiguous evaluation chains.
The reviewed daily source does not enable prediction releases or financial
execution; the current fixed MA observation has no prediction target. For isolated
browser acceptance, build the UI,
use `laicai_test_pipeline20260916`, set `LAICAI_PREDICTION_LIVE_E2E=1` and
`LAICAI_E2E_DATABASE_ISOLATED=1`, and run `e2e/prediction-live.spec.ts`. Its owned 8015
API and separate workers use explicit synthetic histories; no production gate is patched.

### Official ETF cash-distribution disclosures

Migration `0027_fund_distributions` follows `0026` and adds one immutable snapshot
table. Back up an existing supported database before explicitly migrating it.
The SSE adapter only accepts `XSHG:510300`, the reviewed 2026 interval and exact
cash-distribution templates. It stores listing/PDF hashes and actual receipt times;
one unsupported document rejects the whole batch rather than publishing a partial
success. The parent enforces a 65-second total deadline over one clean-environment
child that both collects and decodes: no PDF descendant can be orphaned. Decoding
also has resource limits. `pypdf==6.20.0` is now locked.

After registering the verified identity, opt in to finite collection from `backend/`:

```powershell
$env:LAICAI_FUND_DISTRIBUTIONS_ENABLED = "1"
uv run python -m laicai.market.distribution_collection --once
```

The setting defaults to false and is independent of market collection. An existing
Worker can scan it every 12 hours on success or after a 15-minute failure backoff;
the finite command does not start a Worker. Advisory locking serializes collectors.
Snapshot publication and success metadata commit together. Existing disabled
display capability remains disabled, including a withdrawal during collection.

`GET /api/v1/instruments/XSHG:510300/distributions` is a read-only local query;
it never fetches SSE. `limit` is 1–20 and cursors bind a fixed immutable snapshot,
instrument and offset. A missing snapshot is explicitly not connected; revoked
display returns 403. Known records have per-unit CNY amounts and announced dates,
not payment confirmation. `history_complete=false`, `ttm_cash_per_unit=null` and
`distribution_yield_ttm=null`: discovery does not establish complete action coverage.
This adapter installs no financial provider/approval and cannot post account cash.
See [source review](../docs/sse-distributions-source-review-20261011.md) and
[acceptance](../docs/acceptance-fund-distributions-20261011.md).

The new lockfile changes the financial environment fingerprint, even though this
module is display-only. Keep historical account bindings untouched; do not relabel
them to restore a preview. New current-environment TEST acceptance needs a new
isolated database. The historical 8035 real-market preview has stopped, with its
database and backup retained. The historical v7 TEST decision preview on 8036
has also stopped; it is synthetic engineering evidence, not a replacement
real-market dataset or the current local application.

### Registered strategy observations

Migration `0026_strategy_observations` directly follows `0017_comparison_reports`;
retired experimental revisions are intentionally skipped. Back up supported
databases before the explicit upgrade. The migration adds one append-only table,
frozen-input binding checks, and a single valid observation per release/day across
formal and initialization kinds. It never rewrites previous business facts.

`research.observe_registered` evaluates the registered rule over an already sealed
fixed-market snapshot. It does not fetch prices or substitute the fixed MA result
for the chosen rule. Lock order is release → instance → run; publication samples
the actual clock again after waiting, checks attempt/revision/window validity, and
commits the fact and successful run together. Pausing fences outstanding attempts;
re-enabling registers a new revision without duplicating an existing valid day.
Insufficient history preserves null direction/weights instead of zero cash exposure.

Formal execution uses each release's delay/deadline. Initialization is permitted
only after the latest closed session's formal deadline, retains its actual
generation time and cannot issue a formal prediction. Only the latest closed
session is eligible; missed historic windows are not retrospectively formalized.
The ordinary worker scans real releases; TEST fixtures require a dedicated test
database and an explicitly fixture-mode internal scan.

Actual-clock/real-price acceptance uses `LAICAI_REGISTERED_LIVE_E2E=1` and the
separate `LAICAI_REGISTERED_LIVE_DATABASE_URL`, then runs
`backend/tests/test_registered_observation_live.py` from the repository root.
It creates two acceptance-owned releases and runs two finite `--once` workers,
so it must never target a personal database. See
[the module acceptance](../docs/acceptance-registered-strategies-20261011.md).
Finite process success does not prove an unattended worker remains online.

`prepare_batch` validates and calculates outside a transaction. `commit_observation`
uses the caller's locked run transaction. Queue insertion receives the same raw
psycopg connection as the business transaction: no after-commit best-effort enqueue.
Leases and attempt tokens fence late workers; publication and successful run state
commit together. Formal/initialization results are unique per day; corrections append
research records and cannot overwrite effective history. Never disable immutable
triggers to refresh a fixture: use a new dedicated test database if frozen code changed.

`execution/kernel.py` is a separate pure Decimal execution/accounting core. Its
fixture tests cover the PRD NAV example, fees, reservations, partial fills, dividends,
splits and valuation completeness. Actual venue rules and formal simulation remain
gated; see `docs/execution-kernel.md` in the repository root. Persistent fixture
accounts now use the transaction/replay layer described below, not mutable balances alone.

`research/backtest/` implements the separate historical clock. A close-derived
decision can only submit for a later legal open. Unknown historical availability
requires an explicit limited-research assumption; captured timestamps are retained.
Missing valuations do not become zeros, and unadjusted signals/marks are disclosed.
Never treat synthetic calendar, costs or action coverage as actual exchange rules.
Changing calculation files requires restarting API/worker; a mismatched loaded
environment rejects new work instead of relabelling the old algorithm.

## Simulation data prerequisites

`execution/readiness.py` checks four explicit evidence categories against a trusted
registry. Approval binds normalized payload contents, source/adapter identity,
coverage, availability, freshness and supported execution rules. Known corporate
action cases must match independently approved normalized events. Empty events
alone never prove coverage. Fixture readiness never enables real simulation.

`GET /api/v1/simulations/readiness?instrument_id=XSHG%3A510300` exposes only status,
reasons, evidence identifiers and timestamps. The server owns the check clock;
configured PostgreSQL reads resolve the registered catalog identity in the same
read-only transaction, even when no evidence loader exists. An unavailable or
malformed registration returns sanitized 503 rather than reverting to a configured
candidate; this keeps the catalog and prerequisite response consistent. Missing loaders
produce four unavailable capabilities without a fabricated window. Loader/storage
failures return sanitized errors, not a false successful check. Both loader and
approval registries currently remain empty. `POST /simulations` still returns 403.

`GET /api/v1/simulations/sources?instrument_id=XSHG%3A510300` separately inventories
stored research inputs, not execution readiness. A repeatable-read, read-only
transaction verifies the current published snapshot's own seal, complete members,
calendar and source hashes. It returns only identifiers, coverage, counts and
timestamps for market/calendar/opening/actions/rules. Missing counts are null;
bad latest inputs are invalid rather than silently replaced with older records.
Market receipt is the maximum actual member receipt, not source publication;
calendar `as_of` is separate and its independent receipt stays unknown.
History can be intact but stale, outside coverage, or unapproved for simulation.
`formal_data_ready` and `simulation_enabled` always remain false in this inventory.
This endpoint never calls providers, enqueues work, creates accounts or changes
the existing readiness contract or frozen financial environment.

The real read-only audit uses the existing `laicai_test_predictions_real20261011`
and its independently restored database, with
`LAICAI_SOURCE_INVENTORY_LIVE_E2E=1`, `LAICAI_E2E_DATABASE_ISOLATED=1`, and separate
`LAICAI_SOURCE_INVENTORY_DATABASE_URL` / `LAICAI_SOURCE_INVENTORY_RESTORE_DATABASE_URL`.
Run `pytest backend/tests/test_source_inventory_live.py`; it verifies all-table
fingerprints before/after, compares a preserved baseline on later runs, and never
seeds data or starts a Worker. The browser
suite `playwright.source-inventory-readonly.config.ts` only reads the parent-owned
isolated 8030 API and built UI. Neither suite may target personal databases.

For read-only browser acceptance, build the UI and use the dedicated migrated
`laicai_test_pipeline20260916` database with `LAICAI_READINESS_LIVE_E2E=1` and
`LAICAI_E2E_DATABASE_ISOLATED=1`. Run `e2e/readiness-live.spec.ts`; its owned 8016
process serves the unchanged app without seeding data or approving sources.

## Fixture account transactions (T16A)

Migration `0010_simulation_accounts` adds frozen openings, append-only operation facts
and independently idempotent commands. `execution/accounts.py` owns account locking,
revision checks, final server acceptance time and verified projection caches.
`signals.py` derives quantity/budget from a sealed formal input and frozen strategy;
`replay.py` reconstructs complete orders/lifecycle from original rules/calendars,
checks hashes/events and never reads later prices. All commits belong to the caller.

These internal functions require explicit test scope, `TEST:` identities and matching
configured/connected database names containing a separate `test` segment. T16A added no public
account/order write route. Pause/stop cancels only accepted orders still
before cutoff; locked orders keep reservations. Stopped accounts cannot resume.
Archival does not liquidate. T16B adds confirmation below; resume readiness,
valuation and the independent benchmark remain later acceptance units.

The complete submit fact stores its original confirmation deadline, but no confirmation
job is queued in T16A. Code/dependency mismatches fail closed; do not disable immutable
triggers when updating fixtures. See `docs/acceptance-simulation-accounts.md` for
transaction, concurrency and actual backup/restore evidence. Existing databases need
an explicit backup and migration before starting the new source; startup never migrates.

## Durable confirmation and account views (T16B)

Migration `0011_simulation_confirmation` adds append-only opening-evidence receipts,
confirmation runs and attempts. Submission registers its run in the same transaction.
The independent worker scans due original-session closes and enqueues `simulation.confirm`.
Run/attempt fencing, ledger facts and the resulting account cache publish atomically;
lease checks after account-lock waits and after booking reject stale workers.

Missing evidence retains the original reservation and retries every 15 minutes;
it does not consume the three-consecutive-transport-failure budget. Partial fills
settle once, release the original reservation, and cancel the unfilled remainder.
Late evidence must match the original opening. Terminal fills are never repriced.

`GET /api/v1/simulations/accounts` and `/{id}` expose independent account read models;
explicitly confirmed lifecycle routes pause/stop, cancel before cutoff, or change
archival visibility. Running accounts must pause/stop before archival. Default scope
is `real`; `scope=fixture` also requires a dedicated test DB and `TEST:` identity.
No HTTP account/order creation, evidence upload, supplied clock or bare resume is
available. `POST /api/v1/simulations` still returns 403. NAV is supplied only by
the separately validated fixed-comparison module, not by cash balances.

Account manifests include evidence and confirmation-policy code. Back up financial
history before changing frozen source; the current service rejects mismatches,
not as zero balances. Never rewrite immutable bindings to make a test pass or add
retired execution services to work around the rejection.

Real browser acceptance uses a built frontend, the migrated dedicated
`laicai_test_pipeline20260916` DB, `LAICAI_CONFIRMATION_LIVE_E2E=1` and
`LAICAI_E2E_DATABASE_ISOLATED=1`. From `frontend/`, run
`npx playwright test --config=playwright.confirmation-live.config.ts`.
Its owned 8017 process and separate `worker --once` use only labelled synthetic
histories; this is not evidence of live-market execution. The test does not start
8000 or Vite and retains immutable fixture histories. Use a separate database for
future-clock unit/integration tests: even sequential scans can advance existing
pending acceptance tasks. Do not run other write tests against a browser/restore
acceptance database. See `docs/acceptance-simulation-confirmation.md`.

## Registered observation consumption (T16D)

`accounts.submit_scheduled` selects only a valid formal `StrategyObservation`
for the account's immutable release, mode and decision day. It uses that fact's
exact snapshot, original successful publication attempt and complete output.
A market publication alone, initialization result or another release cannot
substitute; no manual TEST adapter is used as an automatic fallback.

Creation/latest resume must precede the decision close and generation. Original
generation, recording and account planning times stay distinct. Observation
validity does not extend the original submission window or move the opening.
Current research-instance state does not replace the financial lifecycle gate.

The immutable submission contains a complete `registered-signal/v1` receipt.
Replay validates the frozen receipt, account binding, actual epoch and stable
order identity without looking up mutable later research-task projections.
GET and ledger exports project only stable IDs, times, revisions and hashes;
malformed automatic provenance fails closed, never displays unverified amounts.
The result hash is a consumption-proof hash, not just a strategy-output hash.
T16E adds independent immutable no-trade receipts, described below. The T16D
retained database remains historical v6 evidence; do not relabel its bindings.

Finite full-chain acceptance uses only
`laicai_test_registered_bridge_accepted20261011`. Historical setup/first cash marks
are explicit private TEST fixtures; confirmation, final marks and comparisons
use restored system UTC. The GET-only factory
`accept_registered_account_bridge:create_preview` requires
`LAICAI_REGISTERED_BRIDGE_ACCEPTANCE=1` and `LAICAI_E2E_DATABASE_ISOLATED=1`.
It never seeds, migrates or starts a Worker. Never reseed the retained database,
run future-clock tests against it, relabel old bindings, or treat synthetic
acceptance as production permission. See
`docs/acceptance-registered-account-bridge-20261011.md`.

## No-trade receipts and unified decision history (T16E)

Migration `0028_decision_receipts` follows `0027`. Current accounts bind
`forward-account/v7`; immutable receipts freeze the registered observation,
original window/resume epoch, source proof, financial prefix and Decimal plan.
Target already met, cash-reserve limits and below-lot quantities are distinct.
Invalid input remains blocked. No-trade consumption atomically records a receipt,
finishes/advances the window and saves the idempotent command; it creates no
order or confirmation job and changes neither cash nor financial revision.

`GET /api/v1/simulations/accounts/{id}/decisions?scope=fixture&limit=10` combines
existing submit facts with these receipts. Optional `cursor` freezes both
financial and receipt watermarks; `current_schedule` remains a separate fresh
read. The route uses `REPEATABLE READ READ ONLY`, never locks the financial head
or calls providers. Ledger exports remain unchanged.

Finite acceptance retained `laicai_test_decision_receipts_accepted20261011` and
its independent restore. Set the database URL privately, plus
`LAICAI_DECISION_RECEIPTS_ACCEPTANCE=1` and `LAICAI_E2E_DATABASE_ISOLATED=1`, then
run `backend/.venv/Scripts/python.exe backend/tests/accept_decision_receipts.py audit`
with `backend/src` and `backend/tests` on `PYTHONPATH`. Never reseed the retained
database. The GET/HEAD-only factory `accept_decision_receipts:create_preview`
serves the built page on 8036 without registering providers or starting workers.

The browser harness additionally requires
`LAICAI_DECISION_RECEIPTS_READONLY_E2E=1` and
`LAICAI_DECISION_RECEIPTS_DATABASE_URL` selecting that exact isolated database.
Run `npx playwright test --config=playwright.decision-receipts-readonly.config.ts`
from `frontend/`; it has no webServer or write hooks. These synthetic historical
TEST scenarios grant no real-source permission or continuous-worker assurance.
See [acceptance and screenshots](../docs/acceptance-decision-receipts-20261011.md).

## Recorded 0033 Worker confirmation and one restart (T18A)

The owned TEST-only process acceptance passed on 2026-10-20: the first actual
Worker confirmed both original submitted orders; a second process handled a new
health task with a distinct run and complete 13/v3 scans. Strategy quantity/fee/
cash were 300/30/69970, benchmark 900/90/9910. Both financial histories and the
strategy's fixed JSON/CSV export hashes survived stop/restart unchanged. These
are two strategy exports, not four exports for both accounts.

The finite tool is `backend/tests/current_worker_confirmation_acceptance.py`.
It requires `LAICAI_CURRENT_WORKER_CONFIRMATION_ACCEPTANCE=1`,
`LAICAI_E2E_DATABASE_ISOLATED=1`, and a privately supplied
`LAICAI_CURRENT_WORKER_TEST_ADMIN_URL` for the exact logical placeholder
`laicai_test_worker_confirmation_admin` on loopback15432. It creates a new owned
random database, migrates normally, disables external sources, and uses a shared
90-second observation deadline for two Workers; bounded cleanup is additional.
Ordinary pytest tests only mocks/pure code, never this process workflow.

The current tool requires 0040 and 62 tables. A separate fresh owned run passed
on 2026-10-23, with 91 enabled protections, two new actual Workers and 14/v4
scans; see the [current acceptance](../docs/acceptance-current-worker-confirmation-current-20261023.md).
The successful 0033 artifacts retain their original version, times and scope.
The current test coordinator preserves its original unknown-exit retention code
over secondary dispose/checkpoint failures; four red/green cases and 465 related
offline tests passed. This changes no production financial module or dependency.

The user allows arranging these scoped isolated tests without repeated prompts.
This does not authorize daily/retained database changes, real simulation or
execution-policy workarounds. Only held test process handles are stopped, and
the exact ownership-verified database is normally dropped after exit/connection
closure is confirmed; uncertainty preserves it. The successful test database
and both processes were removed, and daily API/Worker/data stayed unchanged.

The earlier preparation failure was a 35-character synthetic symbol exceeding
the existing varchar(32); only the fixture was shortened and actual ORM length
regressions added. Red receipts remain. Final non-integration backend: 9376
passed, 1314 deselected, two existing deprecation warnings. See the [actual
acceptance](../docs/acceptance-current-worker-confirmation-20261020.md) and
[design/boundaries](../docs/current-worker-confirmation-plan-20261020.md).
Synthetic historical preparation plus current UTC confirmation is not real-time
advance submission, nonempty action/valuation/comparison, backup/restore or
multi-day stability; T18 overall and real simulation remain unaccepted.

## Current v7 nonempty account chain (finite T18 unit)

The retained source is exactly `laicai_test_current_chain_accepted20261011`;
the independent restore is `laicai_test_current_chain_restore20261011`.
`accept_current_account_chain.py audit` verifies the existing source;
`audit --restored` checks the exact clone against the original manifest.
Never reseed either database, relabel bindings or use a future clock against them.

For a local read-only preview, privately set `LAICAI_DATABASE_URL` to the source
using role `laicai`, host `127.0.0.1`, port `15432`, without URL query options.
The retained preview was running on 8037 on 2026-10-12 (PID `50012`), but is stopped
as of October 19. The command below describes that historical 0028 setup, not a
currently valid restart: current code requires 0040, while the exact source and
the factory's immutable baseline remain 0028. Do not upgrade the source, replace
its baseline or weaken readiness to make this factory start. A new owned preview
copy with a separately verified entrypoint needs explicit approval. Historical
operator command from the repository root:

```powershell
$env:LAICAI_CURRENT_CHAIN_ACCEPTANCE = '1'
$env:LAICAI_E2E_DATABASE_ISOLATED = '1'
$env:LAICAI_MARKET_COLLECTION_ENABLED = '0'
$env:LAICAI_FUND_DISTRIBUTIONS_ENABLED = '0'
$env:PYTHONPATH = "$PWD\backend\src;$PWD\backend\tests"
& .\backend\.venv\Scripts\python.exe -m uvicorn accept_current_account_chain:create_preview --factory --host 127.0.0.1 --port 8037
```

The factory audits existing data, requires built assets, allows GET/HEAD only,
and registers no financial providers. It does not seed, migrate or start a Worker.
The earlier October 12 preview startup block was resolved after explicit user authorization
by retrying the same launch path; no alternate startup mechanism was used.

After the preview is actually ready, set
`LAICAI_CURRENT_CHAIN_READONLY_E2E=1`, `LAICAI_E2E_DATABASE_ISOLATED=1` and
`LAICAI_CURRENT_CHAIN_DATABASE_URL` to the same exact database scope (no password
needed for this browser-only guard). From `frontend/`, run
`npx playwright test --config=playwright.current-chain-readonly.config.ts`.
There is no webServer, seed, database driver or Worker hook. The harness checks
three viewports, stored stages, four actual downloads and benchmark export 403.
Actual 8037 acceptance on 2026-10-12 passed 3/3 tests in 18.6 seconds at
1440/1024/390; all six screenshots were manually inspected. The subsequent
real-PG read-only check passed 1 test: all 45 tables retained the original
fingerprint and the four fixed financial exports were unchanged. See
[browser results](../artifacts/current-account-chain-readonly-20261011.xml) and
[post-browser PG results](../artifacts/current-chain-browser-post-readonly-pg-20261012.xml).

The daily database was separately stopped for a fresh backup and restore check,
normally upgraded to 0028, and verified for preservation. Its API was verified
ready on 8000 then, but is stopped as of October 19. The Worker launch was rejected
by execution policy and no Worker is running. Continuous background operation
and T18 overall remain incomplete.
These retained TEST facts grant no real-time financial-source permission.
See [scope, restoration, screenshots and pending checks](../docs/acceptance-current-account-chain-20261011.md).

## Corporate actions and v4 accounts (T17B)

Migration `0015_corporate_actions` adds immutable complete source receipts and a
per-account scanner cursor. Each `action` phase appends to the original account
fact chain, guarded by a unique account/action/phase index. Command, account and
cursor locks follow this order; no confirmation job is published under an account lock.
The worker scans at most 50 accounts and commits up to 8 phases independently,
including paused, stopped and archived accounts. An unfinished batch retries in
one minute; ordinary missing evidence retries in 15 minutes.

Dividend qualification uses record-date holdings; late booking uses the actual
server clock after older relevant executions settle. Ex-date receivables and
withholding payables are not spendable cash. Payment requires separately approved
final payment evidence; trading fees exclude dividend withholding. Integer splits
preserve total cost. Fractional shares, ambiguous order, conflicting terms and
retroactive changes across confirmed quantity events fail closed.

Order guards capture immutable coverage before the final clock/cutoff/lease
checks. Raw pre/post-split histories cannot be mixed; accrued dividends cannot
be combined with a cum-dividend reference close. Settled actions no longer
permanently block valuation or readiness. The source registries remain empty.
Recoverable corporate-evidence failures in confirmation wait 15 minutes without
spending the transport-failure budget or changing the original order/opening.
Attempt/token/lease fencing remains mandatory; failed runs are not revived.
Conflicting terms and malformed identities stay terminal, and a late split may
remain blocked rather than execute an old-unit order.

`GET /api/v1/simulations/accounts/{id}/corporate-actions?scope=fixture` returns
only stored financial stages, balances and source/worker status. It never loads
sources, books money or starts work. There are no public action-write endpoints.

Account and valuation manifests remain independently frozen. The current service
rejects mismatched environments; never edit bindings or disable immutable triggers
to run older accounts. T18 still needs to verify the current worker's complete business chain,
restart recovery and independent database restore. Browser acceptance uses fresh
`laicai_test_actions_accepted_final20260921`, port
8020, a built UI, `LAICAI_CORPORATE_LIVE_E2E=1` and
`LAICAI_E2E_DATABASE_ISOLATED=1`, with `playwright.corporate.config.ts`. Do not
reuse a future-clock integration database or rebuild dist while tests run.

## Independent benchmark accounts (T17C-1)

Migration `0016_benchmark_pairs` freezes account roles and one-to-one experiment
pairs. `benchmark_service.open_experiment` atomically creates two accounts with
the same inception, cash, currency and rules, and exactly one initial benchmark
buy. The benchmark uses approved pre-inception price/volume and the first legal
opening, never the strategy's signal or future price. Its order follows the
existing confirmation, corporate-action and valuation paths. Partial-fill
residuals and cash dividends are not reinvested. Missing original-opening or
corporate-action evidence retains frozen funds rather than inventing a fill.

The strategy may pause, stop or archive without controlling its benchmark.
Benchmark accounts are excluded from strategy lists, decisions and lifecycle
controls. Old standalone accounts remain unpaired; no historical benchmark is
backfilled. `GET /api/v1/simulations/accounts/{id}/benchmark?scope=fixture` exposes
the linked ledger and frozen initial plan, with no source loading or writes.
Fixed paired net-asset-value reports, same-page charts and derived exports use
the comparison module described below.

New accounts bind `forward-account/v7`, including independent no-trade receipts, benchmark policy, registered
observation consumption and source validation. Preserve existing bindings and financial history; the current
application explicitly rejects an incompatible environment.
Production source registries and public creation remain closed. Browser checks
use only a fresh `laicai_test_benchmark_accepted_final2_20260921` database, port 8021,
a built UI, `LAICAI_BENCHMARK_LIVE_E2E=1` and
`LAICAI_E2E_DATABASE_ISOLATED=1`; run
`npx playwright test --config=playwright.benchmark.config.ts` from `frontend/`.
The helper creates labelled synthetic inputs, then separate workers use real
system time. Do not run future-clock tests against this database.

## Fixed paired comparisons (T17C-2)

Migration `0017_comparison_reports` adds immutable `account_comparisons` and
independent `comparison_jobs`. The minute worker checks both account heads,
valuation watermarks and source-job checks; paused, stopped and archived
strategies do not stop comparisons. A refresh never writes financial facts.

Reports freeze both accounts under sorted locks, an independently approved full
calendar, original inception/capital and exact per-day valuation references.
Select the latest report below each saved watermark **before** checking its
completeness. Missing dates remain gaps; no earlier complete report or current
price may fill them. Later-known economic facts, conflicting action terms,
calendar changes and different raw bar revisions invalidate comparison points.
A newer blocked valuation check cannot silently leave an old complete value
current. Historical reads use the saved heads and blocked-state snapshot.

Inception NAV is 1; daily NAV is equity / original capital. Cumulative return is
NAV minus 1; period return is ending NAV / selected starting NAV minus 1.
Fees and dividend withholding already affect equity and must not be deducted
again. Known equity may remain explanatory while incomparable chart NAV is null.
An interior gap keeps the range incomplete even when both endpoints allow an
explicit endpoint return; a missing endpoint is never replaced by a nearby day.

Read-only routes (default `scope=real` remains disabled):

- `GET /api/v1/simulations/accounts/{strategy_id}/comparison-reports?scope=fixture`
- `GET /api/v1/simulations/accounts/{strategy_id}/comparison-reports/{report_id}?scope=fixture`
- The detail route accepts `start_at` / `end_at` matching existing point timestamps.

History pagination has a fixed sequence watermark. `latest_report_id` means the
last published version; live `current_report_id` means the verified worker
selection and can reuse an older identical report after recovery. It is null
when blocked, waiting or pending new heads/evidence. Do not overwrite the current
selection with a later history page. Reuse preserves original `known_at` and
publication times. GET never calls providers or refreshes reports.

The comparison manifest is independent of the account and valuation manifests.
Explicit reproduction requires all manifests to match the current application;
stored reports are never rewritten to achieve compatibility. Only isolated
TEST fixtures are supported; no production source, public execution or deployment
is enabled by this module.

## Account directory and ledger statements

`GET /api/v1/simulations/accounts` accepts `scope`, `include_archived`, `limit`,
and optional `context` / `cursor`. Responses include a fixed-member context and
`next_cursor`; balances remain current reads. Newer openings stay outside the
saved upper bound. Changed membership returns 409 instead of shifting pages.
Contexts are stateless, database/scope/filter-bound, and require the same isolated
TEST gate on every read. Only page members incur complete financial replay.

`GET /api/v1/simulations/accounts/{id}/export` requires `expected_revision` and
accepts `format=json|csv`. The locked head must match, then full existing replay
verifies its binding, facts and projection. A download never refreshes providers,
repairs a cache or writes history. The deterministic `account-ledger-export/v1`
statement includes exact decimal strings, UTC timestamps, claims, orders, events,
fact watermarks and allowlisted source IDs; never complete bindings, raw provider
payloads or credentials. CSV has a BOM and formula-safe text. It is not a backup.
Real simulation remains disabled; a fixture download grants no real export rights.

Historical v5 TEST restore and 53-account browser/download evidence are recorded
in [the acceptance report](../docs/acceptance-account-history-20261011.md).

Account **detail only** also exposes `strategy_release` with `id`, `version`,
`algorithm_id`, `published_at`, `config_hash`, and `code_hash`. It projects the
immutable release after verified financial reconstruction, never the current draft.
Publication must precede or equal opening; malformed or mismatched metadata returns
409 `FROZEN_RELEASE_MISMATCH`. Release version is not account revision. List and
ledger-export schemas are unchanged.

The retained `laicai_test_account_matrix20261011` fixture contains four experiments
(dual-MA/momentum × CNY/USD), eight accounts including independent benchmarks,
eight valuations and four fixed comparisons. It is not real-market performance
or a `StrategyObservation`-driven account chain. Both
`LAICAI_ACCOUNT_MATRIX_LIVE_E2E=1` and `LAICAI_E2E_DATABASE_ISOLATED=1` are required;
`LAICAI_DATABASE_URL` must select that exact database on 127.0.0.1:15432.

```powershell
$env:PYTHONPATH = 'D:/GitHub/laicai/backend/src;D:/GitHub/laicai/backend/tests'
backend/.venv/Scripts/python.exe backend/tests/accept_account_matrix.py audit
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_account_matrix_live.py
backend/.venv/Scripts/python.exe -m uvicorn account_matrix_preview:create_preview --factory --host 127.0.0.1 --port 8033 --no-access-log
```

Set the URL privately; never put a password in command arguments. Build assets
first. The preview checks the retained baseline and rejects HTTP mutations and
SQL writes; it never seeds, migrates, registers providers or starts a Worker.
The audit permits existing `SELECT ... FOR UPDATE` reconstruction locks, blocks
DML/DDL, and compares every table, schema component and sequence before/after.
Only initial preparation uses `seed` against an empty migrated database. Financial
validation failures roll back before commit. A post-commit artifact failure reports
`MATRIX_DATABASE_COMMITTED_ARTIFACTS_INCOMPLETE`: preserve and inspect the database,
never automatically reseed or overwrite it.

## 精确预测输入核对（只读）

`GET /api/v1/predictions/releases/{release_id}/input-preview`只接受一个必填
`strategy_observation_id`，不接受客户端时钟、行情、许可或自动选择参数。
当前头变化返回409，不回退旧正式观察；正常响应逐项解释七类核对结果，
但永不授予发行资格。最长60秒有效，真实预测用途审批保持独立。
合同见[方案](../docs/prediction-input-preview.md)，已验范围见
[工程记录](../docs/acceptance-prediction-input-preview-20261020.md)。

从仓库根目录运行离线检查：

```powershell
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_prediction_input_preview.py backend/tests/test_prediction_input_preview_routes.py
```

PG专项另需`LAICAI_PREDICTION_INPUT_ACCEPTANCE=1`及
`LAICAI_E2E_DATABASE_ISOLATED=1`。私有变量
`LAICAI_PREDICTION_INPUT_TEST_ADMIN_URL`必须精确使用本机
`127.0.0.1:15432`、角色`laicai`及逻辑占位库
`laicai_test_prediction_input_admin`，不允许查询参数；不要把密码放命令参数或提交文件。
工具实际只连接维护库和自己新建的带所有权标记随机TEST库，正常迁移、测试、清理，
不连接日常/保留库，也不启动Worker。其直接调用业务函数生成观察，不等于后台消费验收。

```powershell
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_prediction_input_preview_pg.py --junitxml=artifacts/prediction-input-preview-pg-final-20261020.xml
```

仅在该回执全绿后，`LAICAI_PREDICTION_INPUT_CROSSSTACK=1`可单独运行前端
`src/strategies/prediction-input-crossstack.test.ts`，验证原公开HTTP数据由前端原解析器接受。
默认不启用上述PG/跨栈检查，跳过不算通过。

## Fund cash source refresh

The default-off `LAICAI_FUND_CASH_SOURCES_ENABLED` gate controls the existing
Worker's independent `fund_cash_sources` producer and finite
`python -m laicai.market.fund_cash_collection --once` due check. Both use the
same physical lease and `fund_cash_refresh.v1.schedule/result/receipt`. Recovery
adds the separate0042 immutable event chain, without changing the original keys.
Current scans require all15 entries and v5 records; historical
v4 evidence is not upgraded or used as a fallback.

Success schedules the strictly next16:05 UTC (Beijing00:05), including weekends.
Confirmed failures back off15–360 minutes from completion. Unfinished attempts
have no retry time: after90 seconds they remain unconfirmed across new parents.
Do not remove metadata to force recovery. The separate source child has50/55
second work/total budgets and retains its original handle on unknown exit.

`GET /api/v1/instruments/XSHG:510300/fund-cash-refresh` is a query-free,
15-field, RR/read-only status read. It never fetches sources, repairs state or
posts account cash. See the [contract and remaining work](../docs/fund-cash-refresh.md).

Owned PG checks require `LAICAI_FUND_CASH_REFRESH_PG=1` and
`LAICAI_E2E_DATABASE_ISOLATED=1`, with private
`LAICAI_FUND_CASH_SOURCE_TEST_ADMIN_URL` restricted to the existing logical
`laicai_test_fund_cash_source_admin` placeholder at127.0.0.1:15432. Each case
creates and normally migrates its own marked TEST database; default skips do
not read credentials or count as passes. These use synthetic source/clocks,
not a natural Worker, upstream or TCP/browser acceptance.

```powershell
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_fund_cash_refresh_pg.py
```

## Primary references

- [FastAPI static files](https://fastapi.tiangolo.com/tutorial/static-files/)
- [SQLAlchemy psycopg dialect](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#module-sqlalchemy.dialects.postgresql.psycopg)
- [Procrastinate quickstart](https://procrastinate.readthedocs.io/en/stable/quickstart.html)
- [Procrastinate Windows limitations](https://procrastinate.readthedocs.io/en/stable/howto/basics/windows.html)
- [Procrastinate external transaction connection](https://procrastinate.readthedocs.io/en/stable/howto/production/external_connection.html)
- [Pydantic settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/)
