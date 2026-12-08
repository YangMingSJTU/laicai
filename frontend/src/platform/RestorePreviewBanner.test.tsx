import { act, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { RestorePreviewBoundary } from './RestorePreviewBanner';
import { getRestorePreviewStatus } from './restore-preview-api';

vi.mock('./restore-preview-api', () => ({ getRestorePreviewStatus: vi.fn() }));
const getStatus = vi.mocked(getRestorePreviewStatus);
afterEach(() => vi.clearAllMocks());

describe('restore preview banner does not authorize business content from a DOM marker', () => {
  it('normal mode has no extra GET or banner', () => {
    render(
      <RestorePreviewBoundary enabled={false}>
        <p>normal content</p>
      </RestorePreviewBoundary>,
    );
    expect(screen.getByText('normal content')).toBeInTheDocument();
    expect(getStatus).not.toHaveBeenCalled();
    expect(screen.queryByLabelText('恢复副本只读预览')).not.toBeInTheDocument();
  });
  it('waits for the admitted exact identity and shows full identifiers in native details', async () => {
    let resolve!: (value: Awaited<ReturnType<typeof getStatus>>) => void;
    getStatus.mockImplementation(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
    render(
      <RestorePreviewBoundary enabled>
        <p>restored facts</p>
      </RestorePreviewBoundary>,
    );
    expect(screen.queryByText('restored facts')).not.toBeInTheDocument();
    await act(async () =>
      resolve({
        backup_id: 'a'.repeat(32),
        preview_id: 'b'.repeat(32),
        archive_completed_at: '2026-10-25T09:00:00Z',
      } as Awaited<ReturnType<typeof getStatus>>),
    );
    expect(screen.getByText('restored facts')).toBeInTheDocument();
    expect(screen.getByText('a'.repeat(32))).toBeInTheDocument();
    expect(
      screen.getByText('本次仅供阅读，未启动自动采集或模拟，也未接管日常服务。', {
        exact: false,
      }),
    ).toBeInTheDocument();
  });
  it('never replaces unavailable restoration identity with a normal or zero state', async () => {
    getStatus.mockRejectedValue(new Error('private detail'));
    render(
      <RestorePreviewBoundary enabled>
        <p>not admitted</p>
      </RestorePreviewBoundary>,
    );
    expect(await screen.findByRole('alert')).toHaveTextContent('恢复身份未能确认');
    expect(screen.queryByText('not admitted')).not.toBeInTheDocument();
    expect(screen.queryByText('private detail')).not.toBeInTheDocument();
  });
  it('cancels its own read on unmount and late success cannot mount children', async () => {
    let signal!: AbortSignal;
    let resolve!: (value: Awaited<ReturnType<typeof getStatus>>) => void;
    getStatus.mockImplementation((value) => {
      signal = value;
      return new Promise((done) => {
        resolve = done;
      });
    });
    const { unmount } = render(
      <RestorePreviewBoundary enabled>
        <p>late facts</p>
      </RestorePreviewBoundary>,
    );
    unmount();
    expect(signal.aborted).toBe(true);
    await act(async () => resolve({} as Awaited<ReturnType<typeof getStatus>>));
    expect(screen.queryByText('late facts')).not.toBeInTheDocument();
  });
});
