"""Public-only publication boundaries. Git mutations use new temporary local repos only."""

import importlib.util
import json
import os
import shutil
import subprocess
from email.message import Message
from pathlib import Path
from types import SimpleNamespace

import pytest

SOURCE = Path(__file__).with_name("publish_monitor_pages.py")
SPEC = importlib.util.spec_from_file_location("monitor_publisher", SOURCE)
publisher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(publisher)
ORIGIN = "https://legion2022.tail01ae2e.ts.net"
USER = {"login": "test-author", "id": 123}
PRIVATE = "TEST_PRIVATE_CANARY_NEVER_PUBLISH"


def site(path):
    path.mkdir(parents=True)
    (path / "assets").mkdir()
    (path / "index.html").write_text('<script src="/laicai/assets/main.js"></script>')
    (path / "assets/main.js").write_text('document.title="public monitor";')
    (path / ".nojekyll").write_bytes(b"")
    (path / "public-monitor-config.json").write_text(
        json.dumps(
            {
                "contract": "public-monitor-config/v1",
                "public_api_origin": ORIGIN,
                "expected_host": "legion2022.tail01ae2e.ts.net",
                "base_path": "/laicai/",
            }
        )
    )
    return path


def seal(path):
    return publisher.seal_assets(path, ORIGIN, publisher.validate_api_origin(ORIGIN))


@pytest.mark.parametrize("name", [".env", "data.json", "assets/source.csv", "assets/main.js.map"])
def test_only_reviewed_static_files_can_be_sealed(tmp_path, name):
    output = site(tmp_path / "site")
    (output / name).write_text(PRIVATE)
    with pytest.raises(publisher.PublishRejected, match="PUBLIC_BUILD_FILE_REJECTED"):
        seal(output)


def test_hardlinked_asset_and_windows_junction_are_rejected_before_read(tmp_path, monkeypatch):
    output = site(tmp_path / "site")
    secret = tmp_path / "private"
    secret.write_text(PRIVATE)
    (output / "assets/main.js").unlink()
    os.link(secret, output / "assets/main.js")
    with pytest.raises(publisher.PublishRejected, match="PUBLIC_BUILD_FILE_REJECTED"):
        seal(output)
    monkeypatch.setattr(Path, "is_junction", lambda path: path == output / "assets")
    with pytest.raises(publisher.PublishRejected, match="PUBLIC_BUILD_LINK_REJECTED"):
        seal(output)


def test_changed_sealed_bytes_never_reach_git(tmp_path, monkeypatch):
    output = site(tmp_path / "site")
    files = seal(output)
    (output / "assets/main.js").write_text(PRIVATE)
    monkeypatch.setattr(publisher, "run", lambda *a, **k: pytest.fail("Git must not run"))
    with pytest.raises(publisher.PublishRejected, match="PUBLIC_BUILD_CHANGED"):
        publisher.push_assets(tmp_path, tmp_path, output, files, USER)


def test_duplicate_config_keys_cannot_hide_private_values_in_public_bytes(tmp_path):
    output = site(tmp_path / "site")
    config = output / "public-monitor-config.json"
    config.write_text('{"public_api_origin":"' + PRIVATE + '",' + config.read_text()[1:])
    with pytest.raises(publisher.PublishRejected, match="PUBLIC_BUILD_CONFIG_MISSING"):
        seal(output)


def test_child_environment_drops_git_redirection_secrets_and_unrelated_vite(monkeypatch):
    for key in (
        "GIT_DIR",
        "GIT_INDEX_FILE",
        "GIT_WORK_TREE",
        "GIT_CONFIG_COUNT",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "TS_AUTHKEY",
        "LAICAI_DATABASE_URL",
        "VITE_SECRET",
    ):
        monkeypatch.setenv(key, PRIVATE)
    result = publisher.clean_environment()
    assert PRIVATE not in result.values()
    assert "PATH" in {key.upper() for key in result}


def git(directory, *arguments, env):
    result = subprocess.run(
        ["git", *arguments], cwd=directory, env=env, capture_output=True, check=False
    )
    assert result.returncode == 0, "Temporary local Git fixture failed"
    return result.stdout.decode().strip()


@pytest.fixture
def repositories(tmp_path, monkeypatch):
    if not shutil.which("git"):
        pytest.skip("Git is required for local publication isolation checks")
    empty_config = tmp_path / "empty.gitconfig"
    empty_config.write_text("")
    clean = publisher.clean_environment
    env = clean() | {
        "GIT_CONFIG_GLOBAL": str(empty_config),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    monkeypatch.setattr(publisher, "clean_environment", lambda: env.copy())
    root = tmp_path / "workspace"
    root.mkdir()
    git(root, "init", "--quiet", env=env)
    (root / "tracked.txt").write_text("original")
    git(root, "add", "tracked.txt", env=env)
    git(root, "commit", "-qm", "Original workspace", env=env)
    (root / "tracked.txt").write_text("uncommitted user change")
    (root / "private.env").write_text(PRIVATE)
    bare = tmp_path / "remote.git"
    git(root, "init", "--bare", "--quiet", str(bare), env=env)
    monkeypatch.setattr(publisher, "REMOTE", bare.as_uri())
    return SimpleNamespace(root=root, bare=bare, env=env, path=tmp_path)


def test_actual_local_push_contains_only_assets_and_preserves_workspace_and_parent(
    repositories, monkeypatch
):
    case = repositories
    index = (case.root / ".git/index").read_bytes()
    before = git(case.root, "status", "--porcelain", env=case.env)
    for key, value in {
        "GIT_DIR": str(case.root / ".git"),
        "GIT_INDEX_FILE": str(case.root / ".git/index"),
        "GIT_WORK_TREE": str(case.root),
    }.items():
        monkeypatch.setenv(key, value)
    commits = []
    for sequence in (1, 2):
        work = case.path / f"attempt-{sequence}"
        work.mkdir()
        output = site(work / "site")
        (output / "assets/main.js").write_text(f"document.title='publication-{sequence}';")
        files = seal(output)
        commits.append(publisher.push_assets(case.root, work, output, files, USER))
        names = git(
            case.bare, "ls-tree", "-r", "--name-only", "gh-pages", env=case.env
        ).splitlines()
        assert set(names) == set(files)
        assert PRIVATE not in git(case.bare, "show", "gh-pages:assets/main.js", env=case.env)
        assert (
            json.loads((work / "push-attempt.json").read_text())["status"] == "pushed_ref_confirmed"
        )
    assert git(case.bare, "show", "-s", "--format=%P", commits[1], env=case.env) == commits[0]
    assert (case.root / ".git/index").read_bytes() == index
    assert git(case.root, "status", "--porcelain", env=case.env) == before


def test_existing_unowned_pages_branch_is_not_overwritten(repositories):
    case = repositories
    git(case.root, "push", str(case.bare), "HEAD:refs/heads/gh-pages", env=case.env)
    original = git(case.bare, "rev-parse", "gh-pages", env=case.env)
    work = case.path / "attempt"
    work.mkdir()
    output = site(work / "site")
    with pytest.raises(publisher.PublishRejected, match="EXISTING_PUBLIC_BRANCH_NOT_OWNED"):
        publisher.push_assets(case.root, work, output, seal(output), USER)
    assert git(case.bare, "rev-parse", "gh-pages", env=case.env) == original


def test_concurrent_remote_change_is_preserved_and_original_push_stays_unknown(repositories):
    case = repositories
    first_work = case.path / "first"
    first_work.mkdir()
    output = site(first_work / "site")
    first = publisher.push_assets(case.root, first_work, output, seal(output), USER)
    work = case.path / "second"
    work.mkdir()
    next_output = site(work / "site")
    concurrent = []

    def advance():
        tree = git(case.bare, "show", "-s", "--format=%T", first, env=case.env)
        changed = git(
            case.bare, "commit-tree", tree, "-p", first, "-m", "Concurrent owner", env=case.env
        )
        git(case.bare, "update-ref", "refs/heads/gh-pages", changed, first, env=case.env)
        concurrent.append(changed)

    with pytest.raises(publisher.PublishRejected, match="PUBLISH_COMMAND_FAILED"):
        publisher.push_assets(
            case.root, work, next_output, seal(next_output), USER, pre_push=advance
        )
    proof = json.loads((work / "push-attempt.json").read_text())
    assert proof["parent"] == first and proof["status"] == "push_outcome_unconfirmed"
    assert proof["commit"] != concurrent[0]
    assert git(case.bare, "rev-parse", "gh-pages", env=case.env) == concurrent[0]


def test_lost_success_response_retains_exact_original_push_commit(repositories, monkeypatch):
    case = repositories
    work = case.path / "unknown-push"
    work.mkdir()
    output = site(work / "site")
    original_run = publisher.run

    def lost_response(arguments, **kwargs):
        result = original_run(arguments, **kwargs)
        if arguments[:2] == ["git", "push"]:
            raise publisher.PublishRejected("PUBLISH_COMMAND_FAILED")
        return result

    monkeypatch.setattr(publisher, "run", lost_response)
    with pytest.raises(publisher.PublishRejected):
        publisher.push_assets(case.root, work, output, seal(output), USER)
    proof = json.loads((work / "push-attempt.json").read_text())
    assert proof["status"] == "push_outcome_unconfirmed"
    assert git(case.bare, "rev-parse", "gh-pages", env=case.env) == proof["commit"]


def test_global_git_url_rewrite_cannot_redirect_publication(repositories):
    case = repositories
    global_config = case.env["GIT_CONFIG_GLOBAL"]
    foreign = (case.path / "foreign.git").as_uri()
    git(
        case.root,
        "config",
        "--file",
        global_config,
        f"url.{foreign}.insteadOf",
        publisher.REMOTE,
        env=case.env,
    )
    work = case.path / "rewritten"
    work.mkdir()
    output = site(work / "site")
    with pytest.raises(publisher.PublishRejected, match="PUBLICATION_REMOTE_REJECTED"):
        publisher.push_assets(case.root, work, output, seal(output), USER)


def headers():
    result = Message()
    for key, value in {
        "Content-Type": "application/json",
        "Cache-Control": "no-store",
        "Access-Control-Allow-Origin": publisher.PAGES_ORIGIN,
    }.items():
        result[key] = value
    return result


def empty_monitor():
    return {
        "contract": "intraday-monitor/v1",
        "checked_at": "2026-11-23T00:00:00+00:00",
        "quote_status": "unconfigured",
        "fresh_until": None,
        "poll_interval_seconds": 60,
        "source_id": None,
        "last_error_code": None,
        "instruments": [],
        "rules": [],
        "alerts": [],
        "alert_limit": 50,
        "has_more_alerts": False,
    }


@pytest.mark.parametrize("monitor_status", [200, 503])
def test_closed_unconfigured_public_endpoint_is_recorded_without_claiming_live_data(
    monkeypatch, monitor_status
):
    health = {"contract": "public-monitor-health/v1", "status": "unconfigured", "read_only": True}
    monitor = (
        empty_monitor()
        if monitor_status == 200
        else {
            "detail": {
                "code": "PUBLIC_MONITOR_DATABASE_NOT_CONFIGURED",
                "message": "公开监控暂不可读取。",
            }
        }
    )
    responses = iter([(200, headers(), health), (monitor_status, headers(), monitor)])
    monkeypatch.setattr(publisher, "request_json", lambda *a, **k: next(responses))
    result = publisher.public_preflight(ORIGIN)
    assert result["monitor_status"] == (
        "data_not_configured" if monitor_status == 200 else "database_not_configured"
    )
    assert result["read_only"] is True


@pytest.mark.parametrize(
    "bad", ["cors", "credentials", "health", "private", "unknown503", "test-data"]
)
def test_preflight_rejects_unknown_public_surfaces_and_test_identity(monkeypatch, bad):
    health = {"contract": "public-monitor-health/v1", "status": "alive", "read_only": True}
    monitor, response_headers, status = empty_monitor(), headers(), 200
    if bad == "cors":
        del response_headers["Access-Control-Allow-Origin"]
    elif bad == "credentials":
        response_headers["Access-Control-Allow-Credentials"] = "true"
    elif bad == "health":
        health["read_only"] = False
    elif bad == "private":
        monitor["database_url"] = PRIVATE
    elif bad == "unknown503":
        status, monitor = 503, {"detail": {"code": PRIVATE}}
    else:
        monitor["instruments"] = [{"instrument_id": "TEST:PRIVATE"}]
    responses = iter([(200, response_headers, health), (status, headers(), monitor)])
    monkeypatch.setattr(publisher, "request_json", lambda *a, **k: next(responses))
    with pytest.raises(publisher.PublishRejected):
        publisher.public_preflight(ORIGIN)


@pytest.mark.parametrize("bad", [None, "cadence", "policy", "availability", "clock", "private"])
def test_five_minute_preflight_keeps_time_policy_and_closed_surface(monkeypatch, bad):
    monitor = empty_monitor() | {
        "contract": "intraday-monitor/v2",
        "collection_interval_seconds": 300,
        "time_policy": "five-minute-snapshot/v1",
        "last_success_at": None,
        "next_expected_check_at": None,
        "snapshot_expires_at": None,
        "availability": "unconfigured",
    }
    if bad == "cadence":
        monitor["collection_interval_seconds"] = 60
    elif bad == "policy":
        monitor["time_policy"] = "minute-monitor/v1"
    elif bad == "availability":
        monitor["availability"] = []
    elif bad == "clock":
        monitor["last_success_at"] = "2026-11-24T08:00:00+08:00"
    elif bad == "private":
        monitor["database_url"] = PRIVATE
    health = {"contract": "public-monitor-health/v1", "status": "unconfigured", "read_only": True}
    responses = iter([(200, headers(), health), (200, headers(), monitor)])
    monkeypatch.setattr(publisher, "request_json", lambda *a, **k: next(responses))
    if bad:
        with pytest.raises(publisher.PublishRejected, match="PUBLIC_API_MONITOR_INVALID"):
            publisher.public_preflight(ORIGIN)
    else:
        assert publisher.public_preflight(ORIGIN)["monitor_status"] == "data_not_configured"


def test_redirect_handler_never_forwards_authorization_and_errors_are_static(monkeypatch):
    handler = publisher.NoRedirect()
    assert (
        handler.redirect_request(None, None, 302, "redirect", {}, "https://foreign.invalid") is None
    )
    monkeypatch.setattr(
        publisher.urllib.request,
        "build_opener",
        lambda *a: SimpleNamespace(open=lambda *a, **k: (_ for _ in ()).throw(ValueError(PRIVATE))),
    )
    with pytest.raises(publisher.PublishRejected) as error:
        publisher.github(PRIVATE, "/user")
    assert str(error.value) == "PUBLICATION_HTTP_UNCONFIRMED" and PRIVATE not in str(error.value)


def main_boundary(tmp_path, monkeypatch, *, pages=None, post_error=False):
    root = tmp_path / "workspace"
    (root / "scripts").mkdir(parents=True)
    monkeypatch.setattr(publisher, "__file__", str(root / "scripts/publish_monitor_pages.py"))
    monkeypatch.setattr(publisher.shutil, "which", lambda _: "npm-test")

    def build(arguments, **kwargs):
        assert PRIVATE not in kwargs["env"].values()
        site(Path(arguments[-1]))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(publisher.subprocess, "run", build)
    monkeypatch.setattr(publisher, "credential", lambda _: PRIVATE)
    monkeypatch.setattr(
        publisher, "public_preflight", lambda _: {"monitor_status": "data_not_configured"}
    )
    calls = []
    configured = {
        "source": {"branch": "gh-pages", "path": "/"},
        "build_type": "legacy",
        "cname": None,
        "html_url": publisher.PAGES_ORIGIN + publisher.BASE_PATH,
    }

    def api(secret, path, method="GET", body=None, **_kwargs):
        assert secret == PRIVATE
        calls.append((method, path))
        if path == "/user":
            return USER
        if not path.endswith("/pages"):
            return {
                "full_name": publisher.REPOSITORY,
                "private": False,
                "archived": False,
                "permissions": {"admin": True, "push": True},
            }
        if method == "POST":
            if post_error:
                raise publisher.PublishRejected("GITHUB_REQUEST_FAILED")
            return configured
        return pages

    monkeypatch.setattr(publisher, "github", api)
    pushes = []

    def push(*args, pre_push=None):
        pre_push()
        pushes.append(args)
        return "a" * 40

    monkeypatch.setattr(publisher, "push_assets", push)
    return root, calls, pushes, configured


def test_build_only_never_looks_up_credentials_or_calls_network(tmp_path, monkeypatch):
    root, calls, pushes, _ = main_boundary(tmp_path, monkeypatch)
    for name in ("credential", "public_preflight", "github"):
        monkeypatch.setattr(publisher, name, lambda *a, **k: pytest.fail("Build must stay local"))
    assert publisher.main(["--api-origin", ORIGIN]) == 0
    receipt = json.loads(next(root.rglob("publication.json")).read_text())
    assert receipt["status"] == "built_only" and not calls and not pushes


def test_existing_pages_configuration_is_never_patched_or_adopted(tmp_path, monkeypatch):
    _, calls, pushes, _ = main_boundary(tmp_path, monkeypatch, pages={"source": {"branch": "main"}})
    with pytest.raises(publisher.PublishRejected, match="EXISTING_PAGES_CONFIGURATION_DIFFERS"):
        publisher.main(["--api-origin", ORIGIN, "--publish"])
    assert not pushes and all(method == "GET" for method, _ in calls)


def test_failed_pages_creation_keeps_original_pushed_commit_receipt(tmp_path, monkeypatch):
    root, calls, pushes, _ = main_boundary(tmp_path, monkeypatch, post_error=True)
    with pytest.raises(publisher.PublishRejected, match="GITHUB_REQUEST_FAILED"):
        publisher.main(["--api-origin", ORIGIN, "--publish"])
    receipt = json.loads(next(root.rglob("publication.json")).read_text())
    assert receipt["status"] == "assets_pushed_pages_unconfirmed" and receipt["commit"] == "a" * 40
    assert len(pushes) == 1 and sum(method == "POST" for method, _ in calls) == 1
    assert PRIVATE not in next(root.rglob("publication.json")).read_text()


def test_failed_public_preflight_keeps_built_only_without_touching_credentials(
    tmp_path, monkeypatch
):
    root, calls, pushes, _ = main_boundary(tmp_path, monkeypatch)

    def fail(_):
        raise publisher.PublishRejected("PUBLIC_API_CORS_INVALID")

    monkeypatch.setattr(publisher, "public_preflight", fail)
    monkeypatch.setattr(
        publisher, "credential", lambda _: pytest.fail("Preflight must precede credentials")
    )
    with pytest.raises(publisher.PublishRejected, match="PUBLIC_API_CORS_INVALID"):
        publisher.main(["--api-origin", ORIGIN, "--publish"])
    receipt = json.loads(next(root.rglob("publication.json")).read_text())
    assert receipt["status"] == "built_only" and receipt["preflight_status"] == "unconfirmed"
    assert not calls and not pushes


def test_matching_existing_pages_are_not_reconfigured(tmp_path, monkeypatch):
    root, calls, pushes, configured = main_boundary(tmp_path, monkeypatch)
    original_api = publisher.github

    def existing(secret, path, method="GET", body=None, **kwargs):
        if path.endswith("/pages"):
            assert method == "GET"
            calls.append((method, path))
            return configured
        return original_api(secret, path, method, body, **kwargs)

    monkeypatch.setattr(publisher, "github", existing)
    assert publisher.main(["--api-origin", ORIGIN, "--publish"]) == 0
    receipt = json.loads(next(root.rglob("publication.json")).read_text())
    assert receipt["status"] == "pages_configured_deployment_pending"
    assert receipt["preflight"]["monitor_status"] == "data_not_configured"
    assert len(pushes) == 1 and all(method == "GET" for method, _ in calls)


def pages_read_sequence(monkeypatch, calls, responses):
    original_api = publisher.github
    remaining = iter(responses)

    def api(secret, path, method="GET", body=None, **kwargs):
        if path.endswith("/pages") and method == "GET":
            calls.append((method, path))
            result = next(remaining)
            if isinstance(result, Exception):
                raise result
            return result
        return original_api(secret, path, method, body, **kwargs)

    monkeypatch.setattr(publisher, "github", api)


def test_push_created_matching_pages_are_confirmed_without_a_creation_request(
    tmp_path, monkeypatch
):
    root, calls, pushes, configured = main_boundary(tmp_path, monkeypatch)
    pages_read_sequence(monkeypatch, calls, [None, None, configured])
    assert publisher.main(["--api-origin", ORIGIN, "--publish"]) == 0
    receipt = json.loads(next(root.rglob("publication.json")).read_text())
    assert receipt["status"] == "pages_configured_deployment_pending"
    assert "pages_creation" not in receipt
    assert receipt["pages_confirmation"] == {
        "status": "configuration_confirmed",
        "phase": "after_push",
        "method": "GET",
        "configuration": configured,
    }
    assert len(pushes) == 1 and all(method == "GET" for method, _ in calls)


def test_unknown_creation_stays_unknown_after_a_separate_matching_confirmation(
    tmp_path, monkeypatch
):
    root, calls, pushes, configured = main_boundary(tmp_path, monkeypatch, post_error=True)
    pages_read_sequence(monkeypatch, calls, [None, None, None, configured])
    original_api = publisher.github
    attempted = []

    def inspect_receipt_before_creation(secret, path, method="GET", body=None, **kwargs):
        if method == "POST":
            persisted = json.loads(next(root.rglob("publication.json")).read_text())
            assert persisted["status"] == "assets_pushed_pages_unconfirmed"
            assert persisted["pages_creation"] == {"status": "outcome_unconfirmed"}
            attempted.append(True)
        elif path.endswith("/pages") and attempted:
            persisted = json.loads(next(root.rglob("publication.json")).read_text())
            assert persisted["pages_creation"] == {"status": "outcome_unconfirmed"}
            assert persisted["pages_confirmation"] == {
                "status": "unconfirmed",
                "phase": "after_creation_error",
            }
        return original_api(secret, path, method, body, **kwargs)

    monkeypatch.setattr(publisher, "github", inspect_receipt_before_creation)
    assert publisher.main(["--api-origin", ORIGIN, "--publish"]) == 0
    receipt = json.loads(next(root.rglob("publication.json")).read_text())
    assert receipt["status"] == "pages_configured_deployment_pending"
    assert receipt["commit"] == "a" * 40
    assert receipt["pages_creation"] == {"status": "outcome_unconfirmed"}
    assert receipt["pages_confirmation"] == {
        "status": "configuration_confirmed",
        "phase": "after_creation_error",
        "method": "GET",
        "configuration": configured,
    }
    assert len(pushes) == 1
    assert attempted == [True]
    assert [method for method, path in calls if path.endswith("/pages")] == [
        "GET",
        "GET",
        "GET",
        "POST",
        "GET",
    ]
    assert PRIVATE not in next(root.rglob("publication.json")).read_text()


@pytest.mark.parametrize("confirmation", ["missing", "different", "unreadable"])
def test_unknown_creation_requires_one_independent_exact_configuration_read(
    tmp_path, monkeypatch, confirmation
):
    root, calls, pushes, configured = main_boundary(tmp_path, monkeypatch, post_error=True)
    result = {
        "missing": None,
        "different": configured | {"source": {"branch": "main", "path": "/"}},
        "unreadable": publisher.PublishRejected("PUBLICATION_HTTP_UNCONFIRMED"),
    }[confirmation]
    pages_read_sequence(monkeypatch, calls, [None, None, None, result])
    with pytest.raises(publisher.PublishRejected):
        publisher.main(["--api-origin", ORIGIN, "--publish"])
    receipt = json.loads(next(root.rglob("publication.json")).read_text())
    assert receipt["status"] == "assets_pushed_pages_unconfirmed"
    assert receipt["commit"] == "a" * 40
    assert receipt["pages_creation"] == {"status": "outcome_unconfirmed"}
    assert receipt["pages_confirmation"] == {
        "status": "unconfirmed",
        "phase": "after_creation_error",
    }
    assert len(pushes) == 1
    assert [method for method, path in calls if path.endswith("/pages")] == [
        "GET",
        "GET",
        "GET",
        "POST",
        "GET",
    ]


def test_different_pages_created_during_push_are_never_reconfigured(tmp_path, monkeypatch):
    root, calls, pushes, configured = main_boundary(tmp_path, monkeypatch)
    different = configured | {"cname": "foreign.example.invalid"}
    pages_read_sequence(monkeypatch, calls, [None, None, different])
    with pytest.raises(publisher.PublishRejected, match="EXISTING_PAGES_CONFIGURATION_DIFFERS"):
        publisher.main(["--api-origin", ORIGIN, "--publish"])
    receipt = json.loads(next(root.rglob("publication.json")).read_text())
    assert receipt["status"] == "assets_pushed_pages_unconfirmed"
    assert "pages_creation" not in receipt
    assert len(pushes) == 1 and all(method == "GET" for method, _ in calls)


def test_preexisting_pages_deleted_during_push_are_not_recreated(tmp_path, monkeypatch):
    root, calls, pushes, configured = main_boundary(tmp_path, monkeypatch)
    pages_read_sequence(monkeypatch, calls, [configured, configured, None])
    with pytest.raises(publisher.PublishRejected, match="EXISTING_PAGES_CONFIGURATION_DIFFERS"):
        publisher.main(["--api-origin", ORIGIN, "--publish"])
    receipt = json.loads(next(root.rglob("publication.json")).read_text())
    assert receipt["status"] == "assets_pushed_pages_unconfirmed"
    assert "pages_creation" not in receipt
    assert len(pushes) == 1 and all(method == "GET" for method, _ in calls)


def test_successful_creation_is_recorded_separately_from_an_unknown_response(tmp_path, monkeypatch):
    root, calls, pushes, configured = main_boundary(tmp_path, monkeypatch)
    assert publisher.main(["--api-origin", ORIGIN, "--publish"]) == 0
    receipt = json.loads(next(root.rglob("publication.json")).read_text())
    assert receipt["pages_creation"] == {"status": "response_confirmed"}
    assert receipt["pages_confirmation"] == {
        "status": "configuration_confirmed",
        "phase": "creation_response",
        "method": "POST",
        "configuration": configured,
    }
    assert len(pushes) == 1 and sum(method == "POST" for method, _ in calls) == 1
