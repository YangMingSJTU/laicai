import { useCallback, useEffect, useRef, useState } from 'react';
import {
  historyEntryKey,
  historyEntryPosition,
  historyPositionDelta,
  type HistoryEntryPosition,
} from './navigation-history';
import { DraftLeaveDialog } from './strategies/DraftLeaveDialog';
import type { DraftLeaveController, RegisterDraftLeaveGuard } from './strategies/draft-leave-guard';

export type DraftHistoryLocation = {
  href: string;
  key: string | null;
  position: HistoryEntryPosition | null;
};
type Pending = {
  id: string;
  owner: string;
  run: () => void;
  phase: 'ready' | 'returning' | 'uncertain' | 'replaying';
  source?: DraftHistoryLocation;
  target?: DraftHistoryLocation;
  top?: number;
  cancelled?: boolean;
};
const location = (): DraftHistoryLocation => ({
  href: window.location.href,
  key: historyEntryKey(window.history.state),
  position: historyEntryPosition(window.history.state),
});
const matches = (expected: DraftHistoryLocation) => {
  const current = location();
  return (
    current.href === expected.href &&
    current.key === expected.key &&
    current.position?.scope === expected.position?.scope &&
    current.position?.index === expected.position?.index
  );
};

/** App owns admission and scroll. The editor retains its original mounted instance. */
export function useDraftNavigationGuard() {
  const controller = useRef<DraftLeaveController | null>(null);
  const pending = useRef<Pending | null>(null);
  const saving = useRef<symbol | null>(null);
  const mounted = useRef(true);
  const approved = useRef<DraftHistoryLocation | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const [epoch, update] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const refresh = useCallback(() => update((value) => value + 1), []);
  const clear = useCallback(() => {
    clearTimeout(timer.current);
    timer.current = undefined;
    pending.current = null;
    if (mounted.current) {
      setError(null);
      refresh();
    }
  }, [refresh]);
  const register: RegisterDraftLeaveGuard = useCallback(
    (next) => {
      if (pending.current && pending.current.owner !== next.owner) {
        approved.current = null;
        saving.current = null;
        clear();
      }
      controller.current = next;
      if (pending.current) refresh();
      return () => {
        // A late cleanup from a replaced editor must not release its successor.
        if (controller.current !== next) return;
        controller.current = null;
        queueMicrotask(() => {
          if (!controller.current && pending.current?.owner === next.owner) {
            approved.current = null;
            saving.current = null;
            clear();
          }
        });
      };
    },
    [clear, refresh],
  );
  const holdsHistory = useCallback(() => {
    const intent = pending.current;
    return Boolean(intent?.target || (intent?.source && !matches(intent.source)));
  }, []);
  const go = useCallback(
    (intent: Pending, offset: number) => {
      clearTimeout(timer.current);
      const expected = intent.phase;
      timer.current = setTimeout(() => {
        if (mounted.current && pending.current === intent && intent.phase === expected) {
          intent.phase = 'uncertain';
          setError('未确认到达预期历史条目；本地输入仍保留。');
          refresh();
        }
      }, 2000);
      window.history.go(offset);
    },
    [refresh],
  );
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      clearTimeout(timer.current);
      pending.current = null;
      controller.current = null;
      approved.current = null;
      saving.current = null;
    };
  }, []);

  const request = useCallback(
    (run: () => void) => {
      if (!mounted.current || pending.current) return;
      const editor = controller.current;
      if (!editor || (!editor.dirty && !editor.busy)) {
        run();
        return;
      }
      pending.current = {
        id: crypto.randomUUID(),
        owner: editor.owner,
        run,
        phase: 'ready',
        source: location(),
        top: window.scrollY,
      };
      setError(null);
      refresh();
    },
    [refresh],
  );

  const traverse = useCallback(
    (
      source: DraftHistoryLocation,
      leavesEditor: boolean,
      admit: () => void,
      top: number,
    ): { blocked: boolean; restoreTop?: number } => {
      if (approved.current && matches(approved.current)) {
        approved.current = null;
        return { blocked: false };
      }
      const waiting = pending.current;
      if (waiting?.source && !waiting.target) {
        if (matches(waiting.source)) {
          clearTimeout(timer.current);
          if (waiting.cancelled) {
            const originalTop = waiting.top;
            clear();
            return { blocked: true, restoreTop: originalTop };
          }
          waiting.phase = 'ready';
          refresh();
          return { blocked: true, restoreTop: waiting.top };
        }
        const offset = historyPositionDelta(location().position, waiting.source.position);
        if (offset !== null && offset !== 0) {
          waiting.phase = 'returning';
          go(waiting, offset);
        } else {
          waiting.phase = 'uncertain';
          setError('尚未返回原编辑条目；保留原离开选择和本地输入，请先用浏览器返回。');
        }
        refresh();
        return { blocked: true };
      }
      if (waiting?.target) {
        if (waiting.phase === 'replaying' && matches(waiting.target)) {
          if (waiting.cancelled && waiting.source) {
            const offset = historyPositionDelta(location().position, waiting.source.position);
            if (offset !== null && offset !== 0) {
              waiting.phase = 'returning';
              go(waiting, offset);
              refresh();
              return { blocked: true };
            }
            waiting.phase = 'uncertain';
            setError('尚未确认返回原编辑条目；取消意图和本地输入仍保留。');
            refresh();
            return { blocked: true };
          }
          clear();
          return { blocked: false };
        }
        if (waiting.source && matches(waiting.source)) {
          clearTimeout(timer.current);
          if (waiting.cancelled || waiting.phase === 'uncertain') {
            const originalTop = waiting.top;
            clear();
            return { blocked: true, restoreTop: originalTop };
          }
          waiting.phase = 'ready';
          refresh();
          return { blocked: true, restoreTop: waiting.top };
        }
        // A second traversal cannot retarget an already displayed confirmation.
        const offset = historyPositionDelta(location().position, waiting.source?.position ?? null);
        if (offset !== null && offset !== 0) {
          waiting.phase = 'returning';
          go(waiting, offset);
        } else {
          waiting.phase = 'uncertain';
          setError('历史位置已改变；本地输入仍保留，尚未打开目标页面。');
        }
        refresh();
        return { blocked: true };
      }
      const editor = controller.current;
      if (!leavesEditor || !editor || (!editor.dirty && !editor.busy)) return { blocked: false };
      if (waiting) return { blocked: true };
      const target = location();
      const offset = historyPositionDelta(source.position, target.position);
      const next: Pending = {
        id: crypto.randomUUID(),
        owner: editor.owner,
        source,
        target,
        top,
        phase: offset !== null && offset !== 0 ? 'returning' : 'uncertain',
        run: () => {
          if (matches(target)) {
            approved.current = target;
            clear();
            admit();
          } else if (matches(source) && offset !== null && offset !== 0) {
            next.phase = 'replaying';
            refresh();
            go(next, offset);
          } else {
            next.phase = 'uncertain';
            setError('原目标历史条目已变化；未导航，请先返回原编辑条目。');
            refresh();
          }
        },
      };
      pending.current = next;
      setError(null);
      refresh();
      if (offset !== null && offset !== 0) {
        // popstate cannot be cancelled. Return to the exact original entry before
        // asking; never replace the destination or push a counterfeit old URL.
        go(next, -offset);
      }
      return { blocked: true };
    },
    [clear, refresh, go],
  );

  const cancel = () => {
    const intent = pending.current;
    if (!intent) return;
    if (intent.phase === 'replaying' || intent.phase === 'returning') {
      intent.cancelled = true;
      setError('正在确认返回原编辑条目；尚未确认前不会执行新的离开。');
      refresh();
      return;
    }
    if (intent.source && !matches(intent.source)) {
      intent.phase = 'uncertain';
      setError('请使用浏览器前进或后退返回原编辑条目；本地输入仍保留。');
      refresh();
      return;
    }
    clear();
  };
  const discard = () => {
    const intent = pending.current;
    const editor = controller.current;
    if (!intent || editor?.owner !== intent.owner || editor.busy || saving.current) return;
    if (intent.source && !intent.target && !matches(intent.source)) {
      setError('尚未返回原编辑条目，未执行离开；本地输入仍保留。');
      return;
    }
    if (!intent.target) clear();
    intent.run();
  };
  const save = async () => {
    const intent = pending.current;
    const editor = controller.current;
    if (
      !intent ||
      editor?.owner !== intent.owner ||
      !editor.canSave ||
      editor.busy ||
      saving.current
    )
      return;
    const lease = Symbol('draft-save');
    saving.current = lease;
    setError(null);
    refresh();
    try {
      const confirmed = await editor.save(
        () =>
          mounted.current &&
          saving.current === lease &&
          pending.current === intent &&
          controller.current?.owner === intent.owner &&
          !intent.cancelled &&
          (intent.source === undefined ||
            matches(intent.source) ||
            (intent.target !== undefined && matches(intent.target))),
      );
      if (
        !mounted.current ||
        saving.current !== lease ||
        pending.current !== intent ||
        controller.current?.owner !== intent.owner
      )
        return;
      if (!confirmed) {
        setError('草稿尚未确认保存，请检查原编辑器中的提示；本地输入仍保留。');
      } else {
        if (intent.source && !intent.target && !matches(intent.source)) {
          setError('草稿已保存，但尚未返回原编辑条目；未执行离开。');
          return;
        }
        if (!intent.target) clear();
        intent.run();
      }
    } catch {
      if (
        mounted.current &&
        saving.current === lease &&
        pending.current === intent &&
        controller.current?.owner === intent.owner
      )
        setError('保存结果未确认；未执行离开，请先核对原草稿。');
    } finally {
      if (saving.current === lease) {
        saving.current = null;
        if (mounted.current) refresh();
      }
    }
  };
  // epoch intentionally makes ref-backed leases visible only when necessary.
  void epoch;
  const intent = pending.current;
  const editor = controller.current;
  const dialog =
    intent && editor?.owner === intent.owner ? (
      <DraftLeaveDialog
        key={intent.id}
        name={editor.name}
        busy={
          Boolean(saving.current) || intent.phase === 'returning' || intent.phase === 'replaying'
        }
        pendingWrite={editor.busy}
        hasLocalChanges={editor.dirty}
        navigationPending={intent.phase === 'returning' || intent.phase === 'replaying'}
        canSave={editor.canSave}
        error={error}
        historyUncertain={intent.phase === 'uncertain'}
        onSave={() => void save()}
        onDiscard={discard}
        onCancel={cancel}
      />
    ) : null;
  return {
    register,
    request,
    traverse,
    dialog,
    holdsHistory,
  };
}
