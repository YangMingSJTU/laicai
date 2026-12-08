"""Source-only runner boundaries with synthetic HTML and no native processes."""

import builtins
import importlib.util
import json
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import accept_moutai_announcements as runner
import pytest
from laicai.market.providers import moutai_announcement_collection as source
from laicai.market.providers import moutai_announcement_listing as listing

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = "private runtime text must not be retained"


@pytest.fixture(scope="module")
def bundle():
    spec = importlib.util.spec_from_file_location(
        "synthetic_moutai_listing", ROOT / "backend/tests/test_moutai_announcement_listing.py"
    )
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    rounds = []
    for number in (1, 2):
        rounds.append(
            tuple(
                source.ListingFrame(
                    raw_utf8=helper.html(
                        page, total=361, extra=f"<!--synthetic round {number}-->"
                    ).decode("utf-8"),
                    source_url=source.listing_url(page),
                    page=page,
                    received_at=f"2026-10-24T02:00:0{number}.1234567Z",
                )
                for page in range(1, 26)
            )
        )
    return source.CollectionBundle(
        contract=source.CONTRACT,
        round_one=rounds[0],
        round_two=rounds[1],
        started_at="2026-10-24T02:00:00Z",
        completed_at="2026-10-24T02:00:03Z",
    )


@pytest.fixture
def controlled(tmp_path, monkeypatch, bundle):
    hashes = runner._code_hashes(ROOT)
    for relative in hashes:
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / relative).read_bytes())
    monkeypatch.setattr(
        runner, "__file__", str(tmp_path / "scripts/accept_moutai_announcements.py")
    )
    expected = tmp_path / "backend/src/laicai/market/providers"
    monkeypatch.setattr(source, "__file__", str(expected / "moutai_announcement_collection.py"))
    monkeypatch.setattr(
        listing.parse_listing_page,
        "__code__",
        listing.parse_listing_page.__code__.replace(
            co_filename=str(expected / "moutai_announcement_listing.py")
        ),
    )
    state = SimpleNamespace(
        bundle=bundle, calls=0, handle_count=1, returncode=0, failure=None, poll_failure=None
    )

    class Handle:
        pid = 24680

        def poll(self):
            if state.poll_failure is not None:
                raise state.poll_failure
            return state.returncode

    def native(*args, **kwargs):
        return Handle()

    monkeypatch.setattr(runner.subprocess, "Popen", native)
    monkeypatch.setattr(source, "build_opener", lambda *args: pytest.fail("no network allowed"))

    def collect():
        state.calls += 1
        for _ in range(state.handle_count):
            runner.subprocess.Popen(["synthetic-only"])
        print(PRIVATE)
        if state.failure is not None:
            raise state.failure
        return state.bundle

    monkeypatch.setattr(source, "collect_bounded", collect)
    state.native = native
    state.root = tmp_path
    state.expected_hashes = hashes

    def result():
        folders = list((tmp_path / "artifacts").iterdir())
        assert len(folders) == 1 and folders[0].is_dir()
        return folders[0], json.loads((folders[0] / "receipt.json").read_bytes())

    state.result = result
    return state


@pytest.mark.parametrize("arguments,exit_code", [([], 2), (["--help"], 0), (["--unknown"], 2)])
def test_without_explicit_run_no_source_import_or_artifact_allocation(
    monkeypatch, arguments, exit_code
):
    monkeypatch.setattr(runner.uuid, "uuid4", lambda: pytest.fail("must not allocate"))
    monkeypatch.setattr(runner, "_code_hashes", lambda root: pytest.fail("must not read source"))
    monkeypatch.setattr(source, "collect_bounded", lambda: pytest.fail("must not collect"))
    with pytest.raises(SystemExit) as error:
        runner.main(arguments)
    assert error.value.code == exit_code


def test_one_normal_collection_saves_every_actual_raw_body_and_receipt(controlled, capsys):
    assert runner.main(["--run"]) == 0
    folder, receipt = controlled.result()
    assert controlled.calls == 1
    assert runner.subprocess.Popen is controlled.native
    assert receipt["status"] == "two_stable_rounds" and receipt["runner_exit"] == 0
    assert receipt["database_access"] is False
    assert receipt["financial_coverage_admitted"] is False
    assert (receipt["total_records"], receipt["total_pages"]) == (361, 25)
    assert receipt["code_hashes"] == controlled.expected_hashes
    assert receipt["collector_seconds"] >= 0 and receipt["setup_seconds"] >= 0
    assert len(receipt["children"]) == 1
    assert receipt["children"][0]["pid"] == 24680
    assert receipt["children"][0]["returncode"] == 0
    files = {record["path"]: record for record in receipt["files"]}
    assert len(files) == 52
    assert len(list(folder.iterdir())) == 53
    for name, record in files.items():
        raw = (folder / name).read_bytes()
        assert record["bytes"] == len(raw)
        assert record["sha256"] == sha256(raw).hexdigest()
        assert PRIVATE.encode() not in raw
    for number, frames in enumerate((controlled.bundle.round_one, controlled.bundle.round_two), 1):
        for frame in frames:
            name = f"round-{number}-page-{frame.page:02d}.html"
            assert (folder / name).read_bytes() == frame.raw_utf8.encode("utf-8")
            assert files[name]["received_at"] == frame.received_at
            assert files[name]["source_url"] == frame.source_url
            assert (files[name]["round"], files[name]["page"]) == (number, frame.page)
    rows = json.loads((folder / "rows.json").read_bytes())
    assert len(rows) == 361 and len({row["article_id"] for row in rows}) == 361
    assert receipt["child_started_at"] == controlled.bundle.started_at
    assert receipt["child_completed_at"] == controlled.bundle.completed_at
    output = capsys.readouterr()
    assert PRIVATE not in output.out + output.err
    assert json.loads(output.out) == {
        "status": "two_stable_rounds",
        "artifact": str(folder),
        "exit": 0,
    }


@pytest.mark.parametrize("returncode", [None, -1, 1, 124, False, True, 0.0, "0"])
def test_success_requires_exact_native_integer_zero(controlled, returncode):
    controlled.returncode = returncode
    assert runner.main(["--run"]) == 1
    _, receipt = controlled.result()
    assert receipt["status"] == "failed"
    assert receipt["error"] == "CHILD_EXIT_NOT_SUCCESSFUL"
    assert runner.subprocess.Popen is controlled.native


@pytest.mark.parametrize("count", [0, 2])
def test_success_requires_one_observed_original_handle(controlled, count):
    controlled.handle_count = count
    assert runner.main(["--run"]) == 1
    _, receipt = controlled.result()
    assert receipt["status"] == "failed" and len(receipt["children"]) == count


@pytest.mark.parametrize("secondary", [None, OSError(PRIVATE), KeyboardInterrupt(), SystemExit(0)])
def test_primary_cleanup_unknown_survives_poll_failure_or_later_zero(controlled, secondary):
    controlled.failure = source.CollectionCleanupUnconfirmed(child_pid=24680)
    controlled.poll_failure = secondary
    assert runner.main(["--run"]) == 1
    folder, receipt = controlled.result()
    assert controlled.calls == 1
    assert receipt["status"] == "child_exit_unconfirmed"
    assert receipt["error"] == "MOUTAI_ANNOUNCEMENT_COLLECTION_CLEANUP_UNCONFIRMED"
    assert receipt["runner_exit"] == 1
    assert PRIVATE not in (folder / "receipt.json").read_text(encoding="utf-8")
    assert runner.subprocess.Popen is controlled.native


@pytest.mark.parametrize("failure", [ValueError(PRIVATE), KeyboardInterrupt(), SystemExit(0)])
def test_runtime_failure_is_static_and_never_upgraded_by_child_zero(controlled, failure):
    controlled.failure = failure
    assert runner.main(["--run"]) == 1
    folder, receipt = controlled.result()
    assert receipt["status"] == "failed" and receipt["error"] == "ACCEPTANCE_FAILED"
    assert PRIVATE not in (folder / "receipt.json").read_text(encoding="utf-8")


def test_source_rejection_code_is_closed_even_if_exception_is_polluted(controlled):
    controlled.failure = source.CollectionRejected()
    controlled.failure.code = PRIVATE
    assert runner.main(["--run"]) == 1
    folder, receipt = controlled.result()
    assert receipt["status"] == "failed"
    assert PRIVATE not in (folder / "receipt.json").read_text(encoding="utf-8")


@pytest.mark.parametrize("unknown", [False, True])
def test_changed_checkout_cannot_pass_or_replace_primary_unknown(controlled, monkeypatch, unknown):
    original = runner._code_hashes
    calls = 0

    def changed(root):
        nonlocal calls
        calls += 1
        hashes = original(root)
        return hashes if calls == 1 else {**hashes, "synthetic-change": "0" * 64}

    monkeypatch.setattr(runner, "_code_hashes", changed)
    if unknown:
        controlled.failure = source.CollectionCleanupUnconfirmed()
    assert runner.main(["--run"]) == 1
    _, receipt = controlled.result()
    assert receipt["status"] == ("child_exit_unconfirmed" if unknown else "failed")
    assert receipt["error"] == (
        "MOUTAI_ANNOUNCEMENT_COLLECTION_CLEANUP_UNCONFIRMED"
        if unknown
        else "SOURCE_CHANGED_DURING_RUN"
    )


def test_secondary_code_read_failure_cannot_replace_original_cleanup_unknown(
    controlled, monkeypatch
):
    original = runner._code_hashes
    calls = 0

    def unreadable(root):
        nonlocal calls
        calls += 1
        if calls > 1:
            raise OSError(PRIVATE)
        return original(root)

    monkeypatch.setattr(runner, "_code_hashes", unreadable)
    controlled.failure = source.CollectionCleanupUnconfirmed()
    assert runner.main(["--run"]) == 1
    folder, receipt = controlled.result()
    assert receipt["status"] == "child_exit_unconfirmed" and receipt["runner_exit"] == 1
    assert receipt["error"] == "MOUTAI_ANNOUNCEMENT_COLLECTION_CLEANUP_UNCONFIRMED"
    assert PRIVATE not in (folder / "receipt.json").read_text(encoding="utf-8")


def test_wrong_runtime_source_path_rejects_before_collect(controlled, monkeypatch):
    monkeypatch.setattr(source, "__file__", str(controlled.root / "foreign-source.py"))
    assert runner.main(["--run"]) == 1
    _, receipt = controlled.result()
    assert controlled.calls == 0 and receipt["status"] == "failed"


def test_runtime_import_failure_still_seals_static_failure(controlled, monkeypatch, capsys):
    native_import = builtins.__import__

    def reject(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "laicai.market.providers" and "moutai_announcement_collection" in fromlist:
            print(PRIVATE)
            raise OSError(PRIVATE)
        return native_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", reject)
    assert runner.main(["--run"]) == 1
    folder, receipt = controlled.result()
    assert controlled.calls == 0 and receipt["error"] == "RUNTIME_IMPORT_FAILED"
    assert runner.subprocess.Popen is controlled.native
    assert PRIVATE not in (folder / "receipt.json").read_text(encoding="utf-8")
    captured = capsys.readouterr()
    assert PRIVATE not in captured.out + captured.err


def test_parent_independently_reparses_raw_html_before_sealing_success(controlled):
    bad = controlled.bundle.round_two[-1].model_copy(update={"raw_utf8": "not a directory"})
    controlled.bundle = controlled.bundle.model_copy(
        update={"round_two": (*controlled.bundle.round_two[:-1], bad)}
    )
    assert runner.main(["--run"]) == 1
    _, receipt = controlled.result()
    assert receipt["status"] == "failed" and receipt["runner_exit"] == 1
