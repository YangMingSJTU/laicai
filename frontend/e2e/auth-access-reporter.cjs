// This reporter deliberately has no arbitrary-text or attachment output path.
// Playwright worker failure contexts need safeTest AND NO_COPY_PROMPT separately.
const fs = require('node:fs');
const path = require('node:path');

const PROJECTS = new Set(['desktop', 'tablet', 'mobile', 'narrow']);
const TEST_STATUSES = new Set(['passed', 'failed', 'timedOut', 'skipped', 'interrupted']);
const RUNNER_STATUSES = new Set(['passed', 'failed', 'timedout', 'interrupted']);
const FAILURE = 'ACCESS_BROWSER_TEST_FAILED';

function elapsed(value) {
  return Number.isFinite(value) && value >= 0 && value <= Number.MAX_SAFE_INTEGER
    ? Math.floor(value)
    : 0;
}

function count(value) {
  return Math.min(1_000_000, Math.max(0, Number.isSafeInteger(value) ? value : 0));
}

function checkDirectory(directory) {
  if (typeof directory !== 'string' || !path.isAbsolute(directory) || directory.includes('\0'))
    throw new Error('ACCESS_REPORTER_OUTPUT_REJECTED');
  let current = path.resolve(directory);
  for (;;) {
    if (fs.existsSync(current)) {
      const info = fs.lstatSync(current);
      if (!info.isDirectory() || info.isSymbolicLink())
        throw new Error('ACCESS_REPORTER_OUTPUT_REJECTED');
    }
    const parent = path.dirname(current);
    if (parent === current) break;
    current = parent;
  }
}

class ClosedAccessReporter {
  constructor() {
    this.directory = process.env.LAICAI_AUTH_ACCESS_OUTPUT;
    this.tests = [];
    this.errors = 0;
    this.invalid = false;
  }

  printsToStdio() {
    return true;
  }
  onStdOut() {}
  onStdErr() {}
  onError() {
    this.errors = count(this.errors + 1);
  }

  onTestEnd(test, result) {
    let name;
    try {
      name = test.parent.project()?.name;
    } catch {
      this.invalid = true;
    }
    const project = PROJECTS.has(name) ? name : 'unknown';
    const status = TEST_STATUSES.has(result.status) ? result.status : 'failed';
    if (project === 'unknown' || !TEST_STATUSES.has(result.status) || this.tests.length >= 1000) {
      this.invalid = true;
      if (this.tests.length >= 1000) return;
    }
    this.tests.push({
      project,
      status,
      errors_count: count(Array.isArray(result.errors) ? result.errors.length : 0),
      elapsed_ms: elapsed(result.duration),
    });
  }

  onEnd(result) {
    const status = !this.invalid && RUNNER_STATUSES.has(result.status) ? result.status : 'failed';
    const value = {
      contract: 'single-user-access-results/v1',
      runner_status: status,
      errors_count: count(
        this.errors + this.tests.reduce((total, item) => total + item.errors_count, 0),
      ),
      elapsed_ms: elapsed(result.duration),
      tests: this.tests,
    };
    let descriptor;
    let failed = false;
    try {
      checkDirectory(this.directory);
      fs.mkdirSync(this.directory, { recursive: true });
      checkDirectory(this.directory);
      descriptor = fs.openSync(path.join(this.directory, 'results.json'), 'wx', 0o600);
      fs.writeFileSync(descriptor, JSON.stringify(value), { encoding: 'utf8' });
    } catch {
      failed = true;
    } finally {
      if (descriptor !== undefined) {
        try {
          fs.closeSync(descriptor);
        } catch {
          failed = true;
        }
      }
    }
    return { status: failed ? 'failed' : status };
  }
}

async function safeTest(run) {
  try {
    return await run();
  } catch {
    // Do not retain the original error, matcher context, cause or private values.
    throw new Error(FAILURE);
  }
}

module.exports = ClosedAccessReporter;
module.exports.safeTest = safeTest;
