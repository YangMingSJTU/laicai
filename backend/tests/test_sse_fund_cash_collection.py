"""Injected synthetic source/protocol tests, without HTTP, PDFs or child resources."""

import ast
import builtins
import io
import json
import runpy
import subprocess
import sys
import sysconfig
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from pydantic import ValidationError
from test_sse_fund_cash_listing import payload as listing_payload
from test_sse_fund_cash_report import pages as report_pages

from laicai.market.fund_cash_report_contract import ANNUAL_URL, FULL_NAME, INTERIM_URL
from laicai.market.providers import _sse_fund_cash_bootstrap as bootstrap
from laicai.market.providers import _sse_fund_cash_child as child
from laicai.market.providers import sse_fund_cash_collection as source
from laicai.market.providers.sse_distributions import listing_url

NOW = datetime(2026, 10, 23, 6, 0, 0, tzinfo=UTC)
END = date(2026, 10, 22)


@pytest.fixture(autouse=True)
def isolated_parent_quarantine(monkeypatch):
    monkeypatch.setattr(source, "_QUARANTINE", None, raising=False)
    monkeypatch.setattr(
        source.subprocess,
        "Popen",
        Mock(side_effect=AssertionError("No real child in ordinary tests")),
    )


@pytest.fixture
def parent_process(monkeypatch):
    captured, events = {}, []
    clock = SimpleNamespace(now=0.0)

    class Process:
        output = b"{}"
        exitcode = 0
        first_error = None
        kill_error = cleanup_error = False

        def __init__(self, command, **options):
            captured.update(command=command, **options)
            self.pid, self.waits, self.returncode = 12345, 0, None
            options["stdout"].write(self.output)
            options["stdout"].flush()

        def wait(self, *, timeout):
            assert 0 < timeout <= 50
            self.waits += 1
            events.append(("wait", timeout))
            if self.waits == 1 and self.first_error is not None:
                raise self.first_error
            if self.cleanup_error:
                raise subprocess.TimeoutExpired("PRIVATE-SOURCE", timeout)
            if self.returncode is None:
                self.returncode = self.exitcode
            return self.returncode

        def kill(self):
            events.append("kill")
            if self.kill_error:
                raise OSError("PRIVATE-SOURCE")
            self.returncode = -9

        def poll(self):
            return self.returncode

    spawn = Mock(side_effect=Process)
    monkeypatch.setattr(source.subprocess, "Popen", spawn)
    monkeypatch.setattr(source.time, "monotonic", lambda: clock.now)
    return SimpleNamespace(cls=Process, captured=captured, events=events, clock=clock, spawn=spawn)


def test_direct_parent_uses_bounded_file_ipc_and_original_work_cleanup_reserve(parent_process):
    assert source._run_child(deadline=55, started_at=NOW.isoformat()) == (b"{}", 0)
    captured = parent_process.captured
    assert captured["command"][:5] == [sys._base_executable, "-I", "-S", "-X", "utf8"]
    assert Path(captured["command"][5]).name == "_sse_fund_cash_bootstrap.py"
    assert Path(captured["command"][6]) == Path(sysconfig.get_path("purelib")).resolve()
    assert captured["stdout"] is not subprocess.PIPE and captured["stdout"].closed
    assert captured["shell"] is False and captured["close_fds"] is True
    assert parent_process.events == [("wait", 50)]


def test_uncertain_source_exit_keeps_same_error_handle_and_blocks_any_second_collect(
    parent_process,
):
    parent_process.cls.first_error = subprocess.TimeoutExpired("PRIVATE-SOURCE", 50)
    parent_process.cls.kill_error = parent_process.cls.cleanup_error = True
    with pytest.raises(source.CollectionCleanupUnconfirmed) as first:
        source._run_child(deadline=55, started_at=NOW.isoformat())
    assert not isinstance(first.value, source.CollectionRejected)
    assert first.value.code == "FUND_CASH_COLLECTION_CLEANUP_UNCONFIRMED"
    assert first.value.child_pid == 12345 and first.value.child_started_at == NOW.isoformat()
    assert source._QUARANTINE[0].pid == 12345 and source._QUARANTINE[2] is first.value
    assert parent_process.events[-1] == ("wait", 5)
    with pytest.raises(source.CollectionCleanupUnconfirmed) as repeated:
        source.collect_bounded()
    assert repeated.value is first.value and parent_process.spawn.call_count == 1
    assert "PRIVATE" not in str(first.value)


@pytest.mark.parametrize("secondary", [OSError("PRIVATE"), KeyboardInterrupt(), SystemExit(2)])
def test_ipc_cleanup_cannot_replace_the_original_unknown_child(
    parent_process, monkeypatch, secondary
):
    original = source.tempfile.TemporaryFile

    @contextmanager
    def failing_close(*args, **kwargs):
        with original(*args, **kwargs) as output:
            try:
                yield output
            finally:
                raise secondary

    monkeypatch.setattr(source.tempfile, "TemporaryFile", failing_close)
    parent_process.cls.first_error = subprocess.TimeoutExpired("PRIVATE", 50)
    parent_process.cls.kill_error = parent_process.cls.cleanup_error = True
    with pytest.raises(source.CollectionCleanupUnconfirmed) as caught:
        source._run_child(deadline=55, started_at=NOW.isoformat())
    assert caught.value is source._QUARANTINE[2]
    assert parent_process.captured["stdout"].closed


@pytest.mark.parametrize("error", [KeyboardInterrupt(), SystemExit(2)])
def test_cancellation_reaps_original_child_before_preserving_cancellation(parent_process, error):
    parent_process.cls.first_error = error
    with pytest.raises(type(error)) as caught:
        source._run_child(deadline=55, started_at=NOW.isoformat())
    assert caught.value is error
    assert parent_process.events[-2:] == ["kill", ("wait", 5)]
    assert source._QUARANTINE is None


def test_timeout_with_confirmed_original_exit_is_not_an_unknown_outcome(parent_process):
    parent_process.cls.first_error = subprocess.TimeoutExpired("PRIVATE", 50)
    with pytest.raises(source.CollectionRejected, match="^FUND_CASH_COLLECTION_TIMEOUT$"):
        source._run_child(deadline=55, started_at=NOW.isoformat())
    assert parent_process.events == [("wait", 50), "kill", ("wait", 5)]
    assert source._QUARANTINE is None


def test_unknown_quarantine_remains_even_if_that_handle_later_reports_exit(parent_process):
    parent_process.cls.first_error = subprocess.TimeoutExpired("PRIVATE", 50)
    parent_process.cls.kill_error = parent_process.cls.cleanup_error = True
    with pytest.raises(source.CollectionCleanupUnconfirmed) as first:
        source._run_child(deadline=55, started_at=NOW.isoformat())
    source._QUARANTINE[0].returncode = 0
    with pytest.raises(source.CollectionCleanupUnconfirmed) as repeated:
        source._run_child(deadline=55, started_at=NOW.isoformat())
    assert repeated.value is first.value and parent_process.spawn.call_count == 1


def test_expired_work_reserve_never_launches_a_child(parent_process):
    with pytest.raises(source.CollectionRejected, match="^FUND_CASH_COLLECTION_TIMEOUT$"):
        source._run_child(deadline=5, started_at=NOW.isoformat())
    parent_process.spawn.assert_not_called()


def test_launch_overrun_uses_only_remaining_cleanup_budget(parent_process, monkeypatch):
    original = parent_process.spawn

    def slow_spawn(*args, **kwargs):
        process = original(*args, **kwargs)
        parent_process.clock.now = 51
        return process

    monkeypatch.setattr(source.subprocess, "Popen", slow_spawn)
    with pytest.raises(source.CollectionRejected, match="^FUND_CASH_COLLECTION_TIMEOUT$"):
        source._run_child(deadline=55, started_at=NOW.isoformat())
    assert parent_process.events == ["kill", ("wait", 4)]
    assert source._QUARANTINE is None


@pytest.mark.parametrize(
    "output", [b"", b"x" * (source.MAX_PROTOCOL_BYTES + 1)], ids=["empty", "oversize"]
)
def test_native_ipc_rejects_empty_or_oversized_file_before_reading_bundle(parent_process, output):
    parent_process.cls.output = output
    with pytest.raises(source.CollectionRejected, match="^FUND_CASH_COLLECTION_PROTOCOL_INVALID$"):
        source._run_child(deadline=55, started_at=NOW.isoformat())
    assert parent_process.captured["stdout"].closed and source._QUARANTINE is None


def test_all_parent_waits_have_timeouts_without_popen_context_or_communicate():
    tree = ast.parse(Path(source.__file__).read_text(encoding="utf-8"))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    waits = [
        node for node in calls if isinstance(node.func, ast.Attribute) and node.func.attr == "wait"
    ]
    assert waits and all(any(item.arg == "timeout" for item in node.keywords) for node in waits)
    assert not any(
        isinstance(node.func, ast.Attribute) and node.func.attr in {"communicate", "run"}
        for node in calls
    )
    assert all(
        "Popen" not in ast.unparse(item.context_expr)
        for node in ast.walk(tree)
        if isinstance(node, ast.With)
        for item in node.items
    )


def raw_page(year, page=1, total=26, *, changed=False):
    value = listing_payload(year, page, total)
    if year == 2026:
        for row in value["result"]:
            position = int(row["NUM"])
            if position in (1, total):
                annual = position == total
                day = "2026-03-31" if annual else "2026-08-29"
                row.update(
                    SSEDATE=day,
                    ORG_BULLETIN_TYPE_DESC="年度报告" if annual else "中期报告",
                    BULLETIN_TYPE_DESC="定期报告(基金)",
                    TITLE=FULL_NAME + ("2025年年度报告" if annual else "2026年中期报告"),
                    URL=(ANNUAL_URL if annual else INTERIM_URL).removeprefix(
                        "https://www.sse.com.cn"
                    ),
                )
            if changed and position == 2:
                row["TITLE"] += "已变更"
        value["pageHelp"]["data"] = [dict(row) for row in value["result"]]
    return json.dumps(value, ensure_ascii=False).encode()


def clock():
    current = NOW

    def sample():
        nonlocal current
        current += timedelta(microseconds=1)
        return current

    return sample


def inputs(*, changed=False):
    calls, seen = [], {}

    def fetch(url, *, deadline):
        assert deadline > source.time.monotonic()
        calls.append(url)
        if url in (ANNUAL_URL, INTERIM_URL):
            return b"%PDF-annual" if url == ANNUAL_URL else b"%PDF-interim"
        query = parse_qs(urlsplit(url).query)
        year = int(query["START_DATE"][0][:4])
        page = int(query["pageHelp.pageNo"][0])
        key = year, page
        seen[key] = seen.get(key, 0) + 1
        return raw_page(year, page, changed=changed and seen[key] == 2)

    def extract(raw):
        return report_pages("annual" if raw == b"%PDF-annual" else "interim")

    return fetch, extract, calls


def bundle():
    fetch, extract, _ = inputs()
    return source.collect(clock=clock(), fetch=fetch, extractor=extract)


def test_two_full_year_rounds_are_separated_by_actual_anchor_body_receipts():
    fetch, extract, calls = inputs()
    result = source.collect(clock=clock(), fetch=fetch, extractor=extract)
    first = [
        listing_url(date(year, 1, 1), date(2025, 12, 31) if year == 2025 else END, page)
        for year in (2025, 2026)
        for page in (1, 2)
    ]
    assert calls == first + [ANNUAL_URL, INTERIM_URL] + first
    assert len(result.round_one) == len(result.round_two) == 4
    assert tuple(report.document_url for report in result.reports) == (ANNUAL_URL, INTERIM_URL)
    assert result.reports[0].received_at == (NOW + timedelta(microseconds=6)).isoformat()
    assert result.reports[1].received_at == (NOW + timedelta(microseconds=7)).isoformat()
    assert result.started_at == (NOW + timedelta(microseconds=1)).isoformat()
    assert not hasattr(result, "economic_complete")
    assert not hasattr(result, "pdf_bytes")
    assert source.CollectionBundle.model_validate_json(result.model_dump_json()) == result


def test_whole_changed_second_round_is_rejected_not_reduced_to_matching_anchors():
    fetch, extract, _ = inputs(changed=True)
    with pytest.raises(source.CollectionRejected):
        source.collect(clock=clock(), fetch=fetch, extractor=extract)


@pytest.mark.parametrize(
    "stamp",
    [
        NOW.replace(year=2027),
        NOW.replace(month=8, day=29),
        NOW.replace(tzinfo=None),
        NOW.isoformat(),
    ],
)
def test_unreviewed_day_or_wrong_clock_type_never_fetches(stamp):
    def fetch(*_a, **_kw):
        pytest.fail("invalid clock/range fetched")

    with pytest.raises(source.CollectionRejected):
        source.collect(clock=lambda: stamp, fetch=fetch)


@pytest.mark.parametrize("edit", ["missing", "title", "category", "date"])
def test_anchor_inventory_must_match_the_exact_reviewed_report(edit):
    fetch, extract, _ = inputs()

    def altered(url, **options):
        raw = fetch(url, **options)
        if url not in (ANNUAL_URL, INTERIM_URL) and "START_DATE=2026" in url:
            body = json.loads(raw)
            for row in body["result"]:
                if row["URL"] == INTERIM_URL.removeprefix("https://www.sse.com.cn"):
                    if edit == "missing":
                        row["URL"] = row["URL"].replace("2Q86", "OTHER")
                    elif edit == "title":
                        row["TITLE"] += "更正"
                    elif edit == "category":
                        row["ORG_BULLETIN_TYPE_DESC"] = "定期报告"
                    else:
                        row["SSEDATE"] = "2026-08-28"
            body["pageHelp"]["data"] = [dict(row) for row in body["result"]]
            return json.dumps(body, ensure_ascii=False).encode()
        return raw

    with pytest.raises(source.CollectionRejected):
        source.collect(clock=clock(), fetch=altered, extractor=extract)


@pytest.mark.parametrize(
    "case", ["listing_total", "page_size", "report_size", "pdf_magic", "timeout"]
)
def test_work_and_byte_limits_fail_before_unbounded_processing(monkeypatch, case):
    fetch, extract, _ = inputs()
    if case == "listing_total":
        monkeypatch.setattr(source, "MAX_LISTING_BYTES", 100)
    elif case == "timeout":
        ticks = iter([0, 51])
        monkeypatch.setattr(source.time, "monotonic", lambda: next(ticks, 51))

    def limited(url, **options):
        if case == "page_size" and url not in (ANNUAL_URL, INTERIM_URL):
            return b"x" * (source.MAX_PAGE_BYTES + 1)
        if case == "report_size" and url == ANNUAL_URL:
            return b"%PDF-" + b"x" * source.MAX_DOCUMENT_BYTES
        if case == "pdf_magic" and url == ANNUAL_URL:
            return b"not-pdf"
        return fetch(url, **options)

    with pytest.raises(source.CollectionRejected):
        source.collect(clock=clock(), fetch=limited, extractor=extract)


def test_native_download_uses_no_proxy_redirect_or_cookie_and_actual_body_bound(monkeypatch):
    class Response(io.BytesIO):
        status = 200

        def geturl(self):
            return INTERIM_URL

    def opener(*handlers):
        assert handlers[0].proxies == {}
        assert isinstance(handlers[1], source._NoRedirect)

        def open_(request, *, timeout):
            assert timeout == 10 and not request.has_header("Cookie")
            return Response(b"%PDF-synthetic")

        return SimpleNamespace(open=open_)

    monkeypatch.setattr(source, "build_opener", opener)
    monkeypatch.setattr(source.time, "monotonic", lambda: 0)
    assert source.download(INTERIM_URL, deadline=50) == b"%PDF-synthetic"
    with pytest.raises(source.CollectionRejected):
        source._NoRedirect().redirect_request(None, None, 302, None, None, "https://other.invalid")


@pytest.mark.parametrize("case", ["size", "status", "url", "timeout"])
def test_native_response_byte_status_identity_and_whole_deadline_gates(monkeypatch, case):
    class Response(io.BytesIO):
        status = 503 if case == "status" else 200

        def geturl(self):
            return ANNUAL_URL if case == "url" else INTERIM_URL

    monkeypatch.setattr(source, "MAX_DOCUMENT_BYTES", 10)
    monkeypatch.setattr(
        source,
        "build_opener",
        lambda *_handlers: SimpleNamespace(
            open=lambda *_a, **_kw: Response(b"x" * (11 if case == "size" else 3))
        ),
    )
    values = iter([0, 0, 11]) if case == "timeout" else iter([0])
    monkeypatch.setattr(
        source.time, "monotonic", lambda: next(values, 11 if case == "timeout" else 0)
    )
    with pytest.raises(source.CollectionRejected):
        source.download(INTERIM_URL, deadline=10)


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/private",
        INTERIM_URL + "?x=1",
        listing_url(date(2026, 1, 1), END, 1) + "&other=1",
    ],
)
def test_download_arbitrary_target_is_rejected_before_opener(monkeypatch, url):
    monkeypatch.setattr(source, "build_opener", lambda *_a: pytest.fail("opened arbitrary target"))
    with pytest.raises(source.CollectionRejected):
        source.download(url, deadline=0)


def test_parent_timeout_retains_the_direct_handle_and_clean_environment(
    monkeypatch, parent_process
):
    for key in ("LAICAI_DATABASE_URL", "HTTPS_PROXY", "PYTHONPATH", "PGHOST"):
        monkeypatch.setenv(key, "private-do-not-inherit")

    parent_process.cls.first_error = subprocess.TimeoutExpired("owned-child", 50)
    with pytest.raises(source.CollectionRejected, match="^FUND_CASH_COLLECTION_TIMEOUT$"):
        source.collect_bounded()
    options = parent_process.captured
    assert options["command"][1:5] == ["-I", "-S", "-X", "utf8"]
    assert options["command"][5].endswith("_sse_fund_cash_bootstrap.py")
    assert options["stdin"] == options["stderr"] == subprocess.DEVNULL
    assert options["stdout"] is not subprocess.PIPE and options["stdout"].closed
    assert not {"LAICAI_DATABASE_URL", "HTTPS_PROXY", "PYTHONPATH", "PGHOST"} & set(options["env"])
    assert options["env"]["PYTHONIOENCODING"] == "utf-8"
    assert set(key.lower() for key in options["env"]) <= {
        "systemroot",
        "windir",
        "temp",
        "tmp",
        "lang",
        "lc_all",
        "pythonioencoding",
    }
    assert "kill" in parent_process.events


def test_parent_replays_raw_frames_and_nested_instances_before_return(monkeypatch):
    expected = bundle()
    monkeypatch.setattr(source, "utc_now", lambda: NOW)
    ticks = iter([NOW, NOW + timedelta(seconds=1)])
    monkeypatch.setattr(source, "utc_now", lambda: next(ticks))
    monkeypatch.setattr(
        source,
        "_run_child",
        lambda **_kw: (expected.model_dump_json().encode(), 0),
    )
    assert source.collect_bounded() == expected
    forged = expected.model_copy(update={"reports": expected.reports[::-1]})
    with pytest.raises((ValueError, ValidationError)):
        source.CollectionBundle.model_validate(forged)


@pytest.mark.parametrize(
    "case",
    [
        "empty",
        "invalid-json",
        "extra",
        "oversize",
        "raw-error",
        "safe-error",
        "forged-cleanup-unknown",
        "duplicate-key",
        "nonzero-bundle",
    ],
)
def test_parent_closed_protocol_never_returns_partial_or_failed_success(monkeypatch, case):
    stdout, exitcode = b"", 0
    if case == "invalid-json":
        stdout = b"private traceback"
    elif case == "extra":
        stdout = b'{"extra":1}'
    elif case == "oversize":
        stdout = b"x" * (source.MAX_PROTOCOL_BYTES + 1)
    elif case == "raw-error":
        stdout, exitcode = b'{"error":"private URL"}', 1
    elif case == "safe-error":
        stdout, exitcode = b'{"error":"FUND_CASH_COLLECTION_TIMEOUT"}', 1
    elif case == "forged-cleanup-unknown":
        stdout, exitcode = b'{"error":"FUND_CASH_COLLECTION_CLEANUP_UNCONFIRMED"}', 1
    elif case == "duplicate-key":
        stdout = b'{"contract":"bad","contract":"other"}'
    elif case == "nonzero-bundle":
        stdout, exitcode = bundle().model_dump_json().encode(), 1
    monkeypatch.setattr(
        source,
        "_run_child",
        lambda **_kw: (stdout, exitcode),
    )
    with pytest.raises(source.CollectionRejected) as rejected:
        source.collect_bounded()
    assert "private" not in str(rejected.value)


def test_child_outputs_only_one_revalidated_bundle_or_closed_error(monkeypatch):
    expected = bundle()
    monkeypatch.setattr(child, "collect", lambda: expected)
    output = io.StringIO()
    monkeypatch.setattr(child.sys, "stdout", output)
    assert child.main() == 0
    assert source.CollectionBundle.model_validate_json(output.getvalue()) == expected

    def fail():
        raise RuntimeError("private source payload")

    monkeypatch.setattr(child, "collect", fail)
    output.seek(0)
    output.truncate(0)
    assert child.main() == 1
    assert json.loads(output.getvalue()) == {"error": "FUND_CASH_COLLECTION_FAILED"}


def test_precise_seventh_digit_in_frames_is_not_silently_truncated_by_admission():
    result = bundle()
    frame = result.round_one[0]
    stamp = frame.received_at.replace("000002+00:00", "0000027Z")
    valid = source.ListingFrame.model_validate(frame.model_dump() | {"received_at": stamp})
    assert valid.received_at == stamp
    assert source._ticks(stamp) == source._ticks(frame.received_at) + 7


@pytest.mark.parametrize(
    "case",
    [
        "raw-frame",
        "frame-range",
        "frame-seven",
        "report-seven",
        "report-status",
        "report-order",
        "extra-authority",
        "completed",
    ],
)
def test_bundle_instances_replay_all_raw_fields_and_precise_nested_receipts(case):
    result = bundle()
    updates = {}
    if case.startswith("frame") or case == "raw-frame":
        frame = result.round_one[0]
        if case == "raw-frame":
            changed = {"raw_utf8": frame.raw_utf8.replace('"510300"', '"600519"')}
        elif case == "frame-range":
            changed = {"end": date(2025, 12, 30)}
        else:
            changed = {"received_at": "2026-10-23T06:00:00.0000031Z"}
        updates = {"round_one": (frame.model_copy(update=changed),) + result.round_one[1:]}
    elif case == "report-seven":
        report = result.reports[0].model_copy(
            update={"received_at": "2026-10-23T06:00:00.0000071Z"}
        )
        updates = {"reports": (report, result.reports[1])}
    elif case == "report-status":
        report = result.reports[0]
        event = report.events[0].model_copy(update={"status": "paid"})
        updates = {"reports": (report.model_copy(update={"events": (event,)}), result.reports[1])}
    elif case == "report-order":
        updates = {"reports": result.reports[::-1]}
    elif case == "extra-authority":
        updates = {"economic_complete": True}
    else:
        updates = {"completed_at": result.started_at}
    with pytest.raises((ValueError, ValidationError)):
        source.CollectionBundle.model_validate(result.model_copy(update=updates))


def test_unreviewed_newer_report_remains_in_source_inventory_not_an_economic_claim():
    fetch, extract, _ = inputs()

    def altered(url, **options):
        raw = fetch(url, **options)
        if url not in (ANNUAL_URL, INTERIM_URL) and "START_DATE=2026" in url and "pageNo=1" in url:
            body = json.loads(raw)
            known = dict(body["result"][0])
            known["NUM"] = "2"
            body["result"][1] = known
            body["result"][0].update(
                SSEDATE="2026-10-21",
                TITLE=FULL_NAME + "2026年第3季度报告",
                ORG_BULLETIN_TYPE_DESC="季度报告",
                BULLETIN_TYPE_DESC="定期报告(基金)",
                URL="/disclosure/fund/announcement/c/new/2026-10-21/510300_20261021_TEST.pdf",
            )
            body["pageHelp"]["data"] = [dict(row) for row in body["result"]]
            return json.dumps(body, ensure_ascii=False).encode()
        return raw

    result = source.collect(clock=clock(), fetch=altered, extractor=extract)
    assert "2026年第3季度报告" in result.round_one[2].raw_utf8
    assert len(result.reports) == 2 and not hasattr(result, "economic_complete")


def test_clock_regression_is_not_replaced_by_a_later_successful_completion():
    samples = iter([NOW, NOW - timedelta(microseconds=1)])
    fetch, extract, _ = inputs()
    with pytest.raises(source.CollectionRejected, match="^FUND_CASH_COLLECTION_CLOCK_INVALID$"):
        source.collect(clock=lambda: next(samples), fetch=fetch, extractor=extract)


def test_parent_rejects_stale_original_collection_even_when_its_bundle_is_valid(monkeypatch):
    expected = bundle()
    monkeypatch.setattr(source, "utc_now", lambda: NOW + timedelta(seconds=1))
    monkeypatch.setattr(
        source,
        "_run_child",
        lambda **_kw: (expected.model_dump_json().encode(), 0),
    )
    with pytest.raises(source.CollectionRejected):
        source.collect_bounded()


def test_child_does_not_emit_a_forged_instance_or_oversize_json(monkeypatch):
    expected = bundle()
    output = io.StringIO()
    monkeypatch.setattr(child.sys, "stdout", output)
    monkeypatch.setattr(
        child, "collect", lambda: expected.model_copy(update={"reports": expected.reports[::-1]})
    )
    assert child.main() == 1
    assert json.loads(output.getvalue()) == {"error": "FUND_CASH_COLLECTION_FAILED"}
    monkeypatch.setattr(child, "collect", lambda: expected)
    monkeypatch.setattr(child, "MAX_PROTOCOL_BYTES", 1)
    output.seek(0)
    output.truncate(0)
    assert child.main() == 1
    assert json.loads(output.getvalue()) == {"error": "FUND_CASH_COLLECTION_PROTOCOL_INVALID"}


def test_child_scrubs_mutated_exception_codes_instead_of_trusting_the_object(monkeypatch):
    error = source.CollectionRejected()
    error.code = "private source URL"

    def fail():
        raise error

    monkeypatch.setattr(child, "collect", fail)
    output = io.StringIO()
    monkeypatch.setattr(child.sys, "stdout", output)
    assert child.main() == 1
    assert json.loads(output.getvalue()) == {"error": "FUND_CASH_COLLECTION_FAILED"}


@pytest.mark.parametrize("failure", [False, True], ids=["success", "error"])
def test_child_discards_runtime_prints_during_collection_validation_and_serialization(
    monkeypatch, failure
):
    expected = bundle()
    original_validate = child.CollectionBundle.model_validate
    original_dump = child.CollectionBundle.model_dump_json

    def noisy_collect():
        print("private-runtime-print")
        child.sys.stdout.flush()
        if failure:
            raise RuntimeError("private-runtime-error")
        return expected

    def noisy_validate(*args, **kwargs):
        print("private-validation-print")
        return original_validate(*args, **kwargs)

    def noisy_dump(self, *args, **kwargs):
        print("private-serialization-print")
        return original_dump(self, *args, **kwargs)

    monkeypatch.setattr(child, "collect", noisy_collect)
    monkeypatch.setattr(child.CollectionBundle, "model_validate", noisy_validate)
    monkeypatch.setattr(child.CollectionBundle, "model_dump_json", noisy_dump)
    output = io.StringIO()
    monkeypatch.setattr(child.sys, "stdout", output)
    assert child.main() == (1 if failure else 0)
    value = json.loads(output.getvalue())
    assert "private" not in output.getvalue()
    if failure:
        assert value == {"error": "FUND_CASH_COLLECTION_FAILED"}
    else:
        assert value["contract"] == "sse-fund-cash-collection/v1"


def test_child_runtime_import_prints_are_discarded_without_running_collection(monkeypatch):
    original_import = builtins.__import__

    def noisy_import(name, *args, **kwargs):
        if name == "laicai.market.providers.sse_fund_cash_collection":
            print("private-runtime-import-print")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", noisy_import)
    output = io.StringIO()
    monkeypatch.setattr(child.sys, "stdout", output)
    scope = runpy.run_path(child.__file__, run_name="source_child_import_only")
    assert callable(scope["main"]) and output.getvalue() == ""


def test_parent_reparse_and_admission_share_the_original_deadline(monkeypatch):
    expected = bundle()
    clock, calls = SimpleNamespace(now=0), []
    timestamps = iter([NOW, NOW + timedelta(seconds=1)])
    monkeypatch.setattr(source.time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(source, "utc_now", lambda: next(timestamps))

    def run(**options):
        calls.append(options)
        return expected.model_dump_json().encode(), 0

    original_validate = source.CollectionBundle.model_validate_json

    def slow_admission(*args, **kwargs):
        result = original_validate(*args, **kwargs)
        clock.now = 55
        return result

    monkeypatch.setattr(source, "_run_child", run)
    monkeypatch.setattr(source.CollectionBundle, "model_validate_json", slow_admission)
    with pytest.raises(source.CollectionRejected, match="^FUND_CASH_COLLECTION_TIMEOUT$"):
        source.collect_bounded()
    assert calls == [{"deadline": 55, "started_at": NOW.isoformat()}]
    assert source._QUARANTINE is None


def test_ipc_close_time_counts_against_total_budget_after_confirmed_child_exit(
    parent_process, monkeypatch
):
    original_file = source.tempfile.TemporaryFile

    @contextmanager
    def delayed_close(*args, **kwargs):
        with original_file(*args, **kwargs) as output:
            yield output
        parent_process.clock.now = 55

    monkeypatch.setattr(source.tempfile, "TemporaryFile", delayed_close)
    monkeypatch.setattr(source, "utc_now", lambda: NOW)
    with pytest.raises(source.CollectionRejected, match="^FUND_CASH_COLLECTION_TIMEOUT$"):
        source.collect_bounded()
    assert source._QUARANTINE is None and parent_process.captured["stdout"].closed


def test_bootstrap_imports_fixed_checkout_without_running_child_or_editable_pth(
    monkeypatch, capsys
):
    original_import = builtins.__import__
    monkeypatch.setattr(sys, "path", list(sys.path))
    forbidden = Mock(side_effect=AssertionError("Import only; do not collect"))
    monkeypatch.setattr(child, "main", forbidden)

    def noisy_import(name, *args, **kwargs):
        if name == "laicai.market.providers._sse_fund_cash_child":
            print("PRIVATE-RUNTIME-IMPORT")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", noisy_import)
    packages = str(Path(sysconfig.get_path("purelib")).resolve())
    assert bootstrap._load_main(packages) is forbidden
    forbidden.assert_not_called()
    assert sys.path[:2] == [str(Path(source.__file__).resolve().parents[3]), packages]
    assert capsys.readouterr() == ("", "")
    assert "addsitedir" not in Path(bootstrap.__file__).read_text(encoding="utf-8")


@pytest.mark.parametrize("arguments", [[], ["relative/site-packages"], ["x", "extra"]])
def test_bootstrap_invalid_arguments_have_only_static_error(monkeypatch, capsys, arguments):
    monkeypatch.setattr(sys, "argv", [bootstrap.__file__, *arguments])
    assert bootstrap.main() == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"error": "FUND_CASH_COLLECTION_FAILED"}
    assert captured.err == ""


def test_bootstrap_runtime_failure_never_echoes_arbitrary_text(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", [bootstrap.__file__, "fixed-packages"])

    def failed(_packages):
        raise RuntimeError("PRIVATE-IMPORT-FAILURE")

    monkeypatch.setattr(bootstrap, "_load_main", failed)
    assert bootstrap.main() == 1
    captured = capsys.readouterr()
    assert captured.out == '{"error":"FUND_CASH_COLLECTION_FAILED"}' and captured.err == ""
