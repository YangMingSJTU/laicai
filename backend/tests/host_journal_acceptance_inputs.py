"""Inert current50 acceptance inputs; only Root dispatches the explicit seed.

The report is TEST programmatic creation plus manual delivery of one real queued
job. No Worker delivery, HTTP creation or real financial input is claimed.
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path, PurePosixPath
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from laicai.execution import kernel
from laicai.market.models import Instrument
from laicai.platform.pool_read_guard import pool_read_guard
from laicai.platform.tasks import create_task_app
from laicai.research.backtest.engine import EXECUTION_CODE_HASH
from laicai.research.backtest.types import BacktestInput, Coverage, FrozenStrategy, HistoricalBar
from laicai.research.backtests import jobs, service
from laicai.research.backtests.models import BacktestRun
from laicai.research.backtests.routes import _export_report
from laicai.research.backtests.schemas import CreateBacktest
from laicai.research.strategies import service as strategies
from laicai.research.strategies.registry import CODE_HASH
from laicai.research.strategies.schemas import CreateDraft, RevisionCommand, StrategyConfig

HEAD = "0050_sensitive_access"
EVIDENCE_KIND = "test_programmatic_seed_one_queue_job_manual_delivery"
IDENTITY_KEYS = ("database", "oid", "owner", "owner_oid", "marker", "system_identifier")
IDENTITY_SQL = text(
    "SELECT current_database(),d.oid::bigint,pg_get_userbyid(d.datdba),d.datdba::bigint,"
    "shobj_description(d.oid,'pg_database'),(pg_control_system()).system_identifier::text "
    "FROM pg_database d WHERE d.datname=current_database()"
)
QUEUE_SQL = text("SELECT row_to_json(t)::text FROM procrastinate_jobs t ORDER BY id")
GATES = (
    "market_collection_enabled",
    "fund_distributions_enabled",
    "fund_profiles_enabled",
    "fund_cash_sources_enabled",
    "stock_profiles_enabled",
    "stock_daily_display_enabled",
    "stock_cash_evidence_enabled",
    "stock_share_evidence_enabled",
    "incident_monitor_enabled",
)
_TOKEN = re.compile(r"[0-9a-f]{32}\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")


def require(value):
    if not value:
        raise ValueError("HOST_JOURNAL_ACCEPTANCE_INPUTS_UNCONFIRMED")


def token_value(value):
    require(type(value) is str and _TOKEN.fullmatch(value) is not None)
    return value


def uuid_value(value):
    require(type(value) is str and str(UUID(value)) == value)
    return value


def identity_value(value, token):
    token_value(token)
    require(type(value) is dict and set(value) == set(IDENTITY_KEYS))
    require(value["database"] == "laicai_test_host_journal_" + token)
    require(value["owner"] == "laicai")
    require(value["marker"] == "laicai-host-journal-normal-owner:" + token)
    require(all(type(value[key]) is int and 0 < value[key] < 2**32 for key in ("oid", "owner_oid")))
    system = value["system_identifier"]
    require(type(system) is str and system.isascii() and system.isdecimal())
    require(str(int(system)) == system and 0 < int(system) < 2**64)
    return dict(value)


def verify_identity(session, expected):
    require(tuple(session.execute(IDENTITY_SQL).one()) == tuple(expected[k] for k in IDENTITY_KEYS))
    require(session.scalar(text("SELECT version_num FROM alembic_version")) == HEAD)


def source_input(token, release_id, *, captured_at):
    """Five fictional historic sessions, admitted by the unchanged input/kernel."""
    token_value(token)
    uuid_value(release_id)
    require(type(captured_at) is datetime and captured_at.utcoffset() == timedelta(0))
    sessions = tuple(
        kernel.Session(
            datetime(2026, 10, 19 + index, 9, tzinfo=UTC),
            datetime(2026, 10, 19 + index, 15, tzinfo=UTC),
        )
        for index in range(5)
    )
    start, end = (
        sessions[1].closes_at + timedelta(minutes=30),
        sessions[-1].closes_at + timedelta(minutes=30),
    )
    require(captured_at >= end)
    calendar = kernel.Calendar(
        sessions,
        sessions[0].opens_at - timedelta(days=1),
        end + timedelta(days=1),
        sessions[0].opens_at - timedelta(days=1),
    )
    evidence = service.digest({"kind": EVIDENCE_KIND, "token": token})
    coverage = Coverage(True, calendar.covers_from, calendar.covers_through, evidence)
    prices = tuple(Decimal(value) for value in ("10", "10", "11", "12", "12"))
    bars = tuple(
        HistoricalBar(
            session.opens_at,
            price,
            price + 1,
            price - 1,
            price,
            Decimal("1000000"),
            session.closes_at + timedelta(minutes=30),
            captured_at,
            service.digest({"kind": EVIDENCE_KIND, "token": token, "bar": index}),
            "tradable",
        )
        for index, (session, price) in enumerate(zip(sessions, prices, strict=True))
    )
    rules = kernel.Rules(
        "CNY",
        Decimal("100"),
        Decimal("0.01"),
        Decimal("0.001"),
        Decimal("0.001"),
        Decimal("0"),
        Decimal("0"),
        Decimal("0"),
        Decimal("0"),
        Decimal("0.01"),
        Decimal("0.1"),
        Decimal("0"),
    )
    strategy = FrozenStrategy(
        release_id,
        "dual-ma",
        (("fast_period", 1), ("slow_period", 2)),
        CODE_HASH,
        Decimal("1"),
        Decimal("0"),
        2,
    )
    return BacktestInput(
        "fixture-host-journal",
        evidence,
        EXECUTION_CODE_HASH,
        "fixture",
        "TEST:" + token.upper(),
        "CNY",
        start,
        end,
        Decimal("100000"),
        Decimal("100000"),
        strategy,
        calendar,
        bars,
        rules,
        coverage,
        coverage,
        (),
        (),
        "strict",
        30,
    )


def queue_value(raw, *, run_id, attempt, delivery_token):
    """Preserve raw PG row spelling; admit the task binding on a semantic copy."""
    require(type(raw) is str and 0 < len(raw.encode("utf-8")) <= 65536)

    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result)
            result[key] = value
        return result

    def invalid(_value):
        require(False)

    value = json.loads(raw, parse_float=Decimal, parse_constant=invalid, object_pairs_hook=unique)
    require(type(value) is dict and type(value.get("id")) is int and value["id"] > 0)
    require(value.get("task_name") == "research.backtest" and value.get("queue_name") == "research")
    require(value.get("status") == "todo")
    require(type(attempt) is int and attempt == 1)
    require(
        type(value.get("args")) is dict and set(value["args"]) == {"run_id", "attempt", "token"}
    )
    args = value["args"]
    require(type(args["attempt"]) is int and args["attempt"] == attempt)
    require(args["run_id"] == uuid_value(run_id) and args["token"] == uuid_value(delivery_token))
    return value


@dataclass(frozen=True)
class Prepared:
    token: str
    identity_json: str
    release_id: str
    dataset_id: str
    run_id: str
    attempt: int
    delivery_token: str
    report_id: str
    queue_json: str
    public_sha256: str
    evidence_kind: str = EVIDENCE_KIND

    def __post_init__(self):
        identity_value(json.loads(self.identity_json), self.token)
        for value in (self.release_id, self.run_id, self.delivery_token):
            uuid_value(value)
        for value in (self.dataset_id, self.report_id, self.public_sha256):
            require(type(value) is str and _HASH.fullmatch(value) is not None)
        require(self.evidence_kind == EVIDENCE_KIND)
        queue_value(
            self.queue_json,
            run_id=self.run_id,
            attempt=self.attempt,
            delivery_token=self.delivery_token,
        )

    @property
    def identity(self):
        return identity_value(json.loads(self.identity_json), self.token)


def seed_report(engine, settings, *, token, identity):
    """Explicit Root-dispatched writes, then original jobs.execute; no Worker."""
    expected = identity_value(identity, token)
    require(all(getattr(settings, gate) is False for gate in GATES))
    require(engine.url == make_url(settings.require_database_url()) and not engine.url.query)
    require(
        (
            engine.url.drivername,
            engine.url.host,
            engine.url.port,
            engine.url.username,
            engine.url.database,
        )
        == ("postgresql+psycopg", "127.0.0.1", 15432, expected["owner"], expected["database"])
    )
    task_app = create_task_app(settings, synchronous=True)
    task = task_app.tasks["research.backtest"]
    with pool_read_guard(engine), Session(engine) as session, session.begin():
        verify_identity(session, expected)
        require(session.scalar(text("SELECT count(*) FROM procrastinate_jobs")) == 0)
        instrument_id = "TEST:" + token.upper()
        require(session.get(Instrument, instrument_id) is None)
        session.add(
            Instrument(
                id=instrument_id,
                symbol=token.upper(),
                venue="TEST",
                name="TEST host journal seed",
                asset_type="etf",
                currency="CNY",
                timezone="UTC",
                verification_status="fixture",
                capabilities={},
            )
        )
        session.flush()
        config = StrategyConfig.model_validate(
            {
                **strategies.templates()[0]["default_config"],
                "name": "TEST host journal " + token[:12],
                "instrument_ids": [instrument_id],
                "parameters": {"fast_period": 1, "slow_period": 2},
                "minimum_history": 2,
                "risk": {"max_position_weight": "1", "min_cash_weight": "0"},
            }
        )

        def key(name):
            return "host-journal-" + token + "-" + name

        draft = strategies.create_draft(
            session, CreateDraft(config=config, idempotency_key=key("create"))
        )
        strategies.validate_draft(
            session,
            draft["id"],
            RevisionCommand(expected_revision=1, idempotency_key=key("validate")),
        )
        release = strategies.publish_draft(
            session,
            draft["id"],
            RevisionCommand(expected_revision=1, idempotency_key=key("publish")),
        )
        spec = source_input(token, release["id"], captured_at=datetime.now(UTC))
        dataset = service.register_dataset(
            session,
            spec,
            label="TEST host journal synthetic report",
            evidence={"kind": EVIDENCE_KIND, "token": token},
        )
        run = service.create_run(
            session,
            CreateBacktest(
                release_id=release["id"], dataset_id=dataset.id, idempotency_key=key("run")
            ),
            task,
        )
        run_id, attempt, delivery_token, dataset_id = run.id, run.attempt, run.token, dataset.id
        queue = session.execute(QUEUE_SQL).scalars().all()
        require(len(queue) == 1)
        queue_value(queue[0], run_id=run_id, attempt=attempt, delivery_token=delivery_token)
        queued_original = queue[0]
    with pool_read_guard(engine):
        jobs.execute(engine, run_id, attempt, delivery_token)
    with (
        pool_read_guard(engine),
        engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection,
    ):
        with connection.begin(), Session(connection, autoflush=False) as session:
            session.execute(text("SET TRANSACTION READ ONLY"))
            verify_identity(session, expected)
            require(session.execute(QUEUE_SQL).scalars().all() == [queued_original])
            run = session.get(BacktestRun, run_id)
            require(run.status == "succeeded" and run.report_id is not None)
            public = _export_report(session, run.report_id)
            require(public["run_id"] == run_id and public["release_id"] == release["id"])
            require(
                public["result"]["series"]
                and not session.new
                and not session.dirty
                and not session.deleted
            )
            report_id, public_sha = run.report_id, service.digest(public)
    return Prepared(
        token,
        json.dumps(expected, sort_keys=True),
        release["id"],
        dataset_id,
        run_id,
        attempt,
        delivery_token,
        report_id,
        queued_original,
        public_sha,
    )


def _absolute(value):
    require(isinstance(value, Path) and value.is_absolute() and ".." not in value.parts)
    require(not any(char in str(value) for char in "\r\n\0"))
    return value


def _workspace(value):
    _absolute(value)
    require(value.name == "workspace" and value.parent.parent.name == ".local")
    require(re.fullmatch(r"test-host-journal-normal-[0-9a-f]{32}", value.parent.name))
    return value


def owned_venv_files(workspace, *, base_executable, dependencies, version):
    """Return create-new file definitions; Root copies a sealed venv launcher."""
    for path in (workspace, base_executable, dependencies):
        _absolute(path)
    _workspace(workspace)
    require(type(version) is str and re.fullmatch(r"3\.12\.[0-9]+", version))
    require(
        not dependencies.is_relative_to(workspace) and not workspace.is_relative_to(dependencies)
    )
    return {
        "backend/.venv/pyvenv.cfg": (
            f"home = {base_executable.parent}\nimplementation = CPython\nversion_info = {version}\n"
            "include-system-site-packages = false\nprompt = laicai-host-journal-owned\n"
        ).encode(),
        "backend/.venv/Lib/site-packages/host_journal_owned.pth": (
            str(workspace / "backend/src") + "\n" + str(dependencies) + "\n"
        ).encode("utf-8"),
    }


CLI_BOOTSTRAP = r"""import contextlib,os,runpy,sys
from pathlib import Path
def require(value):
    if not value: raise ValueError
try:
    executable,packages,source,dependencies,module,*arguments=sys.argv[1:]
    executable,packages,source,dependencies=map(Path,(executable,packages,source,dependencies))
    paths=(executable,packages,source,dependencies)
    require(all(p.is_absolute() and '..' not in p.parts for p in paths))
    require(module in {'laicai.platform.local_backup_cli','laicai.platform.backup_schedule_cli',
                       'laicai.platform.host_journal_cli'})
    require(executable.is_file())
    require(packages==executable.parent.parent/'Lib/site-packages')
    require(source==executable.parent.parent.parent/'src')
    version='.'.join(map(str,sys.version_info[:3]))
    expected_cfg=(f'home = {Path(sys._base_executable).parent}\nimplementation = CPython\n'
        f'version_info = {version}\ninclude-system-site-packages = false\n'
        'prompt = laicai-host-journal-owned\n').encode()
    require((executable.parent.parent/'pyvenv.cfg').read_bytes()==expected_cfg)
    require(sorted(p.name for p in packages.glob('*.pth'))==['host_journal_owned.pth'])
    require((packages/'host_journal_owned.pth').read_bytes()==(str(source)+'\n'+str(dependencies)+'\n').encode())
    custom=('sitecustomize.py','sitecustomize.pyc','sitecustomize',
            'usercustomize.py','usercustomize.pyc','usercustomize')
    for directory in (packages,source,dependencies):
        require(not any((directory/name).exists() for name in custom))
    sys.executable=str(executable)
    with open(os.devnull,'w',encoding='utf-8') as quiet:
        with contextlib.redirect_stdout(quiet),contextlib.redirect_stderr(quiet):
            import site
            site.main()
            import sysconfig,pydantic,sqlalchemy,psycopg,laicai
            require(Path(sys.prefix).resolve()==Path(sys.exec_prefix).resolve()==executable.parent.parent.resolve())
            require(Path(sysconfig.get_path('purelib')).resolve()==packages.resolve())
            require(Path(laicai.__file__).resolve()==(source/'laicai/__init__.py').resolve())
            require([Path(p).resolve() for p in laicai.__path__]==[(source/'laicai').resolve()])
            require(sys.path.index(str(source))<sys.path.index(str(dependencies)))
            require(all(Path(m.__file__).resolve().is_relative_to(dependencies.resolve())
                        for m in (pydantic,sqlalchemy,psycopg)))
    sys.argv[:]=[module,*arguments]
except BaseException:
    sys.stderr.write('HOST_JOURNAL_BOOTSTRAP_UNCONFIRMED\n')
    raise SystemExit(3) from None
try:
    runpy.run_module(module,run_name='__main__')
finally:
    if any(name=='laicai' or name.startswith('laicai.') for name in sys.modules):
        for name,loaded in tuple(sys.modules.items()):
            if name=='laicai' or name.startswith('laicai.'):
                if not Path(loaded.__file__).resolve().is_relative_to((source/'laicai').resolve()):
                    sys.stderr.write('HOST_JOURNAL_BOOTSTRAP_UNCONFIRMED\n')
                    raise SystemExit(3) from None
"""


def cli_command(workspace, *, base_executable, dependencies, module, arguments):
    for path in (workspace, base_executable, dependencies):
        _absolute(path)
    _workspace(workspace)
    require(type(arguments) in (tuple, list) and all(type(arg) is str for arg in arguments))
    if module == "laicai.platform.local_backup_cli":
        from laicai.platform.local_backup_cli import _arguments

        command, _ = _arguments(list(arguments))
        require(command in {"initialize", "create", "inspect", "restore"})
    elif module == "laicai.platform.backup_schedule_cli":
        from laicai.platform.backup_schedule_cli import _arguments

        command, root, binding = _arguments(list(arguments))
        require(
            command in {"plan", "install", "remove"}
            and binding == {"state": "disabled", "root": None}
            and not root.is_relative_to(workspace)
        )
    elif module == "laicai.platform.host_journal_cli":
        from laicai.platform.host_journal_cli import arguments as parse_arguments

        command, root = parse_arguments(list(arguments))
        require(command == "init" and root == workspace.parent / "journal")
    else:
        require(False)
    return [
        str(base_executable),
        "-I",
        "-S",
        "-X",
        "utf8",
        "-c",
        CLI_BOOTSTRAP,
        str(workspace / "backend/.venv/Scripts/python.exe"),
        str(workspace / "backend/.venv/Lib/site-packages"),
        str(workspace / "backend/src"),
        str(dependencies),
        module,
        *arguments,
    ]


def release_copy_plan(source_root, workspace, built_root, *, source_names, asset_names):
    """Pure copy mapping from Root's complete seals; never create/copy/delete here."""
    for path in (source_root, workspace, built_root):
        _absolute(path)
    _workspace(workspace)
    require(workspace.parent.parent.parent == source_root)
    require(built_root != source_root / "frontend/dist")

    def names(values):
        require(type(values) in (list, tuple) and all(type(value) is str for value in values))
        require(len(values) == len(set(values)))
        for value in values:
            path = PurePosixPath(value)
            require(not path.is_absolute() and ".." not in path.parts and "\\" not in value)
            require(value != "." and ":" not in value)
            require(path.as_posix() == value and not any(char in value for char in "\r\n\0"))
        return values

    names(source_names)
    names(asset_names)
    required = {
        "backend/pyproject.toml",
        "backend/uv.lock",
        "backend/alembic.ini",
        "backend/src/laicai/__init__.py",
        "backend/migrations/env.py",
        "backend/migrations/versions/0050_sensitive_access.py",
        "frontend/package.json",
        "frontend/package-lock.json",
    }
    require(required <= set(source_names) and "index.html" in asset_names)
    extra = {"Dockerfile", "compose.yaml", ".env.example", "README.md"}
    selected = [
        name
        for name in source_names
        if name in required | extra
        or (
            name.endswith(".py") and name.startswith(("backend/src/laicai/", "backend/migrations/"))
        )
    ]
    result = [(source_root / name, workspace / name) for name in sorted(selected)]
    result += [
        (built_root / name, workspace / "frontend/dist" / name) for name in sorted(asset_names)
    ]
    require(len({destination for _, destination in result}) == len(result))
    return tuple(result)
