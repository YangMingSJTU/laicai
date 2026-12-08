"""Closed reporter and actual synthetic headless failures; no HTTP or database."""

import hashlib
import json
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
REPORTER = FRONTEND / "e2e" / "auth-access-reporter.cjs"
PLAYWRIGHT = FRONTEND / "node_modules" / "@playwright" / "test"
PASSWORD = "SYNTHETIC_PRIVATE_PASSWORD_SENTINEL_20261024"
COOKIE = "SYNTHETIC_PRIVATE_COOKIE_SENTINEL_20261024"
RAW_ERROR = "SYNTHETIC_PRIVATE_RAW_ERROR_SENTINEL_20261024"


def environment():
    allowed = {
        "systemroot",
        "systemdrive",
        "programdata",
        "allusersprofile",
        "windir",
        "temp",
        "tmp",
        "path",
        "userprofile",
        "home",
        "localappdata",
        "appdata",
        "programfiles",
        "programfiles(x86)",
        "xdg_cache_home",
    }
    return {key: value for key, value in os.environ.items() if key.lower() in allowed}


@pytest.fixture(scope="module")
def node():
    executable = shutil.which("node")
    if executable is None or not PLAYWRIGHT.is_dir():
        pytest.skip("Installed Node.js and locked frontend Playwright are required")
    return executable


def run_node(node, script, document, *, env=None):
    result = subprocess.run(
        [node, "-e", script],
        cwd=ROOT,
        input=json.dumps(document),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
        env=environment() if env is None else env,
    )
    assert result.returncode == 0, "CLOSED_REPORTER_UNIT_PROCESS_FAILED"
    assert not result.stderr, "CLOSED_REPORTER_UNIT_DIAGNOSTICS_UNEXPECTED"
    for private in (PASSWORD, COOKIE, RAW_ERROR):
        assert private not in result.stdout + result.stderr
    return json.loads(result.stdout)


def test_closed_fields_discard_arbitrary_error_stdio_attachment_and_test_identity(node, tmp_path):
    output = tmp_path / "closed"
    script = r"""
const fs = require('node:fs');
const document = JSON.parse(fs.readFileSync(0, 'utf8'));
const Reporter = require(document.reporter);
process.env.LAICAI_AUTH_ACCESS_OUTPUT = document.output;
const reporter = new Reporter();
const privateError = {};
for (const key of ['message','stack','snippet','errorContext','cause']) {
  Object.defineProperty(privateError, key, { get() { throw new Error(document.private); } });
}
reporter.onStdOut(document.private);
reporter.onStdErr(document.private);
reporter.onError(privateError);
reporter.onTestEnd({
  title: document.private, id: document.private,
  parent: { project() { return { name: 'desktop' }; } },
}, {
  status: 'failed', duration: 12.9, errors: [privateError],
  stdout: [document.private], stderr: [document.private],
  attachments: [{ name: document.private, body: document.private }],
});
const result = reporter.onEnd({status:'failed',duration:20.8,error:privateError});
console.log(JSON.stringify({result,prints:reporter.printsToStdio()}));
"""
    result = run_node(
        node, script, dict(reporter=str(REPORTER), output=str(output), private=COOKIE)
    )
    assert result == {"result": {"status": "failed"}, "prints": True}
    raw = (output / "results.json").read_text(encoding="utf-8")
    assert all(private not in raw for private in (PASSWORD, COOKIE, RAW_ERROR))
    assert json.loads(raw) == {
        "contract": "single-user-access-results/v1",
        "runner_status": "failed",
        "errors_count": 2,
        "elapsed_ms": 20,
        "tests": [{"project": "desktop", "status": "failed", "errors_count": 1, "elapsed_ms": 12}],
    }


@pytest.mark.parametrize("status", ["passed", "failed", "timedout", "interrupted"])
def test_preserves_terminal_runner_status(node, tmp_path, status):
    output = tmp_path / status
    result = run_node(
        node,
        r"""
const fs = require('node:fs');
const document = JSON.parse(fs.readFileSync(0, 'utf8'));
const Reporter = require(document.reporter);
process.env.LAICAI_AUTH_ACCESS_OUTPUT = document.output;
console.log(JSON.stringify(new Reporter().onEnd({status:document.status,duration:0})));
""",
        dict(reporter=str(REPORTER), output=str(output), status=status),
    )
    assert result == {"status": status}
    assert json.loads((output / "results.json").read_bytes())["runner_status"] == status


def test_unknown_project_status_and_nonfinite_duration_never_copy_private_text(node, tmp_path):
    output = tmp_path / "unknown"
    result = run_node(
        node,
        r"""
const fs = require('node:fs');
const document = JSON.parse(fs.readFileSync(0, 'utf8'));
const Reporter = require(document.reporter);
process.env.LAICAI_AUTH_ACCESS_OUTPUT = document.output;
const reporter = new Reporter();
reporter.onTestEnd({parent:{project(){return {name:document.private};}}},
  {status:document.private,duration:Infinity,errors:[]});
console.log(JSON.stringify(reporter.onEnd({status:document.private,duration:NaN})));
""",
        dict(reporter=str(REPORTER), output=str(output), private=COOKIE),
    )
    assert result == {"status": "failed"}
    value = json.loads((output / "results.json").read_bytes())
    assert value["runner_status"] == "failed" and value["elapsed_ms"] == 0
    assert value["tests"] == [
        {"project": "unknown", "status": "failed", "errors_count": 0, "elapsed_ms": 0}
    ]
    assert COOKIE not in json.dumps(value)


def test_wx_retains_original_results_and_returns_failed(node, tmp_path):
    output = tmp_path / "existing"
    output.mkdir()
    original = b"ORIGINAL_TEST_OWNED_RECEIPT"
    (output / "results.json").write_bytes(original)
    result = run_node(
        node,
        r"""
const fs = require('node:fs');
const document = JSON.parse(fs.readFileSync(0, 'utf8'));
const Reporter = require(document.reporter);
process.env.LAICAI_AUTH_ACCESS_OUTPUT = document.output;
console.log(JSON.stringify(new Reporter().onEnd({status:'passed',duration:0})));
""",
        dict(reporter=str(REPORTER), output=str(output)),
    )
    assert result == {"status": "failed"}
    assert (output / "results.json").read_bytes() == original


@pytest.mark.parametrize("output", [None, "relative-output"])
def test_missing_or_relative_output_fails_without_writing(node, output):
    result = run_node(
        node,
        r"""
const fs = require('node:fs');
const document = JSON.parse(fs.readFileSync(0, 'utf8'));
const Reporter = require(document.reporter);
if (document.output === null) delete process.env.LAICAI_AUTH_ACCESS_OUTPUT;
else process.env.LAICAI_AUTH_ACCESS_OUTPUT = document.output;
console.log(JSON.stringify(new Reporter().onEnd({status:'passed',duration:0})));
""",
        dict(reporter=str(REPORTER), output=output),
    )
    assert result == {"status": "failed"}


def test_safe_test_discards_original_error_and_matcher_context_without_retaining_cause(node):
    value = run_node(
        node,
        r"""
const fs = require('node:fs');
const document = JSON.parse(fs.readFileSync(0, 'utf8'));
const {safeTest} = require(document.reporter);
(async () => {
  const pass = await safeTest(async () => 42);
  const original = new Error(document.private, {cause:document.private});
  original.matcherResult = {ariaSnapshot:document.private};
  let failure;
  try { await safeTest(async () => { throw original; }); }
  catch(error) {
    failure = {message:error.message, hasCause:'cause' in error,
      hasMatcher:'matcherResult' in error,
      retained:JSON.stringify(error).includes(document.private)};
  }
  console.log(JSON.stringify({pass,failure}));
})();
""",
        dict(reporter=str(REPORTER), private=RAW_ERROR),
    )
    assert value == {
        "pass": 42,
        "failure": {
            "message": "ACCESS_BROWSER_TEST_FAILED",
            "hasCause": False,
            "hasMatcher": False,
            "retained": False,
        },
    }


def test_actual_runner_returns_nonzero_when_reporter_cannot_overwrite_owned_results(node, tmp_path):
    source = tmp_path / "owned-spec"
    source.mkdir()
    output = tmp_path / "reporter-output"
    output.mkdir()
    original = b"ORIGINAL_TEST_OWNED_RECEIPT"
    (output / "results.json").write_bytes(original)
    config = source / "playwright.config.cjs"
    config.write_text(
        "module.exports = "
        + json.dumps(
            {
                "testDir": str(source),
                "testMatch": "passing.spec.cjs",
                "timeout": 30_000,
                "workers": 1,
                "retries": 0,
                "outputDir": str(tmp_path / "framework-output"),
                "reporter": [[str(REPORTER)]],
                "projects": [{"name": "desktop"}],
            }
        ),
        encoding="utf-8",
    )
    (source / "passing.spec.cjs").write_text(
        "const {test,expect}=require("
        + json.dumps(str(PLAYWRIGHT))
        + "); test('ordinary passing test',async()=>{expect(true).toBe(true);});",
        encoding="utf-8",
    )
    child_env = environment()
    child_env.update(LAICAI_AUTH_ACCESS_OUTPUT=str(output), PLAYWRIGHT_NO_COPY_PROMPT="1")
    child = subprocess.run(
        [node, str(PLAYWRIGHT / "cli.js"), "test", "--config", str(config)],
        cwd=ROOT,
        env=child_env,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert child.returncode == 1, "REPORTER_WX_FAILURE_DID_NOT_FAIL_REAL_RUNNER"
    assert not child.stdout and not child.stderr
    assert (output / "results.json").read_bytes() == original


def test_actual_headless_failure_artifacts_keep_runner_failed_without_private_context(
    node, tmp_path
):
    output = tmp_path / "owned-artifacts"
    source = tmp_path / "owned-spec"
    source.mkdir()
    config = source / "playwright.config.cjs"
    config.write_text(
        "module.exports = "
        + json.dumps(
            {
                "testDir": str(source),
                "testMatch": "failure.spec.cjs",
                "timeout": 30_000,
                "fullyParallel": False,
                "workers": 1,
                "retries": 0,
                "outputDir": str(output),
                "reporter": [[str(REPORTER)]],
                "use": {
                    "browserName": "chromium",
                    "headless": True,
                    "trace": "off",
                    "video": "off",
                    "screenshot": "off",
                    "serviceWorkers": "block",
                },
                "projects": [{"name": "desktop"}],
            }
        ),
        encoding="utf-8",
    )
    spec = r"""
const fs = require('node:fs');
const path = require('node:path');
const {test,expect} = require('__PLAYWRIGHT__');
const {safeTest} = require('__REPORTER__');
async function privatePage(page, name) {
  let requests = 0;
  await page.route('**/*', route => { requests++; return route.abort('blockedbyclient'); });
  await page.routeWebSocket('**/*', socket => { requests++; socket.close(); });
  await page.setContent('<label for="secret">Synthetic password</label>' +
    '<input id="secret" type="password">');
  const input = page.locator('input');
  await input.evaluate((element,value) => { element.value=value; },
    process.env.ACCESS_REPORTER_PASSWORD);
  const present = await input.inputValue() === process.env.ACCESS_REPORTER_PASSWORD;
  const snapshotIncludesPrivate = (await page.ariaSnapshot({mode:'ai'}))
    .includes(process.env.ACCESS_REPORTER_PASSWORD);
  fs.writeFileSync(path.join(process.env.LAICAI_AUTH_ACCESS_OUTPUT, name+'-witness.json'),
    JSON.stringify({
    contract:'synthetic-private-browser/v1', password_present:present,
    snapshot_would_disclose_password:snapshotIncludesPrivate, requests,
  }), {flag:'wx'});
  expect(present).toBe(true);
  expect(requests).toBe(0);
  return input;
}
test('synthetic cookie array failure', async ({page}) => safeTest(async () => {
  await privatePage(page,'cookie');
  console.log(process.env.ACCESS_REPORTER_COOKIE);
  console.error(process.env.ACCESS_REPORTER_PASSWORD);
  expect([{name:'test-session',value:process.env.ACCESS_REPORTER_COOKIE}]).toHaveLength(0);
}));
test('synthetic locator matcher failure', async ({page}) => safeTest(async () => {
  const input = await privatePage(page,'matcher');
  await expect(input).toHaveValue('SYNTHETIC_EXPECTED_DIFFERENT');
}));
test('synthetic thrown error failure', async ({page}) => safeTest(async () => {
  await privatePage(page,'throw');
  throw new Error(process.env.ACCESS_REPORTER_RAW_ERROR,
    {cause:process.env.ACCESS_REPORTER_COOKIE});
}));
"""
    (source / "failure.spec.cjs").write_text(
        spec.replace("__PLAYWRIGHT__", str(PLAYWRIGHT).replace("\\", "/")).replace(
            "__REPORTER__", str(REPORTER).replace("\\", "/")
        ),
        encoding="utf-8",
    )
    child_env = environment()
    child_env.update(
        LAICAI_AUTH_ACCESS_OUTPUT=str(output),
        PLAYWRIGHT_NO_COPY_PROMPT="1",
        ACCESS_REPORTER_PASSWORD=PASSWORD,
        ACCESS_REPORTER_COOKIE=COOKIE,
        ACCESS_REPORTER_RAW_ERROR=RAW_ERROR,
    )
    started = datetime.now(UTC).isoformat()
    child = subprocess.run(
        [node, str(PLAYWRIGHT / "cli.js"), "test", "--config", str(config)],
        cwd=ROOT,
        env=child_env,
        capture_output=True,
        timeout=45,
        check=False,
    )
    assert child.returncode == 1, "EXPECTED_SYNTHETIC_FAILURE_RUNNER_EXIT_NOT_CONFIRMED"
    value = json.loads((output / "results.json").read_bytes())
    assert value["contract"] == "single-user-access-results/v1"
    assert value["runner_status"] == "failed" and value["errors_count"] == 3
    assert len(value["tests"]) == 3
    assert all(row["project"] == "desktop" and row["status"] == "failed" for row in value["tests"])
    assert all(row["errors_count"] == 1 for row in value["tests"])
    for name in ("cookie", "matcher", "throw"):
        assert json.loads((output / f"{name}-witness.json").read_bytes()) == {
            "contract": "synthetic-private-browser/v1",
            "password_present": True,
            "snapshot_would_disclose_password": True,
            "requests": 0,
        }
    contexts = list(output.rglob("error-context.md"))
    assert len(contexts) == 3, "EXPECTED_STATIC_FAILURE_CONTEXTS_NOT_CONFIRMED"
    for context in contexts:
        raw = context.read_text(encoding="utf-8")
        assert "ACCESS_BROWSER_TEST_FAILED" in raw
        assert "# Page snapshot" not in raw
        assert "Received string:" not in raw and "Received array:" not in raw
    resources = [path for path in output.rglob("*") if path.is_file()]
    for raw in [child.stdout, child.stderr, *[path.read_bytes() for path in resources]]:
        for private in (PASSWORD, COOKIE, RAW_ERROR):
            assert private.encode() not in raw, (
                "PRIVATE_CANARY_REACHED_PERSISTENT_ARTIFACT_OR_STDIO"
            )
    assert not list(output.rglob("*.png")) and not list(output.rglob("*.zip"))
    with (output / "synthetic-acceptance.json").open("x", encoding="utf-8") as witness:
        json.dump(
            {
                "contract": "synthetic-private-browser-acceptance/v1",
                "started_at": started,
                "finished_at": datetime.now(UTC).isoformat(),
                "native_runner_exit_code": child.returncode,
                "expected_failure_tests": 3,
                "static_contexts_checked": len(contexts),
                "private_canary_scan": "passed",
                "http_requests": 0,
                "reporter_sha256": hashlib.sha256(REPORTER.read_bytes()).hexdigest(),
                "test_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "stdout": {
                    "bytes": len(child.stdout),
                    "sha256": hashlib.sha256(child.stdout).hexdigest(),
                },
                "stderr": {
                    "bytes": len(child.stderr),
                    "sha256": hashlib.sha256(child.stderr).hexdigest(),
                },
                "resources": {
                    str(path.relative_to(output)): {
                        "bytes": path.stat().st_size,
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    }
                    for path in resources
                },
            },
            witness,
            sort_keys=True,
            allow_nan=False,
        )
