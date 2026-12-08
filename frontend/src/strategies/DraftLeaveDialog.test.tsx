import { StrictMode } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DraftLeaveDialog, type DraftLeaveDialogProps } from './DraftLeaveDialog';

const prototype = HTMLDialogElement.prototype;
const originalShowModal = Object.getOwnPropertyDescriptor(prototype, 'showModal');
const originalClose = Object.getOwnPropertyDescriptor(prototype, 'close');
const showModal = vi.fn(function (this: HTMLDialogElement) {
  this.setAttribute('open', '');
});
const close = vi.fn(function (this: HTMLDialogElement) {
  this.removeAttribute('open');
});

beforeEach(() => {
  showModal.mockClear();
  close.mockClear();
  Object.defineProperty(prototype, 'showModal', { configurable: true, value: showModal });
  Object.defineProperty(prototype, 'close', { configurable: true, value: close });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  if (originalShowModal) Object.defineProperty(prototype, 'showModal', originalShowModal);
  else Reflect.deleteProperty(prototype, 'showModal');
  if (originalClose) Object.defineProperty(prototype, 'close', originalClose);
  else Reflect.deleteProperty(prototype, 'close');
});

function props(overrides: Partial<DraftLeaveDialogProps> = {}): DraftLeaveDialogProps {
  return {
    name: '趋势观察草稿',
    busy: false,
    canSave: true,
    error: null,
    historyUncertain: false,
    onSave: vi.fn(),
    onDiscard: vi.fn(),
    onCancel: vi.fn(),
    ...overrides,
  };
}

describe('DraftLeaveDialog', () => {
  it('keeps forward and backward Tab on the enabled dialog boundary', () => {
    const value = props();
    render(<DraftLeaveDialog {...value} />);
    const first = screen.getByRole('button', { name: '继续编辑' });
    const last = screen.getByRole('button', { name: '保存草稿并继续' });
    fireEvent.keyDown(first, { key: 'Tab', shiftKey: true });
    expect(last).toHaveFocus();
    fireEvent.keyDown(last, { key: 'Tab' });
    expect(first).toHaveFocus();
    fireEvent.keyDown(first, { key: 'Tab', shiftKey: true, ctrlKey: true });
    expect(first).toHaveFocus();
    expect(value.onCancel).not.toHaveBeenCalled();
  });
  it('does not move Tab onto disabled pending write actions', () => {
    render(<DraftLeaveDialog {...props({ pendingWrite: true })} />);
    const first = screen.getByRole('button', { name: '继续编辑' });
    fireEvent.keyDown(first, { key: 'Tab' });
    expect(first).toHaveFocus();
    fireEvent.keyDown(first, { key: 'Tab', shiftKey: true });
    expect(first).toHaveFocus();
  });
  it('distinguishes navigation confirmation from saving', () => {
    render(<DraftLeaveDialog {...props({ busy: true, navigationPending: true })} />);
    expect(screen.getByRole('status')).toHaveTextContent('正在确认浏览器历史位置');
    expect(screen.queryByText(/正在保存草稿/)).not.toBeInTheDocument();
  });
  it('does not describe a clean pending command as unsaved form edits', () => {
    render(<DraftLeaveDialog {...props({ pendingWrite: true, hasLocalChanges: false })} />);
    expect(screen.getByText(/当前没有未保存的修改/)).toBeVisible();
    expect(screen.queryByText(/还有未保存的修改/)).not.toBeInTheDocument();
  });
  it('opens a native labelled modal and initially focuses the safe continue action', () => {
    render(<DraftLeaveDialog {...props()} />);
    const dialog = screen.getByRole('dialog', { name: '离开前，保留这次修改？' });
    expect(showModal).toHaveBeenCalledOnce();
    expect(showModal.mock.instances[0]).toBe(dialog);
    expect(screen.getByText('趋势观察草稿')).toBeVisible();
    expect(screen.getByRole('button', { name: '继续编辑' })).toHaveFocus();
    expect(screen.getAllByRole('button')).toHaveLength(3);
  });

  it.each([
    ['继续编辑', 'onCancel'],
    ['放弃修改并继续', 'onDiscard'],
    ['保存草稿并继续', 'onSave'],
  ] as const)('only delegates the %s action without closing itself', async (label, handler) => {
    const value = props();
    render(<DraftLeaveDialog {...value} />);
    await userEvent.click(screen.getByRole('button', { name: label }));
    for (const key of ['onSave', 'onDiscard', 'onCancel'] as const)
      expect(value[key]).toHaveBeenCalledTimes(key === handler ? 1 : 0);
    expect(screen.getByRole('dialog')).toHaveAttribute('open');
  });

  it('prevents native ESC closure and delegates cancellation even while busy', () => {
    const value = props({ busy: true });
    render(<DraftLeaveDialog {...value} />);
    const cancel = new Event('cancel', { cancelable: true });
    fireEvent(screen.getByRole('dialog'), cancel);
    expect(cancel.defaultPrevented).toBe(true);
    expect(value.onCancel).toHaveBeenCalledOnce();
    expect(value.onSave).not.toHaveBeenCalled();
    expect(value.onDiscard).not.toHaveBeenCalled();
    expect(screen.getByRole('dialog')).toHaveAttribute('open');
  });

  it('treats a backdrop click as continue editing, never discard', () => {
    const value = props();
    render(<DraftLeaveDialog {...value} />);
    const dialog = screen.getByRole('dialog');
    vi.spyOn(dialog, 'getBoundingClientRect').mockReturnValue(new DOMRect(20, 20, 280, 350));
    fireEvent.click(dialog, { clientX: 10, clientY: 10 });
    expect(value.onCancel).toHaveBeenCalledOnce();
    expect(value.onSave).not.toHaveBeenCalled();
    expect(value.onDiscard).not.toHaveBeenCalled();
  });

  it('does not cancel when clicking dialog padding or its text', () => {
    const value = props();
    render(<DraftLeaveDialog {...value} />);
    const dialog = screen.getByRole('dialog');
    vi.spyOn(dialog, 'getBoundingClientRect').mockReturnValue(new DOMRect(20, 20, 280, 350));
    fireEvent.click(dialog, { clientX: 30, clientY: 30 });
    fireEvent.click(screen.getByText('趋势观察草稿'));
    expect(value.onCancel).not.toHaveBeenCalled();
    expect(value.onDiscard).not.toHaveBeenCalled();
  });

  it.each([{ busy: true }, { pendingWrite: true }, { busy: true, pendingWrite: true }])(
    'disables save and discard for outstanding work: %j',
    async (state) => {
      const value = props(state);
      render(<DraftLeaveDialog {...value} />);
      const save = screen.getByRole('button', { name: '保存草稿并继续' });
      const discard = screen.getByRole('button', { name: '放弃修改并继续' });
      expect(save).toBeDisabled();
      expect(discard).toBeDisabled();
      expect(screen.getByRole('button', { name: '继续编辑' })).toBeEnabled();
      await userEvent.click(save);
      await userEvent.click(discard);
      expect(value.onSave).not.toHaveBeenCalled();
      expect(value.onDiscard).not.toHaveBeenCalled();
      expect(screen.getByRole('dialog')).toHaveAttribute('aria-busy', 'true');
    },
  );

  it('does not claim submitted requests are cancelled or automatically retried', () => {
    render(<DraftLeaveDialog {...props({ pendingWrite: true })} />);
    expect(screen.getByRole('status')).toHaveTextContent('结果仍待确认');
    expect(screen.getByRole('status')).toHaveTextContent('不会撤销请求');
    expect(screen.getByRole('status')).toHaveTextContent('不会重复提交');
  });

  it('keeps discard and cancel available when only saving is unavailable', () => {
    render(<DraftLeaveDialog {...props({ canSave: false })} />);
    expect(screen.getByRole('button', { name: '保存草稿并继续' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '放弃修改并继续' })).toBeEnabled();
    expect(screen.getByRole('button', { name: '继续编辑' })).toBeEnabled();
    expect(screen.getByText(/当前草稿暂不能保存/)).toBeVisible();
  });

  it('preserves plain error and untrusted names without injecting markup', () => {
    render(<DraftLeaveDialog {...props({ name: '<img src=x>', error: '<b>保存结果未知</b>' })} />);
    expect(screen.getByText('<img src=x>')).toBeVisible();
    expect(screen.getByRole('alert')).toHaveTextContent('<b>保存结果未知</b>');
    expect(document.querySelector('img, b')).toBeNull();
    expect(screen.getByRole('button', { name: '继续编辑' })).toHaveFocus();
  });

  it('explains uncertain history without navigating or withholding the cancel callback', async () => {
    const value = props({ historyUncertain: true });
    const originalHref = window.location.href;
    render(<DraftLeaveDialog {...value} />);
    expect(screen.getByText(/无法安全自动返回/)).toBeVisible();
    expect(screen.getByText(/本地输入仍保留/)).toBeVisible();
    expect(screen.getByText(/浏览器返回原条目/)).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: '继续编辑' }));
    expect(value.onCancel).toHaveBeenCalledOnce();
    expect(window.location.href).toBe(originalHref);
  });

  it('does not reopen or steal focus when controlled state updates', () => {
    const value = props();
    const view = render(<DraftLeaveDialog {...value} />);
    const discard = screen.getByRole('button', { name: '放弃修改并继续' });
    discard.focus();
    view.rerender(<DraftLeaveDialog {...value} name="另一份说明" error="保存未确认" />);
    expect(showModal).toHaveBeenCalledOnce();
    expect(discard).toHaveFocus();
    view.rerender(<DraftLeaveDialog {...value} busy />);
    view.rerender(<DraftLeaveDialog {...value} />);
    expect(showModal).toHaveBeenCalledOnce();
    expect(screen.getByRole('button', { name: '保存草稿并继续' })).toBeEnabled();
  });

  it('closes on unmount and restores a connected original focus without scrolling', () => {
    const trigger = document.createElement('button');
    document.body.append(trigger);
    trigger.focus();
    const focus = vi.spyOn(trigger, 'focus');
    const view = render(<DraftLeaveDialog {...props()} />);
    view.unmount();
    expect(close).toHaveBeenCalledOnce();
    expect(focus).toHaveBeenCalledWith({ preventScroll: true });
    expect(trigger).toHaveFocus();
    trigger.remove();
  });

  it('does not restore focus to an original element that has been disconnected', () => {
    const trigger = document.createElement('button');
    document.body.append(trigger);
    trigger.focus();
    const focus = vi.spyOn(trigger, 'focus');
    const view = render(<DraftLeaveDialog {...props()} />);
    trigger.remove();
    view.unmount();
    expect(focus).not.toHaveBeenCalled();
  });

  it('keeps native modal cleanup and safe focus correct through Strict Mode remounts', () => {
    const trigger = document.createElement('button');
    document.body.append(trigger);
    trigger.focus();
    const view = render(
      <StrictMode>
        <DraftLeaveDialog {...props()} />
      </StrictMode>,
    );
    expect(screen.getByRole('button', { name: '继续编辑' })).toHaveFocus();
    view.unmount();
    expect(trigger).toHaveFocus();
    trigger.remove();
  });
});
