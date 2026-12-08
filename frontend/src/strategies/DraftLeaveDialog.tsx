import { useId, useLayoutEffect, useRef } from 'react';
import { Button } from '../components/ui/button';
import './draft-leave-dialog.css';

export type DraftLeaveDialogProps = {
  name: string;
  busy: boolean;
  canSave: boolean;
  error: string | null;
  historyUncertain: boolean;
  pendingWrite?: boolean;
  navigationPending?: boolean;
  hasLocalChanges?: boolean;
  onSave: () => void;
  onDiscard: () => void;
  onCancel: () => void;
};

/** Presentation only: the owner retains the draft, pending command and navigation intent. */
export function DraftLeaveDialog({
  name,
  busy,
  canSave,
  error,
  historyUncertain,
  pendingWrite = false,
  navigationPending = false,
  hasLocalChanges = true,
  onSave,
  onDiscard,
  onCancel,
}: DraftLeaveDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const descriptionId = useId();
  const blocked = busy || pendingWrite;

  useLayoutEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const originalFocus = document.activeElement;
    if (!dialog.open) dialog.showModal();
    cancelRef.current?.focus({ preventScroll: true });
    return () => {
      if (dialog.open) dialog.close();
      if (originalFocus instanceof HTMLElement && originalFocus.isConnected)
        originalFocus.focus({ preventScroll: true });
    };
  }, []);

  return (
    <dialog
      ref={dialogRef}
      className="draft-leave-dialog"
      aria-labelledby={titleId}
      aria-describedby={descriptionId}
      aria-busy={blocked}
      onKeyDown={(event) => {
        if (event.key !== 'Tab' || event.altKey || event.ctrlKey || event.metaKey) return;
        const buttons = Array.from(
          event.currentTarget.querySelectorAll<HTMLButtonElement>('button:not([disabled])'),
        );
        const first = buttons[0];
        const last = buttons.at(-1);
        if (!first || !last) return;
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus({ preventScroll: true });
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus({ preventScroll: true });
        }
      }}
      onCancel={(event) => {
        event.preventDefault();
        onCancel();
      }}
      onClick={(event) => {
        if (event.target !== event.currentTarget) return;
        const bounds = event.currentTarget.getBoundingClientRect();
        if (
          event.clientX < bounds.left ||
          event.clientX > bounds.right ||
          event.clientY < bounds.top ||
          event.clientY > bounds.bottom
        )
          onCancel();
      }}
    >
      <h2 id={titleId}>离开前，保留这次修改？</h2>
      <p id={descriptionId} className="draft-leave-description">
        <strong>{name}</strong>
        {hasLocalChanges
          ? '还有未保存的修改。可以继续编辑、明确放弃，或保存后再继续。'
          : '当前没有未保存的修改，但已提交操作可能仍待确认。请先核对结果，再决定是否继续。'}
      </p>
      {pendingWrite ? (
        <p className="draft-leave-notice" role="status">
          已有操作已提交，结果仍待确认。关闭提示不会撤销请求，也不会重复提交。
        </p>
      ) : navigationPending ? (
        <p className="draft-leave-notice" role="status">
          正在确认浏览器历史位置。本地输入仍保留；继续编辑会返回原编辑条目。
        </p>
      ) : busy ? (
        <p className="draft-leave-notice" role="status">
          正在保存草稿。保存结果确认前，不会自动离开或重复提交。
        </p>
      ) : !canSave && hasLocalChanges ? (
        <p className="draft-leave-notice">当前草稿暂不能保存，可继续编辑或明确放弃本地修改。</p>
      ) : null}
      {historyUncertain && (
        <p className="draft-leave-notice" role="note">
          当前浏览器历史条目尚未确认，无法安全自动返回。本地输入仍保留；请用浏览器返回原条目后继续编辑，或明确选择离开。
        </p>
      )}
      {error && (
        <p className="draft-leave-error" role="alert">
          {error}
        </p>
      )}
      <div className="draft-leave-actions">
        <Button ref={cancelRef} variant="outline" onClick={onCancel}>
          继续编辑
        </Button>
        <Button variant="ghost" disabled={blocked} onClick={onDiscard}>
          放弃修改并继续
        </Button>
        <Button disabled={blocked || !canSave} onClick={onSave}>
          保存草稿并继续
        </Button>
      </div>
    </dialog>
  );
}
