"""Owned, short-lived Python children only; no SDK, source, DB, API or Worker."""

import os
import socket
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from types import SimpleNamespace

import pytest

from laicai.market.providers import stock_profile_transport as transport

NOW = datetime(2026, 10, 21, 3, 0, tzinfo=UTC)
PRIVATE = "PRIVATE_STOCK_PROFILE_OS_DETAIL_MUST_NOT_BE_RENDERED"


@pytest.fixture
def owned_children(monkeypatch, tmp_path, capsys, caplog):
    """Replace only the reviewed child program, preserving real native handles."""
    original_popen = subprocess.Popen
    created, outputs, calls = [], [], []
    monkeypatch.setattr(transport, "_QUARANTINE", None)

    def forbidden(*_args, **_kwargs):
        pytest.fail("STOCK_PROFILE_OS_TEST_NETWORK_ATTEMPT", pytrace=False)

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)

    def install(source, *, unknown_kill=False):
        fake = tmp_path / "owned_reader.py"
        fake.write_text(source, encoding="utf-8")

        def launch(command, **options):
            assert type(command) is list and len(command) == 7
            assert command[:5] == [sys._base_executable, "-I", "-S", "-X", "utf8"]
            assert (
                Path(command[5]).resolve()
                == Path(transport.__file__).with_name("_stock_profiles_bootstrap.py").resolve()
            )
            assert Path(command[6]).is_absolute() and Path(command[6]).name == "site-packages"
            assert options["stdin"] is subprocess.DEVNULL
            assert options["stderr"] is subprocess.DEVNULL
            assert options["stdout"] is not subprocess.PIPE
            assert options.get("shell", False) is False
            assert options["creationflags"] == (
                subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            )
            assert PRIVATE not in repr(options["env"])
            actual = original_popen(
                [sys._base_executable, "-I", "-S", "-X", "utf8", str(fake)], **options
            )
            # Retain the original methods for unconditional finite test cleanup,
            # including when a production-facing proxy deliberately rejects kill.
            item = SimpleNamespace(
                process=actual,
                kill=actual.kill,
                wait=actual.wait,
                waits=[],
                kills=0,
            )
            created.append(item)
            outputs.append(options["stdout"])
            calls.append(command)

            class Owned:
                pid = actual.pid

                @property
                def returncode(self):
                    return actual.returncode

                def poll(self):
                    return actual.poll()

                def wait(self, timeout=None):
                    # An unbounded wait or a Popen-context fallback must fail
                    # immediately, not hang this isolated regression itself.
                    assert type(timeout) in (int, float) and 0 <= timeout <= 5
                    item.waits.append(timeout)
                    return item.wait(timeout=timeout)

                def kill(self):
                    item.kills += 1
                    if unknown_kill:
                        raise OSError(PRIVATE)
                    item.kill()

            item.exposed = Owned()
            return item.exposed

        monkeypatch.setattr(transport.subprocess, "Popen", launch)

    try:
        yield SimpleNamespace(install=install, created=created, outputs=outputs, calls=calls)
    finally:
        for item in created:
            if item.process.poll() is None:
                item.kill()
            item.wait(timeout=5)
        assert all(item.process.poll() is not None for item in created)
        assert all(output.closed for output in outputs)
        captured = capsys.readouterr()
        assert PRIVATE not in captured.out + captured.err + caplog.text


def test_real_short_timeout_kills_and_reaps_exact_child_then_closes_ipc(
    owned_children, monkeypatch
):
    owned_children.install("import time\ntime.sleep(30)\n")
    monkeypatch.setattr(transport, "CLEANUP_SECONDS", 0.5)
    monkeypatch.setenv("LAICAI_DATABASE_URL", PRIVATE)
    started = monotonic()
    with pytest.raises(transport.StockProfileTransportError, match="^STOCK_PROFILE_TIMEOUT$"):
        transport._run_child(deadline=started + 1.25, started_at=NOW)
    assert monotonic() - started < 4
    assert len(owned_children.created) == len(owned_children.calls) == 1
    child = owned_children.created[0]
    assert child.process.poll() is not None and child.kills == 1
    assert child.waits and all(0 <= timeout <= 1.25 for timeout in child.waits)
    assert owned_children.outputs[0].closed
    assert transport._QUARANTINE is None


def test_real_oversized_child_output_is_rejected_after_exit_and_ipc_is_closed(
    owned_children, monkeypatch
):
    owned_children.install(
        "import sys\n"
        f"sys.stdout.buffer.write(b'x' * {transport.MAX_OUTPUT_BYTES + 1})\n"
        "sys.stdout.buffer.flush()\n"
    )
    monkeypatch.setattr(transport, "CLEANUP_SECONDS", 0.5)
    with pytest.raises(
        transport.StockProfileTransportError, match="^STOCK_PROFILE_RESPONSE_INVALID$"
    ):
        transport._run_child(deadline=monotonic() + 5, started_at=NOW)
    assert len(owned_children.created) == 1
    child = owned_children.created[0]
    assert child.process.returncode == 0 and child.kills == 0
    assert owned_children.outputs[0].closed
    assert transport._QUARANTINE is None


def test_real_unknown_kill_keeps_exact_error_and_handle_and_refuses_a_second_child(
    owned_children, monkeypatch
):
    owned_children.install("import time\ntime.sleep(30)\n", unknown_kill=True)
    monkeypatch.setattr(transport, "CLEANUP_SECONDS", 0.15)
    started = monotonic()
    with pytest.raises(transport.StockProfileTransportError) as first:
        transport._run_child(deadline=started + 0.9, started_at=NOW)
    assert monotonic() - started < 4
    assert first.value.code == "STOCK_PROFILE_CLEANUP_UNCONFIRMED"
    assert len(owned_children.created) == 1
    child = owned_children.created[0]
    assert child.process.poll() is None and child.kills == 1
    assert first.value.child_pid == child.process.pid
    assert transport._QUARANTINE[0] is child.exposed
    assert transport._QUARANTINE[1] is NOW
    assert transport._QUARANTINE[2] is first.value
    assert first.value.child_started_at is NOW
    assert owned_children.outputs[0].closed
    assert PRIVATE not in str(first.value) + repr(first.value)

    def forbidden(*_args, **_kwargs):
        pytest.fail("STOCK_PROFILE_OS_TEST_SECOND_CHILD", pytrace=False)

    monkeypatch.setattr(transport, "_run_child", forbidden)
    with pytest.raises(transport.StockProfileTransportError) as second:
        transport.collect_bounded()
    assert second.value is first.value
    assert len(owned_children.created) == len(owned_children.calls) == 1


def test_controlled_main_keeps_watchdog_through_flush_and_rejects_late_success(monkeypatch):
    """Exercise the real main with no SDK/threads; not an actual watchdog firing."""
    from laicai.market.providers import _stock_profiles_child as child

    assert transport.TOTAL_SECONDS == 50
    assert transport.PARENT_SECONDS == 55 and transport.CLEANUP_SECONDS == 5
    original_remaining = child.remaining

    def exercise(late):
        events, timers, clock = [], [], [0.0]

        class Timer:
            def __init__(self, seconds, callback):
                assert seconds == 50 and callback is child._deadline_exit
                self.daemon = self.active = False
                timers.append(self)

            def start(self):
                assert self.daemon is True
                self.active = True
                events.append("timer-start")

            def cancel(self):
                assert self.active and events[-1] == "remaining"
                self.active = False
                events.append("timer-cancel")

        class Buffer:
            def write(self, raw):
                assert timers[0].active and raw == b"{}"
                events.append("write")
                return len(raw)

            def flush(self):
                assert timers[0].active
                events.append("flush")
                if late:
                    clock[0] = 50.000001

        def collected():
            assert timers[0].active
            events.append("collect")
            return {}, NOW

        def parsed(*_args, **_kwargs):
            assert timers[0].active
            events.append("parse")
            return SimpleNamespace(model_dump_json=lambda: "{}")

        def remaining(deadline):
            assert timers[0].active
            events.append("remaining")
            return original_remaining(deadline)

        with monkeypatch.context() as patch:
            patch.setattr(
                child,
                "sys",
                SimpleNamespace(argv=["child"], stdout=SimpleNamespace(buffer=Buffer())),
            )
            patch.setattr(child, "time", SimpleNamespace(monotonic=lambda: clock[0]))
            patch.setattr(child, "threading", SimpleNamespace(Timer=Timer))
            patch.setattr(child, "collect_documents", collected)
            patch.setattr(child, "remaining", remaining)
            patch.setitem(
                sys.modules,
                "laicai.market.providers.stock_profiles",
                SimpleNamespace(parse_stock_profile=parsed),
            )
            result = child.main()
        assert result == (transport.SOURCE_EXIT_CODES[("runtime", "timeout")] if late else 0)
        assert events == [
            "timer-start",
            "collect",
            "remaining",
            "parse",
            "remaining",
            "write",
            "flush",
            "remaining",
            "timer-cancel",
        ]
        assert timers[0].active is False

    exercise(False)
    exercise(True)
