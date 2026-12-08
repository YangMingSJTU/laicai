"""Build/publish only the public monitor assets; never stage this working tree.

GitHub credentials stay in memory via the existing Git credential helper.
Without --publish this command builds and seals a local preview only.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

REPOSITORY = "YangMingSJTU/laicai"
REMOTE = f"https://github.com/{REPOSITORY}.git"
PAGES_ORIGIN = "https://yangmingsjtu.github.io"
BASE_PATH = "/laicai/"
BRANCH = "gh-pages"
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 32 * 1024 * 1024
OS_ENV = {
    "SYSTEMROOT",
    "WINDIR",
    "SYSTEMDRIVE",
    "COMSPEC",
    "PATH",
    "PATHEXT",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "HOME",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "LANG",
    "LC_ALL",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
}


class PublishRejected(RuntimeError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def clean_environment():
    return {key: value for key, value in os.environ.items() if key.upper() in OS_ENV}


def closed_json(raw):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError
            value[key] = item
        return value

    return json.loads(
        raw, object_pairs_hook=unique, parse_constant=lambda _: (_ for _ in ()).throw(ValueError())
    )


def save_receipt(path, value):
    temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def unlinked(path):
    if any(part.is_symlink() or part.is_junction() for part in (path, *path.parents)):
        raise PublishRejected("PUBLIC_BUILD_LINK_REJECTED")


def allowed_asset(name):
    return name in {"index.html", "public-monitor-config.json", ".nojekyll"} or bool(
        re.fullmatch(r"assets/[A-Za-z0-9][A-Za-z0-9_.-]*\.(?:js|css|svg|png|webp|woff2|ico)", name)
    )


def asset_bytes(output):
    output = output.absolute()
    unlinked(output)
    assets, total = {}, 0
    for path in sorted(output.rglob("*")):
        unlinked(path)
        name = path.relative_to(output).as_posix()
        if path.is_dir():
            if name != "assets":
                raise PublishRejected("PUBLIC_BUILD_FILE_REJECTED")
            continue
        if not allowed_asset(name):
            raise PublishRejected("PUBLIC_BUILD_FILE_REJECTED")
        before = path.stat()
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or before.st_size > MAX_FILE_BYTES
        ):
            raise PublishRejected("PUBLIC_BUILD_FILE_REJECTED")
        with path.open("rb") as stream:
            raw = stream.read(MAX_FILE_BYTES + 1)
            opened = os.fstat(stream.fileno())
        after = path.stat()

        def identity(value):
            return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns

        total += len(raw)
        if (
            identity(before) != identity(opened)
            or identity(before) != identity(after)
            or len(raw) != before.st_size
            or total > MAX_TOTAL_BYTES
            or len(assets) >= 200
        ):
            raise PublishRejected("PUBLIC_BUILD_CHANGED")
        assets[name] = raw
    if not {"index.html", "public-monitor-config.json", ".nojekyll"} <= assets.keys():
        raise PublishRejected("PUBLIC_BUILD_CONFIG_MISSING")
    if assets[".nojekyll"] or not any(name.endswith(".js") for name in assets):
        raise PublishRejected("PUBLIC_BUILD_SCRIPT_MISSING")
    return assets


def request_json(url, *, headers, method="GET", body=None):
    request = urllib.request.Request(url, method=method, data=body, headers=headers)
    response = None
    try:
        opener = urllib.request.build_opener(NoRedirect())
        try:
            response = opener.open(request, timeout=30)
        except urllib.error.HTTPError as error:
            response = error
        if response.geturl() != url:
            raise ValueError
        raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024 or response.headers.get_content_type() != "application/json":
            raise ValueError

        def unique(pairs):
            value = {}
            for key, item in pairs:
                if key in value:
                    raise ValueError
                value[key] = item
            return value

        result = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
        )
        return response.code, response.headers, result
    except Exception:
        raise PublishRejected("PUBLICATION_HTTP_UNCONFIRMED") from None
    finally:
        if response is not None:
            response.close()


def admit_public_monitor(monitor):
    """Admit every nested field with the same parser shipped in the public UI."""
    root = Path(__file__).resolve().parents[1]
    node = shutil.which("node.exe" if os.name == "nt" else "node")
    if not node:
        raise PublishRejected("PUBLIC_MONITOR_PARSER_REQUIRED")
    try:
        body = json.dumps(monitor, ensure_ascii=True, allow_nan=False).encode("utf-8")
        if not 0 < len(body) <= 1024 * 1024:
            raise ValueError
        result = subprocess.run(
            [
                str(node),
                str(root / "scripts/validate_public_monitor_snapshot.mjs"),
                "--stdin",
                *(
                    {
                        "intraday-monitor/v2": ["--require-v2"],
                        "intraday-monitor/v3": ["--require-v3"],
                    }.get(monitor.get("contract"), [])
                ),
            ],
            input=body,
            cwd=root,
            env=clean_environment(),
            capture_output=True,
            check=False,
            timeout=10,
        )
        if result.returncode != 0 or result.stderr or not 0 < len(result.stdout) <= 8192:
            raise ValueError
        receipt = closed_json(result.stdout)
        if (
            type(receipt) is not dict
            or set(receipt)
            != {
                "contract",
                "monitor_contract",
                "quote_status",
                "availability",
                "instrument_count",
                "rule_count",
                "alert_count",
                "parser_sha256",
                "typescript_version",
                "earliest_active_until",
                "earliest_snapshot_expires_at",
            }
            or receipt["contract"] != "public-monitor-admission/v1"
            or receipt["monitor_contract"] != monitor["contract"]
            or receipt["quote_status"] != monitor["quote_status"]
            or receipt["availability"] != monitor.get("availability")
            or any(
                type(receipt[key]) is not int or receipt[key] != len(monitor[family])
                for key, family in (
                    ("instrument_count", "instruments"),
                    ("rule_count", "rules"),
                    ("alert_count", "alerts"),
                )
            )
            or receipt["parser_sha256"]
            != hashlib.sha256(
                (root / "frontend/src/monitor/monitor-contract.ts").read_bytes()
            ).hexdigest()
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", receipt["typescript_version"])
        ):
            raise ValueError
        return receipt
    except Exception:
        raise PublishRejected("PUBLIC_API_MONITOR_INVALID") from None


def public_preflight(origin):
    validate_api_origin(origin)
    admission = None
    results = []
    for path in ("/health", "/api/v1/monitor"):
        status, headers, body = request_json(
            origin + path,
            headers={
                "Origin": PAGES_ORIGIN,
                "Accept": "application/json",
                "User-Agent": "laicai-public-monitor-publisher",
            },
        )
        if (
            headers.get_all("Access-Control-Allow-Origin", []) != [PAGES_ORIGIN]
            or headers.get_all("Access-Control-Allow-Credentials", [])
            or headers.get_all("Set-Cookie", [])
            or "no-store"
            not in {x.strip().lower() for x in headers.get("Cache-Control", "").split(",")}
        ):
            raise PublishRejected("PUBLIC_API_CORS_INVALID")
        results.append((status, body))
    status, health = results[0]
    if (
        status != 200
        or type(health) is not dict
        or set(health) != {"contract", "status", "read_only"}
        or health["contract"] != "public-monitor-health/v1"
        or health["read_only"] is not True
        or type(health["status"]) is not str
        or health["status"] not in {"alive", "unconfigured"}
    ):
        raise PublishRejected("PUBLIC_API_IDENTITY_INVALID")
    status, monitor = results[1]
    if status == 503 and health["status"] == "unconfigured":
        if status != 503 or monitor != {
            "detail": {
                "code": "PUBLIC_MONITOR_DATABASE_NOT_CONFIGURED",
                "message": "公开监控暂不可读取。",
            }
        }:
            raise PublishRejected("PUBLIC_API_MONITOR_INVALID")
        availability = "database_not_configured"
    else:
        fields = {
            "contract",
            "checked_at",
            "quote_status",
            "fresh_until",
            "poll_interval_seconds",
            "source_id",
            "last_error_code",
            "instruments",
            "rules",
            "alerts",
            "alert_limit",
            "has_more_alerts",
        }
        version_two = type(monitor) is dict and monitor.get("contract") == "intraday-monitor/v2"
        version_three = type(monitor) is dict and monitor.get("contract") == "intraday-monitor/v3"
        if version_two or version_three:
            fields |= {
                "collection_interval_seconds",
                "time_policy",
                "last_success_at",
                "next_expected_check_at",
                "snapshot_expires_at",
                "availability",
            }
        if version_three:
            fields.add("max_future_skew_seconds")
        if (
            status != 200
            or type(monitor) is not dict
            or set(monitor) != fields
            or type(monitor["contract"]) is not str
            or monitor["contract"]
            not in {"intraday-monitor/v1", "intraday-monitor/v2", "intraday-monitor/v3"}
            or type(monitor["quote_status"]) is not str
            or monitor["quote_status"] not in {"ready", "unconfigured", "stale", "unavailable"}
            or monitor["poll_interval_seconds"] != 60
            or monitor["alert_limit"] != 50
            or any(type(monitor[key]) is not list for key in ("instruments", "rules", "alerts"))
            or len(monitor["instruments"]) > 32
            or len(monitor["rules"]) > 100
            or len(monitor["alerts"]) > 50
            or type(monitor["has_more_alerts"]) is not bool
            or type(monitor["checked_at"]) is not str
        ):
            raise PublishRejected("PUBLIC_API_MONITOR_INVALID")
        if version_two or version_three:
            if (
                type(monitor["collection_interval_seconds"]) is not int
                or monitor["collection_interval_seconds"] != 300
                or monitor["time_policy"]
                != (
                    "five-minute-snapshot-skew60/v1" if version_three else "five-minute-snapshot/v1"
                )
                or (
                    version_three
                    and (
                        type(monitor["max_future_skew_seconds"]) is not int
                        or monitor["max_future_skew_seconds"] != 60
                    )
                )
                or type(monitor["availability"]) is not str
                or monitor["availability"]
                not in {"unconfigured", "waiting", "scheduled", "overdue", "unavailable"}
            ):
                raise PublishRejected("PUBLIC_API_MONITOR_INVALID")
            for name in ("last_success_at", "next_expected_check_at", "snapshot_expires_at"):
                value = monitor[name]
                if value is None:
                    continue
                try:
                    if (
                        type(value) is not str
                        or not re.fullmatch(
                            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)", value
                        )
                        or datetime.fromisoformat(value.replace("Z", "+00:00")).utcoffset()
                        != timedelta(0)
                    ):
                        raise ValueError
                except ValueError:
                    raise PublishRejected("PUBLIC_API_MONITOR_INVALID") from None
            if monitor["availability"] == "unconfigured" and any(
                monitor[name] is not None
                for name in ("last_success_at", "next_expected_check_at", "snapshot_expires_at")
            ):
                raise PublishRejected("PUBLIC_API_MONITOR_INVALID")
        for key in ("instruments", "rules", "alerts"):
            for row in monitor[key]:
                identity = row.get("instrument_id") if type(row) is dict else None
                if (
                    type(identity) is not str
                    or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}", identity)
                    or identity.split(":", 1)[0] in {"TEST", "DEMO"}
                ):
                    raise PublishRejected("PUBLIC_API_TEST_DATA_REJECTED")
        if health["status"] == "unconfigured" and (
            monitor["quote_status"] != "unconfigured"
            or any(monitor[key] for key in ("instruments", "rules", "alerts"))
        ):
            raise PublishRejected("PUBLIC_API_MONITOR_INVALID")
        admission = admit_public_monitor(monitor)
        availability = (
            "data_not_configured"
            if monitor["quote_status"] == "unconfigured"
            else monitor["quote_status"]
        )
    return {
        "contract": "public-pages-preflight/v1",
        "api_origin": origin,
        "read_only": True,
        "cors_origin": PAGES_ORIGIN,
        "monitor_status": availability,
        "monitor_admission": admission,
    }


def pages_configuration(pages):
    if pages is None:
        return None
    if (
        type(pages) is not dict
        or pages.get("source") != {"branch": BRANCH, "path": "/"}
        or pages.get("build_type") != "legacy"
        or pages.get("cname")
        or pages.get("html_url") != PAGES_ORIGIN + BASE_PATH
    ):
        raise PublishRejected("EXISTING_PAGES_CONFIGURATION_DIFFERS")
    return {key: pages.get(key) for key in ("source", "build_type", "cname", "html_url")}


def validate_api_origin(value):
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        if (
            value != "https://" + host
            or len(host) > 253
            or len(host.split(".")) < 4
            or not host.endswith(".ts.net")
            or not all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x) for x in host.split(".")
            )
            or host
            in {
                "machine.tailnet.ts.net",
                "your-machine.your-tailnet.ts.net",
                "example.tailnet.ts.net",
            }
        ):
            raise ValueError
        return host
    except Exception:
        raise PublishRejected("PUBLIC_API_ORIGIN_INVALID") from None


def run(command, *, cwd, env=None, data=None):
    try:
        result = subprocess.run(
            [str(part) for part in command],
            cwd=cwd,
            env=env,
            input=data,
            capture_output=True,
            check=False,
        )
        if result.returncode:
            raise ValueError
        return result.stdout.decode("utf-8").strip()
    except Exception:
        raise PublishRejected("PUBLISH_COMMAND_FAILED") from None


def credential(root):
    env = clean_environment() | {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"}
    response = run(
        ["git", "credential", "fill"],
        cwd=root,
        env=env,
        data=b"protocol=https\nhost=github.com\n\n",
    )
    fields = dict(line.split("=", 1) for line in response.splitlines() if "=" in line)
    if not fields.get("password"):
        raise PublishRejected("GITHUB_CREDENTIAL_REQUIRED")
    return fields["password"]


def github(secret, path, method="GET", body=None, *, missing=False):
    status, _headers, result = request_json(
        "https://api.github.com" + path,
        method=method,
        body=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": "Bearer " + secret,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "laicai-public-monitor-publisher",
        },
    )
    if missing and status == 404:
        return None
    if status not in {200, 201, 202} or type(result) is not dict:
        raise PublishRejected("GITHUB_REQUEST_FAILED") from None
    return result


def seal_assets(output, api_origin, host):
    assets = asset_bytes(output)
    expected = {
        "contract": "public-monitor-config/v1",
        "public_api_origin": api_origin,
        "expected_host": host,
        "base_path": BASE_PATH,
    }
    try:
        actual = closed_json(assets["public-monitor-config.json"])
    except (ValueError, OSError):
        raise PublishRejected("PUBLIC_BUILD_CONFIG_MISSING") from None
    if actual != expected:
        raise PublishRejected("PUBLIC_BUILD_BINDING_MISMATCH")
    return {name: hashlib.sha256(raw).hexdigest() for name, raw in assets.items()}


def owned_branch(repo, env):
    entries = run(["git", "ls-tree", "-r", "-z", "FETCH_HEAD"], cwd=repo, env=env)
    names = set()
    for item in entries.split("\0"):
        if not item:
            continue
        metadata, name = item.split("\t", 1)
        if not metadata.startswith("100644 blob ") or not allowed_asset(name):
            raise PublishRejected("EXISTING_PUBLIC_BRANCH_NOT_OWNED")
        names.add(name)
    if not {"index.html", ".nojekyll", "public-monitor-config.json"} <= names:
        raise PublishRejected("EXISTING_PUBLIC_BRANCH_NOT_OWNED")
    try:
        original = closed_json(
            run(["git", "show", "FETCH_HEAD:public-monitor-config.json"], cwd=repo, env=env)
        )
        host = validate_api_origin(original["public_api_origin"])
        if original != {
            "contract": "public-monitor-config/v1",
            "public_api_origin": original["public_api_origin"],
            "expected_host": host,
            "base_path": BASE_PATH,
        }:
            raise ValueError
    except Exception:
        raise PublishRejected("EXISTING_PUBLIC_BRANCH_NOT_OWNED") from None


def push_assets(root, work, output, files, user, *, pre_push=None):
    assets = asset_bytes(output)
    if {name: hashlib.sha256(raw).hexdigest() for name, raw in assets.items()} != files:
        raise PublishRejected("PUBLIC_BUILD_CHANGED")
    repo = work / "publish-repository"
    repo.mkdir()
    hooks = work / "empty-git-template"
    hooks.mkdir()
    env = clean_environment() | {
        "GIT_TERMINAL_PROMPT": "0",
        "GCM_INTERACTIVE": "Never",
        "GIT_AUTHOR_NAME": user["login"],
        "GIT_AUTHOR_EMAIL": f"{user['id']}+{user['login']}@users.noreply.github.com",
        "GIT_COMMITTER_NAME": user["login"],
        "GIT_COMMITTER_EMAIL": f"{user['id']}+{user['login']}@users.noreply.github.com",
    }
    run(
        ["git", "init", "--quiet", "--object-format=sha1", f"--template={hooks}", repo],
        cwd=root,
        env=env,
    )
    for key, value in {
        "core.hooksPath": str(hooks),
        "core.worktree": str(repo),
        "core.fsmonitor": "false",
        "commit.gpgSign": "false",
        "push.followTags": "false",
    }.items():
        run(["git", "config", "--local", key, value], cwd=repo, env=env)
    if (
        Path(run(["git", "rev-parse", "--show-toplevel"], cwd=repo, env=env)).resolve()
        != repo.resolve()
        or Path(run(["git", "rev-parse", "--absolute-git-dir"], cwd=repo, env=env)).resolve()
        != (repo / ".git").resolve()
    ):
        raise PublishRejected("PUBLICATION_GIT_ISOLATION_FAILED")
    run(["git", "remote", "add", "origin", REMOTE], cwd=repo, env=env)
    run(["git", "config", "--local", "remote.origin.mirror", "false"], cwd=repo, env=env)
    for flags in ([], ["--push"]):
        if run(["git", "remote", "get-url", *flags, "origin"], cwd=repo, env=env) != REMOTE:
            raise PublishRejected("PUBLICATION_REMOTE_REJECTED")
    remote = run(["git", "ls-remote", "--heads", "origin", BRANCH], cwd=repo, env=env)
    parents = []
    if remote:
        if not re.fullmatch(r"[0-9a-f]{40}\s+refs/heads/" + BRANCH, remote):
            raise PublishRejected("PUBLICATION_REMOTE_REJECTED")
        run(["git", "fetch", "--no-tags", "--depth=1", "origin", BRANCH], cwd=repo, env=env)
        original = run(["git", "rev-parse", "FETCH_HEAD"], cwd=repo, env=env)
        if original != remote.split()[0]:
            raise PublishRejected("PUBLICATION_BRANCH_CHANGED")
        owned_branch(repo, env)
        parents = ["-p", original]
    run(["git", "read-tree", "--empty"], cwd=repo, env=env)
    for name, raw in assets.items():
        oid = run(["git", "hash-object", "-w", "--stdin"], cwd=repo, env=env, data=raw)
        run(
            ["git", "update-index", "--add", "--cacheinfo", f"100644,{oid},{name}"],
            cwd=repo,
            env=env,
        )
    tree = run(["git", "write-tree"], cwd=repo, env=env)
    commit = run(
        ["git", "commit-tree", tree, *parents, "-m", "Publish public monitor"], cwd=repo, env=env
    )
    attempt = {
        "contract": "public-pages-push/v1",
        "status": "push_outcome_unconfirmed",
        "remote": REMOTE,
        "branch": BRANCH,
        "commit": commit,
        "tree": tree,
        "parent": parents[1] if parents else None,
        "files": files,
    }
    save_receipt(work / "push-attempt.json", attempt)
    if pre_push is not None:
        pre_push()
    # Fast-forward only. A concurrent update is preserved and rejects this push.
    run(
        ["git", "push", "--no-follow-tags", "origin", f"{commit}:refs/heads/{BRANCH}"],
        cwd=repo,
        env=env,
    )
    if run(["git", "ls-remote", "--heads", "origin", BRANCH], cwd=repo, env=env).split() != [
        commit,
        "refs/heads/" + BRANCH,
    ]:
        raise PublishRejected("PUBLICATION_PUSH_UNCONFIRMED")
    save_receipt(work / "push-attempt.json", attempt | {"status": "pushed_ref_confirmed"})
    return commit


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-origin", required=True, help="Actual HTTPS Funnel origin, no path")
    parser.add_argument("--publish", action="store_true", help="Push assets and enable Pages")
    args = parser.parse_args(argv)
    host = validate_api_origin(args.api_origin)
    root = Path(__file__).resolve().parents[1]
    work = root / ".local" / "public-pages" / uuid4().hex
    unlinked(work)
    work.mkdir(parents=True)
    output = work / "site"
    env = clean_environment() | {
        "VITE_LAICAI_PUBLIC_API_ORIGIN": args.api_origin,
        "VITE_LAICAI_PUBLIC_API_HOST": host,
        "VITE_LAICAI_PUBLIC_BASE_PATH": BASE_PATH,
    }
    print("Building the public monitor only.", flush=True)
    # Keep original build diagnostics locally for review, never include credentials.
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise PublishRejected("NPM_REQUIRED")
    with (work / "build.log").open("wb") as log:
        built = subprocess.run(
            [
                npm,
                "--prefix",
                str(root / "frontend"),
                "run",
                "build:public",
                "--",
                "--outDir",
                str(output),
            ],
            cwd=root,
            env=env,
            stdout=log,
            stderr=log,
            check=False,
        )
    if built.returncode:
        raise PublishRejected("PUBLIC_BUILD_FAILED")
    unlinked(output)
    (output / ".nojekyll").write_text("", encoding="utf-8")
    files = seal_assets(output, args.api_origin, host)
    receipt = {
        "contract": "public-pages-publication/v1",
        "status": "built_only",
        "api_origin": args.api_origin,
        "pages_url": PAGES_ORIGIN + BASE_PATH,
        "files": files,
        "output": str(output),
    }
    receipt_path = work / "publication.json"
    save_receipt(receipt_path, receipt)
    if args.publish:
        try:
            receipt["preflight"] = public_preflight(args.api_origin)
        except PublishRejected as error:
            save_receipt(
                receipt_path, receipt | {"preflight_status": "unconfirmed", "code": str(error)}
            )
            raise
        save_receipt(receipt_path, receipt)
        secret = credential(root)
        user = github(secret, "/user")
        repo = github(secret, f"/repos/{REPOSITORY}")
        if (
            repo.get("full_name") != REPOSITORY
            or repo.get("private") is not False
            or repo.get("permissions", {}).get("admin") is not True
            or repo.get("permissions", {}).get("push") is not True
            or repo.get("archived") is not False
        ):
            raise PublishRejected("PUBLIC_REPOSITORY_ADMIN_REQUIRED")
        pages = github(secret, f"/repos/{REPOSITORY}/pages", missing=True)
        before = pages_configuration(pages)

        def unchanged():
            current = github(secret, f"/repos/{REPOSITORY}/pages", missing=True)
            if pages_configuration(current) != before:
                raise PublishRejected("EXISTING_PAGES_CONFIGURATION_DIFFERS")

        receipt["status"] = "push_outcome_unconfirmed"
        save_receipt(receipt_path, receipt)
        receipt["commit"] = push_assets(root, work, output, files, user, pre_push=unchanged)
        receipt["status"] = "assets_pushed_pages_unconfirmed"
        receipt["pages_confirmation"] = {"status": "unconfirmed", "phase": "after_push"}
        save_receipt(receipt_path, receipt)
        # Pushing gh-pages can create Pages independently of this process.
        current = pages_configuration(github(secret, f"/repos/{REPOSITORY}/pages", missing=True))
        if current is not None:
            receipt["pages_confirmation"] = {
                "status": "configuration_confirmed",
                "phase": "after_push",
                "method": "GET",
                "configuration": current,
            }
        elif before is not None:
            raise PublishRejected("EXISTING_PAGES_CONFIGURATION_DIFFERS")
        else:
            receipt["pages_creation"] = {"status": "outcome_unconfirmed"}
            save_receipt(receipt_path, receipt)
            try:
                created = github(
                    secret,
                    f"/repos/{REPOSITORY}/pages",
                    "POST",
                    {"source": {"branch": BRANCH, "path": "/"}, "build_type": "legacy"},
                )
            except PublishRejected:
                # A failed response cannot establish whether creation happened.
                # Keep its original unknown outcome even if this fresh read confirms Pages.
                receipt["pages_confirmation"] = {
                    "status": "unconfirmed",
                    "phase": "after_creation_error",
                }
                save_receipt(receipt_path, receipt)
                current = pages_configuration(
                    github(secret, f"/repos/{REPOSITORY}/pages", missing=True)
                )
                if current is None:
                    raise
                receipt["pages_confirmation"] = {
                    "status": "configuration_confirmed",
                    "phase": "after_creation_error",
                    "method": "GET",
                    "configuration": current,
                }
            else:
                current = pages_configuration(created)
                if current is None:
                    raise PublishRejected("PAGES_CONFIGURATION_UNCONFIRMED")
                receipt["pages_creation"] = {"status": "response_confirmed"}
                receipt["pages_confirmation"] = {
                    "status": "configuration_confirmed",
                    "phase": "creation_response",
                    "method": "POST",
                    "configuration": current,
                }
        receipt["status"] = "pages_configured_deployment_pending"
        save_receipt(receipt_path, receipt)
    print(
        json.dumps(
            {
                "status": receipt["status"],
                "receipt": str(receipt_path),
                "pages_url": receipt["pages_url"],
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except PublishRejected as error:
        print(json.dumps({"status": "unconfirmed", "code": str(error)}), file=sys.stderr)
        raise SystemExit(2) from None
    except Exception:
        print(
            json.dumps({"status": "unconfirmed", "code": "PUBLICATION_UNCONFIRMED"}),
            file=sys.stderr,
        )
        raise SystemExit(2) from None
    except KeyboardInterrupt:
        print(
            json.dumps({"status": "unconfirmed", "code": "PUBLICATION_INTERRUPTED"}),
            file=sys.stderr,
        )
        raise SystemExit(130) from None
