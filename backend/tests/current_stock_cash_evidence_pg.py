"""New-owned0045 issuer originals -> normal CLI/TCP/dist acceptance.

Importing does no IO. Every ambiguous source, commit, process or cleanup outcome
retains the owned database. This is display evidence, not economic coverage.
"""

import base64
import hashlib
import http.client
import logging
import os
import socket
import subprocess
import sys
import sysconfig
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import current_api_monitor_browser as generic_browser
import current_api_monitor_process as files
import current_incident_pagination_service as pagination
import current_incident_timeline_pg as identity_support
import current_worker_partial_process as native
import current_worker_restore_checks as catalog
from process_database_support import RedactedEnvironment
from pydantic import SecretStr
from sqlalchemy import event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from laicai.market import stock_cash_evidence_store as storage
from laicai.market.stock_cash_evidence_contract import (
    INSTRUMENT_ID,
    StockCashEvidenceRead,
    database_stamp,
    public_evidence,
    received_ticks,
    validate_frozen,
)
from laicai.market.stock_cash_evidence_models import (
    StockCashEvidenceReceipt,
    StockCashEvidenceSnapshot,
)
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine

ROOT = Path(__file__).resolve().parents[2]
HEAD = "0046_forward_simulation"
CONTRACT = "stock-cash-evidence-pg-tcp/v1"
FLAGS = ("LAICAI_STOCK_CASH_EVIDENCE_CHAIN_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN = "LAICAI_STOCK_CASH_EVIDENCE_CHAIN_TEST_ADMIN_URL"
DEADLINE_ENV = "LAICAI_STOCK_CASH_EVIDENCE_CHAIN_DEADLINE"
UNKNOWN = "STOCK_CASH_EVIDENCE_CHAIN_OUTCOME_UNCONFIRMED"
MAX_SECONDS, CLI_SECONDS, BROWSER_SECONDS = 220, 75, 100
MAX_JSON, MAX_BODY, MAX_LOG = 12 * 1024 * 1024, 4 * 1024 * 1024, 1024 * 1024
ORIGIN, PORT = "http://127.0.0.1:8044", 8044
ENDPOINT = "/api/v1/instruments/XSHG:600519/stock-cash-evidence"
PAGE_URL = (
    ORIGIN
    + "/?page=market&market_experiment_scope=real"
    + "&market_experiment_instrument=XSHG%3A600519#stock-distributions"
)
GATES = identity_support.GATES
EXTRA_GATES = ("stock_cash_evidence_enabled",)
TABLES = frozenset({"stock_cash_evidence_snapshots", "stock_cash_evidence_receipts"})


class Rejected(ValueError):
    code = "STOCK_CASH_EVIDENCE_CHAIN_INVALID"


class Unconfirmed(Rejected):
    code = UNKNOWN

    def __init__(self, *_args):
        self.code = UNKNOWN
        super().__init__(self.code)


def require(condition):
    if not condition:
        raise Rejected(Rejected.code)


def now():
    return datetime.now(UTC).isoformat()


def case_deadline():
    remaining = (received_ticks(os.environ.get(DEADLINE_ENV)) - received_ticks(now())) / 10_000_000
    require(0 < remaining <= MAX_SECONDS)
    return time.monotonic() + remaining


def save(output, leaf, value):
    return files.write_new(Path(output) / leaf, value, cap=MAX_JSON)


def raw(path, cap=MAX_JSON, *, empty=False):
    path = files.local_path(path)
    if empty and path.is_file() and path.stat().st_size == 0:
        return b""
    return files.read_bounded(path, cap)


def document(output, name, cap=MAX_JSON):
    return files.strict_json(raw(Path(output) / name, cap))


def save_raw(output, leaf, value, cap=MAX_BODY):
    require(type(value) is bytes and 0 < len(value) <= cap)
    path = files.local_path(Path(output) / leaf)
    with path.open("xb") as stream:
        require(stream.write(value) == len(value))
        stream.flush()
        os.fsync(stream.fileno())
    return {"file": leaf, "sha256": hashlib.sha256(value).hexdigest(), "bytes": len(value)}


def settings():
    require(all(os.environ.get(flag) == "1" for flag in FLAGS))
    require(not any(key.upper().startswith("PG") for key in os.environ))
    url = make_url(os.environ.get(ADMIN, ""))
    require(
        url.drivername == "postgresql+psycopg"
        and (url.host, url.port, url.username, url.database)
        == ("127.0.0.1", 15432, "laicai", "laicai_test_stock_cash_evidence_chain_admin")
        and bool(url.password)
        and not url.query
    )
    return Settings(
        database_url=SecretStr(os.environ[ADMIN]),
        static_dir=None,
        auth_enabled=False,
        **dict.fromkeys((*GATES, *EXTRA_GATES), False),
    )


def identity(engine, expected=None):
    return identity_support.identity(engine, expected)


def snapshot(engine):
    value = catalog.snapshot(engine)
    guards = value["protection_and_sequences"]
    require(
        (
            guards["schema_revision"],
            guards["table_count"],
            guards["triggers"]["count"],
            guards["sequences"]["count"],
        )
        == (HEAD, 69, 106, 13)
    )
    return {"catalog": value, "sequence_runtime": pagination.sequence_runtime(engine, value)}


def source_delta(before, after):
    require(before["sequence_runtime"] == after["sequence_runtime"])
    a, b = before["catalog"], after["catalog"]
    require(a["protection_and_sequences"] == b["protection_and_sequences"])
    require(set(a["logical"]) == set(b["logical"]))
    for table, value in a["logical"].items():
        if table in TABLES:
            require(value["count"] == 0 and b["logical"][table]["count"] == 1)
        else:
            require(value == b["logical"][table])


def validate_snapshot(value):
    sys.path.insert(0, str(ROOT / "scripts"))
    import accept_current_worker_partial_backup_pg as boundaries

    require(type(value) is dict and set(value) == {"catalog", "sequence_runtime"})
    current = boundaries._catalog(value["catalog"])
    names = {item["name"] for item in current["protection_and_sequences"]["sequences"]["items"]}
    require(
        len(names) == 13
        and type(value["sequence_runtime"]) is dict
        and set(value["sequence_runtime"]) == names
    )
    require(
        all(
            type(state) is list
            and len(state) == 2
            and type(state[0]) is int
            and type(state[1]) is bool
            for state in value["sequence_runtime"].values()
        )
    )
    for name, item in current["logical"].items():
        if name != "schema":
            require(
                type(item) is dict
                and set(item) == {"count", "sha256"}
                and type(item["count"]) is int
                and item["count"] >= 0
                and files.is_hash(item["sha256"])
            )


def cli_environment(configuration):
    require(
        all(getattr(configuration, gate) is False for gate in (*GATES, *EXTRA_GATES))
        and configuration.auth_enabled is False
    )
    url = configuration.require_database_url()
    parsed = make_url(url)
    require(
        (parsed.drivername, parsed.host, parsed.port, parsed.username)
        == ("postgresql+psycopg", "127.0.0.1", 15432, "laicai")
        and bool(parsed.password)
        and not parsed.query
        and parsed.database.startswith("laicai_test_process_")
    )
    allowed = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE"}
    result = RedactedEnvironment({k: v for k, v in os.environ.items() if k.upper() in allowed})
    result.update({"LAICAI_" + gate.upper(): "0" for gate in (*GATES, *EXTRA_GATES)})
    result.update(
        LAICAI_DATABASE_URL=url,
        LAICAI_AUTH_ENABLED="0",
        LAICAI_STOCK_CASH_EVIDENCE_ENABLED="1",
        LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED="0",
        LAICAI_DB_CONNECT_TIMEOUT="5",
        PYTHONUNBUFFERED="1",
        PYTHONIOENCODING="utf-8",
        PYTHONDONTWRITEBYTECODE="1",
    )
    return result


CLI_BOOTSTRAP = """import contextlib,os,runpy,sys
from pathlib import Path
venv_executable,packages,source=sys.argv[1:4]
# The original OS process is the base native runtime. Standard site.venv reads
# this real executable's pyvenv.cfg, as it does for normal Windows venv startup.
sys.executable=venv_executable
with open(os.devnull,'w',encoding='utf-8') as quiet:
    with contextlib.redirect_stdout(quiet),contextlib.redirect_stderr(quiet):
        import site
        site.main()
        import sysconfig,pydantic,laicai
        if (Path(sys.prefix).resolve()!=Path(venv_executable).parent.parent.resolve()
            or Path(sysconfig.get_path('purelib')).resolve()!=Path(packages).resolve()
            or not Path(pydantic.__file__).resolve().is_relative_to(Path(packages).resolve())
            or not Path(laicai.__file__).resolve().is_relative_to(Path(source).resolve())):
            raise ValueError('STOCK_CASH_EVIDENCE_CLI_ENVIRONMENT_INVALID')
sys.argv[:]=['laicai.market.stock_cash_evidence_cli','collect','--display-only']
runpy.run_module('laicai.market.stock_cash_evidence_cli',run_name='__main__')
"""


def cli_command():
    base, packages = Path(sys._base_executable).resolve(), Path(sysconfig.get_path("purelib"))
    executable = ROOT / "backend/.venv/Scripts/python.exe"
    require(
        sys.platform == "win32"
        and Path(sys.prefix).resolve() == (ROOT / "backend/.venv").resolve()
        and base.is_file()
        and executable.is_file()
        and packages.resolve() == (ROOT / "backend/.venv/Lib/site-packages").resolve()
    )
    return [
        str(base),
        "-I",
        "-S",
        "-X",
        "utf8",
        "-c",
        CLI_BOOTSTRAP,
        str(executable),
        str(packages),
        str(ROOT / "backend/src"),
    ]


def validate_cli(value):
    require(
        type(value) is dict
        and set(value)
        == {"status", "snapshot_id", "receipt_id", "snapshot_created", "receipt_created"}
        and value["status"] == "stored_evidence"
        and all(files.is_hash(value[key]) for key in ("snapshot_id", "receipt_id"))
        and value["snapshot_created"] is True
        and value["receipt_created"] is True
    )
    return value


def run_cli(configuration, output, deadline, receipt):
    proof = {"started_at": now(), "exit_code": None, "exit_confirmed": False}
    receipt["cli"] = proof
    try:
        cap = min(CLI_SECONDS, deadline - time.monotonic() - 110)
        # Never launch a normal 55-second collector into a known shorter hold.
        require(cap >= 60)
        with (
            (output / "cli.stdout").open("xb") as stdout,
            (output / "cli.stderr").open("xb") as stderr,
        ):
            child = subprocess.Popen(
                cli_command(),
                cwd=ROOT,
                env=cli_environment(configuration),
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                creationflags=subprocess.CREATE_NO_WINDOW,
                close_fds=True,
            )
            proof.update(pid=child.pid, process_identity=native._birth(child))
            code = child.wait(timeout=cap)
            require(native._birth(child) == proof["process_identity"])
            proof.update(exit_code=code, exit_confirmed=True, finished_at=now())
        stdout, stderr = (
            raw(output / "cli.stdout", MAX_LOG),
            raw(output / "cli.stderr", MAX_LOG, empty=True),
        )
        proof.update(
            stdout={"bytes": len(stdout), "sha256": hashlib.sha256(stdout).hexdigest()},
            stderr={"bytes": len(stderr), "sha256": hashlib.sha256(stderr).hexdigest()},
        )
        require(code == 0)
        result = validate_cli(files.strict_json(stdout))
        proof["result"] = result
        save(output, "cli.json", proof)
        return result
    except BaseException as error:
        save(output, "cli-unknown.json", proof)
        raise Unconfirmed(UNKNOWN) from error


def _row(row):
    return {
        column.name: database_stamp(getattr(row, column.name))
        if column.name == "recorded_at"
        else getattr(row, column.name)
        for column in row.__table__.columns
    }


def capture_originals(engine, output, result):
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin(), Session(connection, autoflush=False) as session:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            loaded = storage.load_evidence(session, INSTRUMENT_ID)
            require(loaded is not None)
            require(list(session.scalars(select(StockCashEvidenceSnapshot))) == [loaded.snapshot])
            require(list(session.scalars(select(StockCashEvidenceReceipt))) == [loaded.receipt])
            require(
                (loaded.snapshot.id, loaded.receipt.id)
                == (result["snapshot_id"], result["receipt_id"])
            )
            value = {
                "snapshot": _row(loaded.snapshot),
                "receipt": _row(loaded.receipt),
                "batch": loaded.batch.model_dump(mode="json"),
            }
    save(output, "private-evidence.json", value)
    (output / "documents").mkdir()
    documents = []
    for doc in loaded.batch.bundle.documents:
        pdf = base64.b64decode(doc.raw_pdf_base64, validate=True)
        pdf_proof = save_raw(output, "documents/" + doc.kind + ".pdf", pdf)
        text_proof = save_raw(
            output,
            "documents/" + doc.kind + ".txt",
            "\n".join(f"--- PAGE {page.number} ---\n{page.text}" for page in doc.pages).encode(),
        )
        metadata = doc.model_dump(mode="json", exclude={"raw_pdf_base64"})
        save(output, "documents/" + doc.kind + ".json", metadata)
        documents.append({"kind": doc.kind, "pdf": pdf_proof, "text": text_proof})
    return documents


def validate_originals(output, result):
    value = document(output, "private-evidence.json")
    require(type(value) is dict and set(value) == {"snapshot", "receipt", "batch"})
    batch = validate_frozen(value["batch"])
    rows = []
    for key, model in (
        ("snapshot", StockCashEvidenceSnapshot),
        ("receipt", StockCashEvidenceReceipt),
    ):
        row = value[key]
        require(
            type(row) is dict and set(row) == {column.name for column in model.__table__.columns}
        )
        fields = dict(row)
        fields["recorded_at"] = datetime.fromisoformat(row["recorded_at"])
        rows.append(SimpleNamespace(**fields))
    snapshot_row, receipt_row = rows
    saved = {
        (StockCashEvidenceSnapshot, snapshot_row.id): snapshot_row,
        (StockCashEvidenceReceipt, receipt_row.id): receipt_row,
    }
    session = SimpleNamespace(get=lambda model, key: saved.get((model, key)))
    storage._triplet(session, receipt_row, now=receipt_row.recorded_at)
    require(
        batch.model_dump(mode="json") == receipt_row.payload == snapshot_row.payload
        and (snapshot_row.id, receipt_row.id) == (result["snapshot_id"], result["receipt_id"])
        and receipt_row.ordinal == 1
    )
    for doc in batch.bundle.documents:
        require(
            raw(output / ("documents/" + doc.kind + ".pdf"), MAX_BODY)
            == base64.b64decode(doc.raw_pdf_base64, validate=True)
        )
        require(
            raw(output / ("documents/" + doc.kind + ".txt"))
            == "\n".join(f"--- PAGE {page.number} ---\n{page.text}" for page in doc.pages).encode()
        )
        require(
            document(output, "documents/" + doc.kind + ".json")
            == doc.model_dump(mode="json", exclude={"raw_pdf_base64"})
        )
    return batch, receipt_row


def original_manifest(batch):
    result = []
    for doc in batch.bundle.documents:
        pdf = base64.b64decode(doc.raw_pdf_base64, validate=True)
        selected = "\n".join(
            f"--- PAGE {page.number} ---\n{page.text}" for page in doc.pages
        ).encode()
        result.append(
            {
                "kind": doc.kind,
                "pdf": {
                    "file": "documents/" + doc.kind + ".pdf",
                    "sha256": hashlib.sha256(pdf).hexdigest(),
                    "bytes": len(pdf),
                },
                "text": {
                    "file": "documents/" + doc.kind + ".txt",
                    "sha256": hashlib.sha256(selected).hexdigest(),
                    "bytes": len(selected),
                },
            }
        )
    return result


def http_get(output, deadline):
    started = now()
    connection = http.client.HTTPConnection(
        "127.0.0.1", PORT, timeout=min(5, max(0.1, deadline - time.monotonic()))
    )
    try:
        connection.request("GET", ENDPOINT, headers={"Cache-Control": "no-cache"})
        response = connection.getresponse()
        body = response.read(MAX_BODY + 1)
        proof = {
            "method": "GET",
            "url": ORIGIN + ENDPOINT,
            "status": response.status,
            "headers": [list(item) for item in response.getheaders()],
            "started_at": started,
            "finished_at": now(),
            **save_raw(output, "http-body.json", body),
        }
        save(output, "http.json", proof)
    finally:
        connection.close()
    require(proof["status"] == 200)
    return validate_http(output, proof)


def validate_http(output, proof):
    require(
        type(proof) is dict
        and set(proof)
        == {
            "method",
            "url",
            "status",
            "headers",
            "started_at",
            "finished_at",
            "file",
            "sha256",
            "bytes",
        }
    )
    body = raw(output / "http-body.json", MAX_BODY)
    require(
        proof["method"] == "GET"
        and proof["url"] == ORIGIN + ENDPOINT
        and proof["status"] == 200
        and proof["file"] == "http-body.json"
        and proof["sha256"] == hashlib.sha256(body).hexdigest()
        and proof["bytes"] == len(body)
    )
    require(
        type(proof["headers"]) is list
        and all(
            type(item) is list and len(item) == 2 and all(type(s) is str for s in item)
            for item in proof["headers"]
        )
    )
    headers = {key.lower(): value for key, value in proof["headers"]}
    require(
        headers.get("cache-control") == "no-store"
        and headers.get("content-type", "").startswith("application/json")
    )
    value = files.strict_json(body)
    require(
        StockCashEvidenceRead.model_validate(value).model_dump(mode="json") == value
        and value["state"] == "stored"
    )
    require(
        received_ticks(proof["started_at"])
        <= received_ticks(value["checked_at"])
        <= received_ticks(proof["finished_at"])
    )
    return value


def empty_port():
    sys.path.insert(0, str(ROOT / "scripts"))
    import accept_current_worker_partial_backup_pg as boundaries

    require(
        all(
            PORT not in boundaries._tcp_rows(family) for family in (socket.AF_INET, socket.AF_INET6)
        )
    )


class _Witness(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.failed = False

    def emit(self, _record):
        self.failed = True


@contextmanager
def owned_api(configuration, output, deadline, receipt):
    import uvicorn

    from laicai.main import create_app

    require(
        all(getattr(configuration, key) is False for key in (*GATES, *EXTRA_GATES))
        and configuration.auth_enabled is False
    )
    empty_port()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server = thread = application = logger = witness = None
    failures, primary, cleanup, checked_out = [], None, [], set()
    proof = {
        "normal_create_app": True,
        "same_process_thread": True,
        "port": PORT,
        "thread_exit_confirmed": False,
        "socket_closed": False,
        "lifespan_shutdown_confirmed": False,
        "engine_dispose_confirmed": False,
        "sessions_returned": False,
    }
    receipt["api"] = proof

    def checkout(_connection, record, _proxy):
        checked_out.add(id(record))

    def checkin(_connection, record):
        checked_out.discard(id(record))

    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", PORT))
        application = create_app(configuration)
        server = uvicorn.Server(
            uvicorn.Config(
                application,
                host="127.0.0.1",
                port=PORT,
                lifespan="on",
                access_log=False,
                log_config=None,
                timeout_graceful_shutdown=5,
            )
        )

        def serve():
            try:
                server.run(sockets=[sock])
            except BaseException as error:
                failures.append(error)

        thread = threading.Thread(target=serve, name="owned-stock-cash-evidence-api", daemon=True)
        thread.start()
        bound = min(deadline - 15, time.monotonic() + 15)
        while not server.started:
            require(thread.is_alive() and not failures and time.monotonic() < bound)
            time.sleep(0.01)
        engine = application.state.engine
        witness = _Witness()
        logger = getattr(engine.pool.logger, "logger", engine.pool.logger)
        require(isinstance(logger, logging.Logger))
        logger.addHandler(witness)
        event.listen(engine, "checkout", checkout)
        event.listen(engine, "checkin", checkin)
        proof["started_at"] = now()
        yield
    except BaseException as error:
        primary = error
    finally:
        if server is not None:
            server.should_exit = True
        if thread is not None:
            thread.join(max(0, min(10, deadline - time.monotonic())))
            try:
                require(
                    not thread.is_alive()
                    and not failures
                    and server.started
                    and not server.force_exit
                )
                require(
                    all(
                        getattr(server.lifespan, key, None) is False
                        for key in ("startup_failed", "shutdown_failed", "error_occurred")
                    )
                )
                require(
                    application.state.local_runtime_identity is None
                    and not checked_out
                    and not witness.failed
                )
                require(application.state.engine.pool.checkedout() == 0)
                proof.update(
                    thread_exit_confirmed=True,
                    lifespan_shutdown_confirmed=True,
                    engine_dispose_confirmed=True,
                    sessions_returned=True,
                )
            except BaseException as error:
                cleanup.append(error)
        try:
            sock.close()
            require(sock.fileno() == -1)
            proof["socket_closed"] = True
            if logger is not None:
                logger.removeHandler(witness)
                witness.close()
        except BaseException as error:
            cleanup.append(error)
        proof["finished_at"] = now()
        save(output, "api-lifecycle.json", proof)
        if cleanup:
            raise Unconfirmed(UNKNOWN) from BaseExceptionGroup(
                "API outcome and cleanup", ([primary] if primary else []) + cleanup
            )
        if primary:
            raise primary


def exercise(lease, output, receipt, *, browser_callback, deadline=None):
    started = time.monotonic() if deadline is None else deadline - MAX_SECONDS
    deadline = started + MAX_SECONDS if deadline is None else deadline
    engine = create_database_engine(lease.settings)
    primary = None
    try:
        require(callable(browser_callback))
        assets = generic_browser.asset_manifest()
        receipt["identity"] = identity(engine)
        initial = snapshot(engine)
        save(output, "database-initial.json", initial)
        result = run_cli(lease.settings, output, deadline, receipt)
        receipt["documents"] = capture_originals(engine, output, result)
        batch, row = validate_originals(output, result)
        require(
            received_ticks(receipt["cli"]["started_at"])
            <= received_ticks(batch.bundle.started_at)
            <= received_ticks(batch.bundle.completed_at)
            <= received_ticks(row.recorded_at)
            <= received_ticks(receipt["cli"]["finished_at"])
        )
        collected = snapshot(engine)
        save(output, "database-collected.json", collected)
        source_delta(initial, collected)
        configuration = lease.settings.model_copy(update={"static_dir": ROOT / "frontend/dist"})
        require(browser_callback is not None and deadline - time.monotonic() > 105)
        with owned_api(configuration, output, deadline, receipt):
            expected = http_get(output, deadline)
            require(
                expected["evidence"] == public_evidence(batch)
                and expected["snapshot_id"] == result["snapshot_id"]
                and expected["receipt_id"] == result["receipt_id"]
                and expected["receipt_ordinal"] == 1
                and expected["recorded_at"] == database_stamp(row.recorded_at)
            )
            manifest = {
                "contract": "stock-cash-evidence-browser/v1",
                "origin": ORIGIN,
                "page_url": PAGE_URL,
                "endpoint": ENDPOINT,
                "expected": expected,
                "source_identity": receipt["identity"],
                "assets": assets,
                "created_at": now(),
            }
            save(output, "browser-manifest.json", manifest)
            receipt["ui"] = browser_callback(
                output / "browser",
                output / "browser-manifest.json",
                timeout=min(BROWSER_SECONDS, deadline - time.monotonic() - 15),
            )
        require(generic_browser.asset_manifest() == assets)
        final = snapshot(engine)
        save(output, "database-final.json", final)
        require(collected == final)
        identity(engine, receipt["identity"])
        receipt["read_unchanged"] = True
    except BaseException as error:
        primary = error
    finally:
        try:
            engine.dispose()
            with engine.connect() as connection:
                require(
                    connection.scalar(
                        text(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE datname=current_database() AND pid<>pg_backend_pid()"
                        )
                    )
                    == 0
                )
            engine.dispose()
            receipt["database_sessions_closed"] = True
        except BaseException as error:
            raise Unconfirmed(UNKNOWN) from BaseExceptionGroup(
                "Case outcome and cleanup", ([primary] if primary else []) + [error]
            )
        if primary is not None:
            if isinstance(primary, Unconfirmed):
                raise primary
            raise Unconfirmed(UNKNOWN) from primary
    receipt["elapsed_seconds"] = time.monotonic() - started
    require(receipt["elapsed_seconds"] < MAX_SECONDS)


def validate_evidence(output, receipt):
    require(receipt["contract"] == CONTRACT and receipt["schema_revision"] == HEAD)
    native.validate_identity(receipt["identity"], target=False)
    cli = document(output, "cli.json")
    require(
        type(cli) is dict
        and set(cli)
        == {
            "started_at",
            "finished_at",
            "pid",
            "process_identity",
            "exit_code",
            "exit_confirmed",
            "stdout",
            "stderr",
            "result",
        }
        and cli == receipt["cli"]
        and type(cli["exit_code"]) is int
        and cli["exit_code"] == 0
        and cli["exit_confirmed"] is True
    )
    birth = cli["process_identity"]
    require(
        type(birth) is dict
        and set(birth) == {"pid", "created_at_ticks", "witness"}
        and type(cli["pid"]) is int
        and 0 < cli["pid"] < 2**32
        and birth["pid"] == cli["pid"]
        and type(birth["created_at_ticks"]) is str
        and birth["created_at_ticks"].isdigit()
        and 0 < int(birth["created_at_ticks"]) < 2**64
        and birth["witness"] == "original_windows_process_handle"
    )
    for name in ("stdout", "stderr"):
        body = raw(output / ("cli." + name), MAX_LOG, empty=name == "stderr")
        require(cli[name] == {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()})
    result = validate_cli(files.strict_json(raw(output / "cli.stdout", MAX_LOG)))
    require(result == cli["result"])
    batch, row = validate_originals(output, result)
    require(receipt["documents"] == original_manifest(batch))
    require(
        received_ticks(cli["started_at"])
        <= received_ticks(batch.bundle.started_at)
        <= received_ticks(batch.bundle.completed_at)
        <= received_ticks(row.recorded_at)
        <= received_ticks(cli["finished_at"])
    )
    initial, collected, final = (
        document(output, "database-" + label + ".json")
        for label in ("initial", "collected", "final")
    )
    for value in (initial, collected, final):
        validate_snapshot(value)
    source_delta(initial, collected)
    require(
        collected == final
        and receipt["read_unchanged"] is True
        and receipt["database_sessions_closed"] is True
    )
    expected = validate_http(output, document(output, "http.json"))
    require(
        expected["evidence"] == public_evidence(batch)
        and expected["recorded_at"] == database_stamp(row.recorded_at)
        and expected["snapshot_id"] == result["snapshot_id"]
        and expected["receipt_id"] == result["receipt_id"]
    )
    lifecycle = document(output, "api-lifecycle.json")
    require(
        lifecycle == receipt["api"]
        and all(
            lifecycle[key] is True
            for key in (
                "normal_create_app",
                "same_process_thread",
                "thread_exit_confirmed",
                "socket_closed",
                "lifespan_shutdown_confirmed",
                "engine_dispose_confirmed",
                "sessions_returned",
            )
        )
    )
    from current_stock_cash_evidence_browser import verify_saved

    require(verify_saved(output / "browser", output / "browser-manifest.json") == receipt["ui"])
    return dict(receipt["identity"])


def revalidate(output):
    output = files.local_path(Path(output))
    receipt = document(output, "receipt.json")
    require(receipt["status"] == "passed" and receipt["cleanup_confirmed"] is True)
    pending = document(output, "receipt-before-cleanup.json")
    require(pending["status"] == "unknown" and pending["cleanup_confirmed"] is False)
    require(
        {key: value for key, value in pending.items() if key not in {"status", "cleanup_confirmed"}}
        == {
            key: value
            for key, value in receipt.items()
            if key not in {"status", "cleanup_confirmed", "finished_at"}
        }
    )
    return validate_evidence(output, receipt)


def admit_before_cleanup(output, receipt):
    """Persist/reopen originals while the lease can still retain the database."""
    try:
        save(output, "receipt-before-cleanup.json", receipt)
        pending = document(output, "receipt-before-cleanup.json")
        require(
            pending == receipt
            and pending["status"] == "unknown"
            and pending["cleanup_confirmed"] is False
        )
        validate_evidence(output, pending)
    except Unconfirmed:
        raise
    except BaseException as error:
        raise Unconfirmed(UNKNOWN) from error
