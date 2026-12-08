import { afterEach, expect, it, vi } from 'vitest';
import { monitorDemo } from './monitor-demo';
import type { MonitorCommand } from './monitor-api';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
});
it('persists an unknown original command, checks without POST, and retries only the identical key and body after an explicit action', async () => {
  vi.resetModules();
  const { monitorCommands } = await import('./monitor-command');
  expect(monitorCommands.getConfirmedGeneration()).toBe(0);
  const rule = monitorDemo().rules[0];
  const command: MonitorCommand = {
    kind: 'create',
    request_id: '00000000-0000-4000-8000-000000000010',
    body: {
      instrument_id: rule.instrument_id,
      threshold: rule.threshold,
      side: rule.side,
      direction: rule.direction,
    },
  };
  const fetcher = vi.fn().mockRejectedValueOnce(new TypeError('network'));
  vi.stubGlobal('fetch', fetcher);
  expect(await monitorCommands.submit(command)).toBe(false);
  expect(monitorCommands.getConfirmedGeneration()).toBe(0);
  expect(monitorCommands.getSnapshot().command).toEqual(command);
  expect(JSON.parse(sessionStorage.getItem('laicai.monitor.pending-command.v1')!)).toEqual(command);
  const firstBody = fetcher.mock.calls[0][1].body;
  expect(await monitorCommands.submit({ ...command, request_id: crypto.randomUUID() })).toBe(false);
  expect(fetcher).toHaveBeenCalledTimes(1);

  vi.resetModules();
  const restored = (await import('./monitor-command')).monitorCommands;
  expect(restored.getSnapshot().command).toEqual(command);
  fetcher.mockResolvedValueOnce(new Response(null, { status: 404 }));
  expect(await restored.check()).toBe(false);
  expect(fetcher.mock.calls[1][0]).toBe(`/api/v1/monitor/commands/${command.request_id}`);
  expect(fetcher.mock.calls[1][1].method).toBeUndefined();
  expect(restored.getSnapshot().notFound).toBe(true);
  fetcher.mockResolvedValueOnce(
    new Response(
      JSON.stringify({
        contract: 'intraday-command/v1',
        request_id: command.request_id,
        status: 'confirmed',
        rule,
      }),
      { headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } },
    ),
  );
  expect(await restored.retryOriginal()).toBe(true);
  expect(restored.getConfirmedGeneration()).toBe(1);
  expect(fetcher.mock.calls[2][1].body).toBe(firstBody);
  expect(restored.getSnapshot().command).toBeNull();
  expect(sessionStorage.getItem('laicai.monitor.pending-command.v1')).toBeNull();
});

it('releases only a closed, explicit pre-commit rejection while keeping ambiguous conflicts unknown', async () => {
  vi.resetModules();
  const { monitorCommands } = await import('./monitor-command');
  const command: MonitorCommand = {
    kind: 'enabled',
    request_id: crypto.randomUUID(),
    rule_id: monitorDemo().rules[0].id,
    expected_version: 1,
    enabled: false,
  };
  const headers = { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' };
  const fetcher = vi.fn().mockResolvedValueOnce(
    new Response(
      JSON.stringify({
        detail: {
          code: 'INTRADAY_RULE_VERSION_CONFLICT',
          message: 'untrusted diagnostic must not render',
        },
      }),
      { status: 409, headers },
    ),
  );
  vi.stubGlobal('fetch', fetcher);
  expect(await monitorCommands.submit(command)).toBe(false);
  expect(monitorCommands.getConfirmedGeneration()).toBe(0);
  expect(monitorCommands.getSnapshot().command).toBeNull();
  expect(monitorCommands.getSnapshot().message).toContain('规则版本已变化');
  expect(monitorCommands.getSnapshot().message).not.toContain('untrusted');
  fetcher.mockResolvedValueOnce(
    new Response(
      JSON.stringify({
        detail: { code: 'INTRADAY_COMMAND_CONFLICT', message: 'untrusted diagnostic' },
      }),
      { status: 409, headers },
    ),
  );
  const uncertain = { ...command, request_id: crypto.randomUUID() };
  expect(await monitorCommands.submit(uncertain)).toBe(false);
  expect(monitorCommands.getSnapshot().command).toEqual(uncertain);
});

it('publishes exactly one confirmation generation after finding the original unknown command', async () => {
  sessionStorage.clear();
  vi.resetModules();
  const { monitorCommands } = await import('./monitor-command');
  const rule = monitorDemo().rules[0];
  const command: MonitorCommand = {
    kind: 'create',
    request_id: crypto.randomUUID(),
    body: {
      instrument_id: rule.instrument_id,
      threshold: rule.threshold,
      side: rule.side,
      direction: rule.direction,
    },
  };
  const fetcher = vi.fn().mockRejectedValueOnce(new TypeError('network'));
  vi.stubGlobal('fetch', fetcher);
  expect(await monitorCommands.submit(command)).toBe(false);
  expect(monitorCommands.getConfirmedGeneration()).toBe(0);
  fetcher.mockResolvedValueOnce(
    new Response(
      JSON.stringify({
        contract: 'intraday-command/v1',
        request_id: command.request_id,
        status: 'confirmed',
        rule,
      }),
      { headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } },
    ),
  );
  expect(await monitorCommands.check()).toBe(true);
  expect(monitorCommands.getConfirmedGeneration()).toBe(1);
  expect(monitorCommands.getSnapshot().command).toBeNull();
  expect(fetcher.mock.calls[1][1].method).toBeUndefined();
  expect(await monitorCommands.check()).toBe(false);
  expect(monitorCommands.getConfirmedGeneration()).toBe(1);
  expect(fetcher).toHaveBeenCalledTimes(2);
});
