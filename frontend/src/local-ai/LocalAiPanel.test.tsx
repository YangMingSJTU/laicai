import { webcrypto } from 'node:crypto';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocalAiPanel } from './LocalAiPanel';
import { explainEvidence, listLocalModels } from './client';
import { clearLocalAiData, listAnalyses, saveAnalysis } from './storage';
import { evidence, model } from './fixtures.test-support';

vi.mock('./client', () => ({
  OLLAMA_ORIGIN: 'http://127.0.0.1:11434',
  listLocalModels: vi.fn(),
  explainEvidence: vi.fn(),
  localAiErrorMessage: () => 'TEST 本机连接未确认',
}));
vi.mock('./storage', () => ({
  listAnalyses: vi.fn(),
  saveAnalysis: vi.fn(),
  clearLocalAiData: vi.fn(),
  localStorageErrorMessage: () => 'TEST 保存未确认',
}));
beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal('crypto', webcrypto);
  vi.mocked(listLocalModels).mockResolvedValue([model]);
  vi.mocked(explainEvidence).mockResolvedValue('TEST 原证据解释 <img src=x onerror=alert(1)>');
  vi.mocked(listAnalyses).mockResolvedValue([]);
  vi.mocked(saveAnalysis).mockResolvedValue(undefined);
  vi.mocked(clearLocalAiData).mockResolvedValue(undefined);
});
afterEach(() => vi.unstubAllGlobals());
async function connect() {
  fireEvent.click(screen.getByRole('button', { name: '连接本机 Ollama' }));
  await screen.findByText(/已连接，找到 1 个本地模型/);
}

it('does not auto-connect or infer, and allows connecting without recommendation evidence', async () => {
  render(<LocalAiPanel evidence={null} />);
  expect(listLocalModels).not.toHaveBeenCalled();
  expect(explainEvidence).not.toHaveBeenCalled();
  await connect();
  expect(screen.getByRole('button', { name: '解释这份推荐证据' })).toBeDisabled();
  expect(explainEvidence).not.toHaveBeenCalled();
});

it('only analyses after explicit click, escapes output and labels every cached interpretation historical', async () => {
  const view = render(<LocalAiPanel evidence={evidence} />);
  await connect();
  expect(explainEvidence).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '解释这份推荐证据' }));
  await screen.findByText('TEST 原证据解释 <img src=x onerror=alert(1)>');
  expect(view.container.querySelector('img')).toBeNull();
  expect(screen.getByText(/不代表当前买卖信号/)).toBeInTheDocument();
  await waitFor(() => expect(saveAnalysis).toHaveBeenCalledTimes(1));
  expect(vi.mocked(saveAnalysis).mock.calls[0][0].evidence).toEqual(evidence);
});

it('aborts on new evidence and never persists or displays a late completion', async () => {
  let finish!: (value: string) => void;
  vi.mocked(explainEvidence).mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const view = render(<LocalAiPanel evidence={evidence} />);
  await connect();
  fireEvent.click(screen.getByRole('button', { name: '解释这份推荐证据' }));
  const signal = vi.mocked(explainEvidence).mock.calls[0][2];
  view.rerender(<LocalAiPanel evidence={{ ...evidence, scope: 'TEST:other-analysis' }} />);
  expect(signal.aborted).toBe(true);
  await act(async () => {
    finish('TEST late completion');
  });
  expect(saveAnalysis).not.toHaveBeenCalled();
  expect(screen.queryByText('TEST late completion')).not.toBeInTheDocument();
});

it('changes only to the explicit verification port and resets connection, without persisting that choice', async () => {
  const view = render(<LocalAiPanel evidence={evidence} />);
  await connect();
  fireEvent.change(screen.getByLabelText('本机接口'), {
    target: { value: 'http://127.0.0.1:11435' },
  });
  expect(screen.getByRole('button', { name: '解释这份推荐证据' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: '连接本机 Ollama' }));
  await waitFor(() =>
    expect(listLocalModels).toHaveBeenLastCalledWith(
      expect.any(AbortSignal),
      'http://127.0.0.1:11435',
    ),
  );
  view.unmount();
  render(<LocalAiPanel evidence={null} />);
  expect(screen.getByLabelText('本机接口')).toHaveValue('http://127.0.0.1:11434');
});

it('clears only analyses with an explicit label and never starts inference', async () => {
  render(<LocalAiPanel evidence={evidence} />);
  fireEvent.click(screen.getByText('本机 AI 历史（0）'));
  fireEvent.click(screen.getByRole('button', { name: '清除 AI 历史（保留收藏）' }));
  await waitFor(() => expect(clearLocalAiData).toHaveBeenCalledWith('analyses'));
  expect(explainEvidence).not.toHaveBeenCalled();
  expect(listLocalModels).not.toHaveBeenCalled();
});

it('unmounting cancels the original request and does not save late results', async () => {
  let finish!: (value: string) => void;
  vi.mocked(explainEvidence).mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const view = render(<LocalAiPanel evidence={evidence} />);
  await connect();
  fireEvent.click(screen.getByRole('button', { name: '解释这份推荐证据' }));
  const signal = vi.mocked(explainEvidence).mock.calls[0][2];
  view.unmount();
  expect(signal.aborted).toBe(true);
  await act(async () => {
    finish('TEST late');
  });
  expect(saveAnalysis).not.toHaveBeenCalled();
});
