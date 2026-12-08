"""Real-process restart smoke tests against an explicitly selected PostgreSQL test DB."""

import contextlib
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psycopg
import pytest
from process_database_support import isolated_process_database
from pydantic import SecretStr

from laicai.platform.config import Settings

pytestmark = pytest.mark.integration
BACKEND_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def process_env():
    if not os.environ.get("LAICAI_TEST_DATABASE_URL"):
        pytest.skip("Set LAICAI_TEST_DATABASE_URL to run real API and worker process smoke checks")
    source = Settings(database_url=SecretStr(os.environ["LAICAI_TEST_DATABASE_URL"]))
    # Each parameter case owns a migrated empty database. The two restart cycles
    # share only that database, never the suite's pending business-job queue.
    with isolated_process_database(source) as lease:
        yield lease.environment


@contextlib.contextmanager
def child_process(arguments: list[str], env: dict, log_path: Path):
    # Keep noisy child logs in pytest's temporary directory, never print connection settings.
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, *arguments],
            cwd=BACKEND_ROOT,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def test_api_restarts_independently_with_database_still_ready(process_env, tmp_path):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    arguments = ["-m", "laicai.server", "--host", "127.0.0.1", "--port", str(port)]
    for cycle in range(2):
        with child_process(arguments, process_env, tmp_path / f"api-{cycle}.log") as process:
            deadline = time.monotonic() + 15
            payload = None
            while time.monotonic() < deadline:
                assert process.poll() is None, "API exited before readiness"
                try:
                    response = httpx.get(f"http://127.0.0.1:{port}/api/v1/ready", timeout=2)
                    if response.status_code == 200:
                        payload = response.json()
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.1)
            assert payload is not None, "API did not become ready"
            assert payload["database"]["status"] == "ready"
            assert payload["collection_enabled"] is False


@pytest.mark.parametrize("research_only", [False, True])
def test_worker_restarts_and_consumes_new_health_jobs(process_env, tmp_path, research_only):
    settings = Settings(database_url=SecretStr(process_env["LAICAI_DATABASE_URL"]))
    arguments = ["-m", "laicai.worker", *(["--research-only"] if research_only else [])]
    for cycle in range(2):
        enqueue = subprocess.run(
            [sys.executable, *arguments, "--enqueue-check"],
            cwd=BACKEND_ROOT,
            env=process_env,
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        assert enqueue.returncode == 0, "Worker check enqueue failed"
        check_id = enqueue.stdout.strip().split(": ")[-1]
        with child_process(arguments, process_env, tmp_path / f"worker-{cycle}.log") as process:
            deadline = time.monotonic() + 15
            completed = False
            while time.monotonic() < deadline:
                assert process.poll() is None, "Worker exited before processing the health job"
                with psycopg.connect(settings.psycopg_conninfo()) as connection:
                    completed = connection.execute(
                        "SELECT EXISTS (SELECT 1 FROM worker_checks WHERE id = %s)", (check_id,)
                    ).fetchone()[0]
                    # Wait until the queue transaction also records success before stopping.
                    succeeded = connection.execute(
                        "SELECT EXISTS (SELECT 1 FROM procrastinate_jobs "
                        "WHERE args ->> 'check_id' = %s AND status = 'succeeded')",
                        (check_id,),
                    ).fetchone()[0]
                if completed and succeeded:
                    break
                time.sleep(0.1)
            assert completed and succeeded, "Worker did not complete the queued health check"
