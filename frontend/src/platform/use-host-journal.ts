import { useCallback, useEffect, useRef, useState } from 'react';
import { getHostJournal, HostJournalError, type HostJournalPage } from './host-journal-api';

type State = {
  status: 'pending' | 'ready' | 'error';
  page: HostJournalPage | null;
  error: HostJournalError['code'] | null;
};
const initial = (): State => ({ status: 'pending', page: null, error: null });
/** One mount, one private read owner. No cache, polling, shared cancellation or write retry. */
export function useHostJournal() {
  const [state, setState] = useState<State>(initial);
  const mounted = useRef(false);
  const reader = useRef<AbortController | null>(null);
  const read = useCallback(async () => {
    if (!mounted.current) return;
    reader.current?.abort();
    const owned = new AbortController();
    reader.current = owned;
    // A new observation must not keep old host facts visible while admission is pending.
    setState(initial());
    const live = () => mounted.current && reader.current === owned && !owned.signal.aborted;
    try {
      const page = await getHostJournal(owned.signal);
      if (!live()) return;
      if (page.state === 'unconfirmed') throw new HostJournalError('UNAVAILABLE');
      setState({ status: 'ready', page, error: null });
    } catch (e) {
      if (!live()) return;
      setState({
        status: 'error',
        page: null,
        error: e instanceof HostJournalError ? e.code : 'UNAVAILABLE',
      });
    } finally {
      if (reader.current === owned) reader.current = null;
    }
  }, []);
  useEffect(() => {
    mounted.current = true;
    void read();
    return () => {
      mounted.current = false;
      reader.current?.abort();
      reader.current = null;
    };
  }, [read]);
  return { ...state, refresh: read };
}
