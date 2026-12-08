import assert from 'node:assert/strict';
import test from 'node:test';
import { resolve } from 'node:path';
import { argumentsFrom, fixtures, admitFixtures, assertDarkSurfaces } from './verify_public_theme_browser.mjs';
import { argumentsFrom as liveArgumentsFrom } from './verify_public_theme_live_browser.mjs';

const base = ['--build', resolve('.local/theme-test-build'), '--seal', resolve('.local/theme-seal.json'), '--output', resolve('artifacts/theme-test-output')];

test('explicit independent build/seal/output arguments and help perform no browser start', () => {
  const value = argumentsFrom(base);
  assert.equal(value.output, resolve('artifacts/theme-test-output'));
  assert.equal(argumentsFrom(['--help']), null);
});

test('rejects unknown or duplicate options, relative bindings and artifacts-root replacement', () => {
  for (const invalid of [
    [...base, '--source', 'https://example.test'],
    [...base, '--build', resolve('.local/other')],
    ['--build', 'relative', ...base.slice(2)],
    [...base.slice(0, 4), '--output', resolve('artifacts')],
    [...base.slice(0, 4), '--output', resolve('.local/not-artifacts')],
  ]) assert.throws(() => argumentsFrom(invalid));
});

test('synthetic theme fixtures independently pass current production DTO parsers', async () => {
  const value = fixtures(Date.UTC(2026, 11, 8, 5, 0));
  const receipt = await admitFixtures(value);
  assert.match(receipt.monitor_parser_sha256, /^[a-f0-9]{64}$/);
  assert.match(receipt.opportunities_parser_sha256, /^[a-f0-9]{64}$/);
  assert.equal(value.monitor.alerts.length, 2);
  assert.ok(value.opportunities.candidates.every((row) => row.name.startsWith('TEST')));
});

test('does not accept a mislabeled active entry or an extended candidate deadline', async () => {
  const badPrice = fixtures();
  badPrice.opportunities.candidates[0].quote.price = '50';
  await assert.rejects(() => admitFixtures(badPrice));
  const badDeadline = fixtures();
  badDeadline.monitor.alerts[0].valid_until = new Date(Date.parse(badDeadline.monitor.alerts[0].valid_until) + 1).toISOString();
  await assert.rejects(() => admitFixtures(badDeadline));
});

test('dark surface guard rejects retained white cards and an empty geometry sample', () => {
  const dark = ['.shell', '.card', '.controls'].map((selector) => ({ selector, background: 'rgb(20, 30, 45)' }));
  assertDarkSurfaces(dark);
  assert.throws(() => assertDarkSurfaces([]));
  assert.throws(() => assertDarkSurfaces([...dark, { selector: '.forgotten-panel', background: 'rgb(255, 255, 255)' }]));
});

test('live smoke accepts only explicit publication/output and cannot enable fixtures or source overrides', () => {
  const args = ['--publication', resolve('.local/publication.json'), '--output', resolve('artifacts/theme-live-test')];
  assert.equal(liveArgumentsFrom(args).output, resolve('artifacts/theme-live-test'));
  assert.equal(liveArgumentsFrom(['--help']), null);
  assert.throws(() => liveArgumentsFrom([...args, '--fixture', 'yes']));
  assert.throws(() => liveArgumentsFrom([...args, '--url', 'http://127.0.0.1:8062']));
  assert.throws(() => liveArgumentsFrom([...args.slice(0, 2), '--output', resolve('artifacts')]));
});
