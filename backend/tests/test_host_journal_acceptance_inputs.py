"""Pure input/kernel, command and closed dispatch seams; no resources are started."""

import ast
import json
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import host_journal_acceptance_inputs as h
import pytest
from sqlalchemy.engine import make_url

from laicai.market.models import Instrument
from laicai.research.backtest.engine import report_to_dict, run_backtest
from laicai.research.backtest.types import input_from_dict, input_to_dict
from laicai.research.backtests.models import BacktestRun

TOKEN = "a" * 32
RELEASE, RUN, DELIVERY = (f"00000000-0000-0000-0000-{n:012x}" for n in range(1, 4))
NOW = datetime(2026, 10, 27, 3, 4, 5, tzinfo=UTC)
ROOT = Path("D:/GitHub/laicai")
WORKSPACE = ROOT / ".local" / ("test-host-journal-normal-" + TOKEN) / "workspace"
BASE = Path("C:/runtime/python.exe")
DEPENDENCIES = ROOT / "backend/.venv/Lib/site-packages"
BUILT = ROOT / "artifacts/host-journal-dist-20261027"
SOURCE_NAMES = [
    "backend/pyproject.toml",
    "backend/uv.lock",
    "backend/alembic.ini",
    "backend/src/laicai/__init__.py",
    "backend/src/laicai/platform/local_backup_cli.py",
    "backend/migrations/env.py",
    "backend/migrations/versions/0050_sensitive_access.py",
    "frontend/package.json",
    "frontend/package-lock.json",
    "README.md",
    "backend/tests/host_journal_acceptance_inputs.py",
]


def identity():
    return {
        "database": "laicai_test_host_journal_" + TOKEN,
        "oid": 1234,
        "owner": "laicai",
        "owner_oid": 4567,
        "marker": "laicai-host-journal-normal-owner:" + TOKEN,
        "system_identifier": "18446744073709551615",
    }


def queue():
    return {
        "id": 17,
        "task_name": "research.backtest",
        "queue_name": "research",
        "status": "todo",
        "args": {"run_id": RUN, "attempt": 1, "token": DELIVERY},
        "scheduled_at": "2026-10-27T03:04:05+00:00",
        "attempts": 0,
        "worker_id": None,
    }


def prepared():
    return h.Prepared(
        TOKEN,
        json.dumps(identity()),
        RELEASE,
        "b" * 64,
        RUN,
        1,
        DELIVERY,
        "c" * 64,
        json.dumps(queue()),
        "d" * 64,
    )


def test_minimal_test_input_uses_original_registered_algorithm_and_kernel():
    spec = h.source_input(TOKEN, RELEASE, captured_at=NOW)
    assert input_from_dict(input_to_dict(spec)) == spec
    result = run_backtest(spec)
    assert result.status == "completed" and len(result.series) == 4
    assert len(result.strategy_account.orders) == len(result.benchmark_account.orders) == 1
    assert spec.strategy.algorithm_id == "dual-ma"
    assert spec.strategy.code_hash == h.CODE_HASH
    assert spec.instrument_id == "TEST:" + TOKEN.upper() and spec.data_mode == "fixture"
    assert spec.decision_delay_minutes == 30 and len(spec.bars) == 5
    assert spec.dividends == spec.splits == ()
    assert all(bar.captured_at == NOW for bar in spec.bars)
    assert "strategy_account" in report_to_dict(result)


@pytest.mark.parametrize(
    "token,release,captured",
    [
        ("A" * 32, RELEASE, NOW),
        (TOKEN, "fixture-release", NOW),
        (TOKEN, RELEASE, NOW.replace(tzinfo=None)),
        (TOKEN, RELEASE, datetime(2026, 10, 20, tzinfo=UTC)),
    ],
)
def test_source_input_rejects_nonowned_identity_or_preceding_capture(token, release, captured):
    with pytest.raises(ValueError):
        h.source_input(token, release, captured_at=captured)


@pytest.mark.parametrize(
    "key,value",
    [
        ("database", "laicai_daily"),
        ("owner", "other"),
        ("marker", "other"),
        ("oid", True),
        ("owner_oid", 2**32),
        ("system_identifier", "01"),
        ("system_identifier", str(2**64)),
        ("extra", "private"),
    ],
)
def test_identity_requires_exact_owned_six_fields(key, value):
    with pytest.raises(ValueError):
        h.identity_value({**identity(), key: value}, TOKEN)


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", True),
        ("task_name", "research.observe"),
        ("queue_name", "platform"),
        ("status", "succeeded"),
        ("args", {"run_id": RUN, "attempt": True, "token": DELIVERY}),
        ("args", {"run_id": RUN, "attempt": 1, "token": RELEASE}),
    ],
)
def test_queue_admission_binds_original_task_and_todo_state(field, value):
    with pytest.raises(ValueError):
        h.queue_value(
            json.dumps({**queue(), field: value}), run_id=RUN, attempt=1, delivery_token=DELIVERY
        )


def test_prepared_preserves_raw_pg_spelling_and_bigint_without_reencoding():
    value = queue()
    value["id"] = 2**63 - 1
    raw = json.dumps(value, indent=2)
    result = replace(prepared(), queue_json=raw)
    assert result.queue_json == raw
    assert h.queue_value(raw, run_id=RUN, attempt=1, delivery_token=DELIVERY)["id"] == 2**63 - 1
    assert result.evidence_kind == h.EVIDENCE_KIND
    assert result.identity == identity()


def test_queue_rejects_duplicate_fields_instead_of_admitting_last_value():
    raw = json.dumps(queue())[:-1] + ',"status":"todo"}'
    with pytest.raises(ValueError):
        h.queue_value(raw, run_id=RUN, attempt=1, delivery_token=DELIVERY)


def test_owned_venv_definitions_are_real_cfg_and_plain_source_first_pth():
    files = h.owned_venv_files(
        WORKSPACE, base_executable=BASE, dependencies=DEPENDENCIES, version="3.12.14"
    )
    assert set(files) == {
        "backend/.venv/pyvenv.cfg",
        "backend/.venv/Lib/site-packages/host_journal_owned.pth",
    }
    cfg = files["backend/.venv/pyvenv.cfg"].decode()
    assert (
        "include-system-site-packages = false\n" in cfg
        and "home = " + str(BASE.parent) + "\n" in cfg
    )
    lines = files["backend/.venv/Lib/site-packages/host_journal_owned.pth"].decode().splitlines()
    assert lines == [str(WORKSPACE / "backend/src"), str(DEPENDENCIES)]
    assert not any(line.startswith("import ") for line in lines)


@pytest.mark.parametrize(
    "workspace,deps,version",
    [
        (ROOT, DEPENDENCIES, "3.12.14"),
        (WORKSPACE, WORKSPACE / "deps", "3.12.14"),
        (WORKSPACE, DEPENDENCIES, "3.13.1"),
        (Path("relative"), DEPENDENCIES, "3.12.14"),
    ],
)
def test_venv_definition_refuses_daily_or_nested_dependencies(workspace, deps, version):
    with pytest.raises(ValueError):
        h.owned_venv_files(workspace, base_executable=BASE, dependencies=deps, version=version)


@pytest.mark.parametrize(
    "args",
    [
        ["init"],
        ["create", "--reason", "manual"],
        ["inspect", "--backup-id", TOKEN],
        ["restore", "--backup-id", TOKEN, "--new-empty"],
    ],
)
def test_normal_backup_cli_command_bootstraps_standard_site_in_owned_copy(args):
    command = h.cli_command(
        WORKSPACE,
        base_executable=BASE,
        dependencies=DEPENDENCIES,
        module="laicai.platform.local_backup_cli",
        arguments=args,
    )
    assert command[:6] == [str(BASE), "-I", "-S", "-X", "utf8", "-c"]
    assert command[6] == h.CLI_BOOTSTRAP
    assert command[7:11] == [
        str(WORKSPACE / "backend/.venv/Scripts/python.exe"),
        str(WORKSPACE / "backend/.venv/Lib/site-packages"),
        str(WORKSPACE / "backend/src"),
        str(DEPENDENCIES),
    ]
    assert command[-len(args) :] == args


@pytest.mark.parametrize("verb", ["plan", "install", "remove"])
def test_schedule_commands_keep_normal_explicit_plan_root(verb):
    args = [verb, "--plan-root", str(ROOT / ".local/private-schedule-plan")]
    command = h.cli_command(
        WORKSPACE,
        base_executable=BASE,
        dependencies=DEPENDENCIES,
        module="laicai.platform.backup_schedule_cli",
        arguments=args,
    )
    assert command[-3:] == args


def test_schedule_geometry_does_not_admit_a_future_configured_parser_default(monkeypatch):
    from laicai.platform import backup_schedule_cli

    plan = ROOT / ".local/private-schedule-plan"
    monkeypatch.setattr(
        backup_schedule_cli,
        "_arguments",
        lambda _: (
            "plan",
            plan,
            {"state": "configured", "root": str(ROOT / ".local/private-journal")},
        ),
    )
    with pytest.raises(ValueError):
        h.cli_command(
            WORKSPACE,
            base_executable=BASE,
            dependencies=DEPENDENCIES,
            module="laicai.platform.backup_schedule_cli",
            arguments=["plan", "--plan-root", str(plan)],
        )


def test_journal_init_uses_original_cli_and_exact_owned_sibling_root():
    args = ["init", "--root", str(WORKSPACE.parent / "journal")]
    command = h.cli_command(
        WORKSPACE,
        base_executable=BASE,
        dependencies=DEPENDENCIES,
        module="laicai.platform.host_journal_cli",
        arguments=args,
    )
    assert command[-4:] == ["laicai.platform.host_journal_cli", *args]
    for action, path in (("read", WORKSPACE.parent / "journal"), ("init", ROOT / "daily")):
        with pytest.raises(ValueError):
            h.cli_command(
                WORKSPACE,
                base_executable=BASE,
                dependencies=DEPENDENCIES,
                module="laicai.platform.host_journal_cli",
                arguments=[action, "--root", str(path)],
            )


@pytest.mark.parametrize(
    "module,args",
    [
        ("laicai.main", []),
        ("laicai.platform.local_backup_cli", ["restore", "--backup-id", TOKEN]),
        ("laicai.platform.backup_schedule_cli", ["run", "--plan-root", str(ROOT / ".local/p")]),
        (
            "laicai.platform.backup_schedule_cli",
            ["install", "--plan-root", str(WORKSPACE / "plan")],
        ),
    ],
)
def test_only_closed_finite_cli_actions_are_admitted(module, args):
    with pytest.raises(ValueError):
        h.cli_command(
            WORKSPACE,
            base_executable=BASE,
            dependencies=DEPENDENCIES,
            module=module,
            arguments=args,
        )


def test_bootstrap_uses_standard_site_and_never_writes_sys_path():
    tree = ast.parse(h.CLI_BOOTSTRAP)
    assert "site.main()" in h.CLI_BOOTSTRAP and "pyvenv.cfg" in h.CLI_BOOTSTRAP
    assert "sysconfig.get_path('purelib')" in h.CLI_BOOTSTRAP
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            assert all(not ast.unparse(target).startswith("sys.path") for target in targets)
        if isinstance(node, ast.Call):
            assert ast.unparse(node.func) not in {
                "sys.path.insert",
                "sys.path.append",
                "site.addsitedir",
            }


def test_release_copy_plan_selects_full_runtime_not_test_seed_and_never_daily_dist():
    plan = h.release_copy_plan(
        ROOT,
        WORKSPACE,
        BUILT,
        source_names=SOURCE_NAMES,
        asset_names=["index.html", "assets/app.js"],
    )
    assert (
        ROOT / "backend/tests/host_journal_acceptance_inputs.py",
        WORKSPACE / "backend/tests/host_journal_acceptance_inputs.py",
    ) not in plan
    assert (BUILT / "index.html", WORKSPACE / "frontend/dist/index.html") in plan
    assert all(destination.is_relative_to(WORKSPACE) for _, destination in plan)
    assert all(not destination.is_relative_to(ROOT / "frontend/dist") for _, destination in plan)
    assert len(plan) == len(SOURCE_NAMES) - 1 + 2


@pytest.mark.parametrize(
    "bad",
    ["../index.html", "C:foreign", "assets\\foreign", ".", "/absolute", "assets/../index.html"],
)
def test_copy_plan_rejects_escaping_member_names(bad):
    with pytest.raises(ValueError):
        h.release_copy_plan(
            ROOT, WORKSPACE, BUILT, source_names=SOURCE_NAMES, asset_names=["index.html", bad]
        )


def test_copy_plan_refuses_missing_current_migration_and_daily_build_root():
    for names, built in (
        (SOURCE_NAMES[:-4] + SOURCE_NAMES[-3:], BUILT),
        (SOURCE_NAMES, ROOT / "frontend/dist"),
    ):
        with pytest.raises(ValueError):
            h.release_copy_plan(
                ROOT, WORKSPACE, built, source_names=names, asset_names=["index.html"]
            )


def closed_seed(monkeypatch, *, mutate_queue=False):
    """An explicit wiring double, not production/PG or source-proof evidence."""
    trace, added = [], []
    url = make_url("postgresql+psycopg://laicai:unit@127.0.0.1:15432/" + identity()["database"])
    engine = SimpleNamespace(url=url)
    state = {"active": False, "delivered": False}
    original_queue = json.dumps(queue())
    run = SimpleNamespace(id=RUN, attempt=1, token=DELIVERY, status="queued", report_id=None)
    task = object()

    class Result:
        def __init__(self, value):
            self.value = value

        def one(self):
            return self.value

        def scalars(self):
            return self

        def all(self):
            return self.value

    class FakeSession:
        new = dirty = deleted = ()

        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        @contextmanager
        def begin(self):
            state["active"] = True
            try:
                yield
            finally:
                state["active"] = False

        def execute(self, statement):
            if statement is h.IDENTITY_SQL:
                return Result(tuple(identity()[key] for key in h.IDENTITY_KEYS))
            if statement is h.QUEUE_SQL:
                raw = (
                    original_queue
                    if not mutate_queue or not state["delivered"]
                    else json.dumps({**queue(), "status": "succeeded"})
                )
                return Result([raw])
            assert str(statement) == "SET TRANSACTION READ ONLY"

        def scalar(self, statement):
            return h.HEAD if "alembic_version" in str(statement) else 0

        def get(self, model, _identity):
            return run if model is BacktestRun else None

        def add(self, value):
            added.append(value)

        def flush(self):
            pass

    class Connection:
        def execution_options(self, **_kwargs):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def begin(self):
            return FakeSession().begin()

    @contextmanager
    def guard(candidate):
        assert candidate is engine
        yield

    def step(name, result):
        def call(*_args, **_kwargs):
            assert state["active"]
            trace.append(name)
            return result

        return call

    def execute(candidate, *ticket):
        assert candidate is engine and ticket == (RUN, 1, DELIVERY) and not state["active"]
        trace.append("manual-production-execute")
        run.status, run.report_id, state["delivered"] = "succeeded", "c" * 64, True

    monkeypatch.setattr(h, "pool_read_guard", guard)
    monkeypatch.setattr(h, "Session", FakeSession)
    engine.connect = lambda: Connection()
    monkeypatch.setattr(
        h,
        "create_task_app",
        lambda *_args, **_kwargs: SimpleNamespace(tasks={"research.backtest": task}),
    )
    monkeypatch.setattr(h.strategies, "create_draft", step("create-draft", {"id": "draft"}))
    monkeypatch.setattr(h.strategies, "validate_draft", step("validate-draft", {}))
    monkeypatch.setattr(h.strategies, "publish_draft", step("publish-draft", {"id": RELEASE}))
    monkeypatch.setattr(
        h.service, "register_dataset", step("register-dataset", SimpleNamespace(id="b" * 64))
    )
    monkeypatch.setattr(h.service, "create_run", step("real-queue-create-run", run))
    monkeypatch.setattr(h.jobs, "execute", execute)
    monkeypatch.setattr(
        h,
        "_export_report",
        lambda *_args: {
            "run_id": RUN,
            "release_id": RELEASE,
            "result": {"series": ["closed-wiring-only"]},
        },
    )
    settings = SimpleNamespace(
        **{gate: False for gate in h.GATES},
        require_database_url=lambda: str(url).replace("***", "unit"),
    )
    return engine, settings, trace, added, original_queue


def test_seed_dispatch_wiring_uses_service_calls_and_only_inserts_instrument_directly(monkeypatch):
    engine, settings, trace, added, original = closed_seed(monkeypatch)
    value = h.seed_report(engine, settings, token=TOKEN, identity=identity())
    assert trace == [
        "create-draft",
        "validate-draft",
        "publish-draft",
        "register-dataset",
        "real-queue-create-run",
        "manual-production-execute",
    ]
    assert len(added) == 1 and type(added[0]) is Instrument
    assert value.queue_json == original and value.report_id == "c" * 64
    assert value.evidence_kind == h.EVIDENCE_KIND


def test_seed_never_claims_manual_execution_changed_the_original_queue_status(monkeypatch):
    engine, settings, *_ = closed_seed(monkeypatch, mutate_queue=True)
    with pytest.raises(ValueError, match="^HOST_JOURNAL_ACCEPTANCE_INPUTS_UNCONFIRMED$"):
        h.seed_report(engine, settings, token=TOKEN, identity=identity())


def test_seed_fences_real_source_permissions_before_any_dispatch(monkeypatch):
    engine, settings, trace, *_ = closed_seed(monkeypatch)
    settings.stock_share_evidence_enabled = True
    with pytest.raises(ValueError):
        h.seed_report(engine, settings, token=TOKEN, identity=identity())
    assert trace == []
