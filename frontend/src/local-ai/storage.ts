import {
  canonical,
  instrumentId,
  text,
  utc,
  validAnalysis,
  type LocalAiAnalysis,
  type LocalFavorite,
} from './contract';

export type { LocalAiAnalysis, LocalFavorite } from './contract';
export const FAVORITE_LIMIT = 100;
export const ANALYSIS_LIMIT = 20;
const TOTAL_ANALYSIS_BYTES = 1024 * 1024;
type Store = 'favorites' | 'analyses';
export type ClearScope = 'analyses' | 'favorites' | 'all';
export type FavoriteImportMode = 'merge' | 'replace';
export class LocalStorageError extends Error {
  constructor(
    public readonly code: 'unavailable' | 'invalid' | 'full' | 'conflict' = 'unavailable',
  ) {
    super(`LOCAL_AI_STORAGE_${code.toUpperCase()}`);
  }
}
export function localStorageErrorMessage(error: unknown): string {
  return error instanceof LocalStorageError && error.code === 'full'
    ? '本机收藏已达 100 条，请先移除不需要的收藏。'
    : error instanceof LocalStorageError && error.code === 'conflict'
      ? '观察列表已在其他操作中变化，请重新预览导入文件。'
      : error instanceof LocalStorageError && error.code === 'invalid'
        ? '本地缓存格式无法验证，请只清理对应的本地数据后重试。'
        : '浏览器本地存储不可用或保存未确认。请检查存储权限、剩余空间或是否处于隐私浏览。';
}
export interface PersistenceDriver {
  read(store: Store): Promise<unknown[]>;
  write(store: Store, update: (rows: unknown[]) => unknown[]): Promise<void>;
  clear(stores: Store[]): Promise<void>;
}

function open(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (!globalThis.indexedDB) {
      reject(new LocalStorageError());
      return;
    }
    let settled = false;
    const fail = () => {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        reject(new LocalStorageError());
      }
    };
    const timer = setTimeout(fail, 3000);
    let request: IDBOpenDBRequest;
    try {
      request = indexedDB.open('laicai-local-ai', 1);
    } catch {
      fail();
      return;
    }
    request.onerror = fail;
    request.onblocked = fail;
    request.onupgradeneeded = () => {
      if (settled) {
        request.transaction?.abort();
        return;
      }
      request.result.createObjectStore('favorites', { keyPath: 'instrument_id' });
      request.result.createObjectStore('analyses', { keyPath: 'id' });
    };
    request.onsuccess = () => {
      const db = request.result;
      if (settled) {
        db.close();
        return;
      }
      if (
        db.objectStoreNames.length !== 2 ||
        !db.objectStoreNames.contains('favorites') ||
        !db.objectStoreNames.contains('analyses')
      ) {
        db.close();
        fail();
        return;
      }
      settled = true;
      clearTimeout(timer);
      db.onversionchange = () => db.close();
      resolve(db);
    };
  });
}

async function transaction<T>(
  stores: Store[],
  mode: IDBTransactionMode,
  action: (tx: IDBTransaction, done: (value: T) => void, fail: (error: unknown) => void) => void,
): Promise<T> {
  const db = await open();
  return new Promise((resolve, reject) => {
    let tx: IDBTransaction;
    let value: T;
    let assigned = false;
    let failure: unknown;
    try {
      tx = db.transaction(stores, mode);
    } catch {
      db.close();
      reject(new LocalStorageError());
      return;
    }
    tx.oncomplete = () => {
      db.close();
      if (assigned) resolve(value);
      else reject(new LocalStorageError());
    };
    tx.onabort = () => {
      db.close();
      reject(failure instanceof LocalStorageError ? failure : new LocalStorageError());
    };
    tx.onerror = () => {
      /* onabort owns the final outcome; never claim rollback */
    };
    const fail = (error: unknown) => {
      failure = error;
      tx.abort();
    };
    try {
      action(
        tx,
        (next) => {
          value = next;
          assigned = true;
        },
        fail,
      );
    } catch (error) {
      failure = error;
      tx.abort();
    }
  });
}

export const indexedDbDriver: PersistenceDriver = {
  read: (store) =>
    transaction([store], 'readonly', (tx, done) => {
      const request = tx
        .objectStore(store)
        .getAll(undefined, (store === 'favorites' ? FAVORITE_LIMIT : ANALYSIS_LIMIT) + 1);
      request.onsuccess = () => done(request.result as unknown[]);
    }),
  write: (store, update) =>
    transaction([store], 'readwrite', (tx, done, fail) => {
      const target = tx.objectStore(store);
      const request = target.getAll(
        undefined,
        (store === 'favorites' ? FAVORITE_LIMIT : ANALYSIS_LIMIT) + 1,
      );
      request.onsuccess = () => {
        try {
          const rows = update(request.result as unknown[]);
          target.clear();
          for (const row of rows) target.put(row);
          done(undefined);
        } catch (error) {
          fail(error);
        }
      };
    }),
  clear: (stores) =>
    transaction(stores, 'readwrite', (tx, done) => {
      for (const store of stores) tx.objectStore(store).clear();
      done(undefined);
    }),
};

function favorite(value: unknown): value is LocalFavorite {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const row = value as Record<string, unknown>;
  return (
    Object.keys(row).length === 3 &&
    instrumentId(row.instrument_id) &&
    text(row.name, 120) &&
    utc(row.added_at)
  );
}
function favoriteRows(rows: unknown[]): LocalFavorite[] {
  if (
    !Array.isArray(rows) ||
    rows.length > FAVORITE_LIMIT ||
    !rows.every(favorite) ||
    new Set(rows.map((row) => row.instrument_id)).size !== rows.length
  )
    throw new LocalStorageError('invalid');
  return rows;
}

/** Includes every original field, independent of the display or IDB row order. */
export function favoritesRevision(rows: readonly LocalFavorite[]): string {
  return canonical(
    favoriteRows([...rows]).sort((a, b) => a.instrument_id.localeCompare(b.instrument_id)),
  );
}

const favoriteListeners = new Set<() => void>();
let favoriteChannel: BroadcastChannel | undefined;
const FAVORITES_CHANGED = 'favorites-changed/v1';
const notifyFavoriteListeners = () => {
  for (const listener of favoriteListeners) {
    try {
      listener();
    } catch {
      /* A read observer cannot change a committed write outcome. */
    }
  }
};
function openFavoriteChannel() {
  if (!favoriteChannel && typeof BroadcastChannel !== 'undefined') {
    try {
      favoriteChannel = new BroadcastChannel('laicai-personal-config-v1');
      favoriteChannel.onmessage = (event) => {
        if (event.data === FAVORITES_CHANGED) notifyFavoriteListeners();
      };
    } catch {
      /* Focus and visibility still re-read local state without this optional hint. */
    }
  }
  return favoriteChannel;
}
function closeFavoriteChannel() {
  const channel = favoriteChannel;
  favoriteChannel = undefined;
  try {
    channel?.close();
  } catch {
    /* Optional notification cleanup cannot change a write or unsubscribe outcome. */
  }
}
const favoritesVisible = () => {
  if (document.visibilityState === 'visible') notifyFavoriteListeners();
};
function notifyFavoritesChanged() {
  notifyFavoriteListeners();
  const channel = openFavoriteChannel();
  try {
    channel?.postMessage(FAVORITES_CHANGED);
  } catch {
    /* No facts or permissions travel here. */
  }
  if (!favoriteListeners.size) closeFavoriteChannel();
}

/** Invalidations only: listeners must read fresh IDB rows; no cached facts cross tabs. */
export function subscribeFavorites(listener: () => void): () => void {
  if (typeof window === 'undefined') return () => {};
  const notify = () => listener();
  if (!favoriteListeners.size) {
    window.addEventListener('focus', notifyFavoriteListeners);
    document.addEventListener('visibilitychange', favoritesVisible);
  }
  favoriteListeners.add(notify);
  openFavoriteChannel();
  return () => {
    favoriteListeners.delete(notify);
    if (!favoriteListeners.size) {
      window.removeEventListener('focus', notifyFavoriteListeners);
      document.removeEventListener('visibilitychange', favoritesVisible);
      closeFavoriteChannel();
    }
  };
}

export function createLocalAiStorage(
  driver: PersistenceDriver,
  onFavoritesChanged: () => void = () => {},
) {
  let pending: Promise<unknown> = Promise.resolve();
  const changed = () => {
    try {
      onFavoritesChanged();
    } catch {
      /* Persistence already completed successfully. */
    }
  };
  const queue = <T>(work: () => Promise<T>): Promise<T> => {
    const result = pending.then(work, work);
    pending = result.catch(() => undefined);
    return result;
  };
  const analyses = async (rows: unknown[]) => {
    if (
      rows.length > ANALYSIS_LIMIT ||
      new Set(rows.map((row) => (row as LocalAiAnalysis)?.id)).size !== rows.length ||
      (await Promise.all(rows.map(validAnalysis))).some((valid) => !valid) ||
      new TextEncoder().encode(canonical(rows)).byteLength > TOTAL_ANALYSIS_BYTES
    )
      throw new LocalStorageError('invalid');
    return rows as LocalAiAnalysis[];
  };
  return {
    listFavorites: async () => {
      await pending;
      return favoriteRows(await driver.read('favorites')).sort((a, b) =>
        b.added_at.localeCompare(a.added_at),
      );
    },
    saveFavorite: (value: Pick<LocalFavorite, 'instrument_id' | 'name'>) =>
      queue(async () => {
        if (!instrumentId(value.instrument_id) || !text(value.name, 120))
          throw new LocalStorageError('invalid');
        let saved: LocalFavorite | undefined;
        await driver.write('favorites', (rows) => {
          const current = favoriteRows(rows);
          const previous = current.find((item) => item.instrument_id === value.instrument_id);
          if (!previous && current.length === FAVORITE_LIMIT) throw new LocalStorageError('full');
          saved = {
            instrument_id: value.instrument_id,
            name: value.name,
            added_at: previous?.added_at ?? new Date().toISOString(),
          };
          return [...current.filter((item) => item.instrument_id !== value.instrument_id), saved];
        });
        if (!saved) throw new LocalStorageError();
        changed();
        return saved;
      }),
    removeFavorite: (id: string) =>
      queue(async () => {
        if (!instrumentId(id)) throw new LocalStorageError('invalid');
        await driver.write('favorites', (rows) =>
          favoriteRows(rows).filter((item) => item.instrument_id !== id),
        );
        changed();
      }),
    importFavorites: (
      rows: LocalFavorite[],
      mode: FavoriteImportMode,
      expectedRevision: string,
    ) => {
      let incoming: LocalFavorite[];
      try {
        if (
          !['merge', 'replace'].includes(mode) ||
          typeof expectedRevision !== 'string' ||
          expectedRevision.length > 128 * 1024
        )
          throw new LocalStorageError('invalid');
        incoming = favoriteRows(rows).map((row) => ({ ...row }));
      } catch (error) {
        return Promise.reject(error);
      }
      return queue(async () => {
        let imported: LocalFavorite[] | undefined;
        await driver.write('favorites', (persisted) => {
          const current = favoriteRows(persisted);
          if (favoritesRevision(current) !== expectedRevision)
            throw new LocalStorageError('conflict');
          const existing = new Set(current.map((row) => row.instrument_id));
          const next =
            mode === 'replace'
              ? incoming
              : [...current, ...incoming.filter((row) => !existing.has(row.instrument_id))];
          if (next.length > FAVORITE_LIMIT) throw new LocalStorageError('full');
          imported = next
            .map((row) => ({ ...row }))
            .sort((a, b) => b.added_at.localeCompare(a.added_at));
          return imported;
        });
        if (!imported) throw new LocalStorageError();
        changed();
        return imported.map((row) => ({ ...row }));
      });
    },
    listAnalyses: async () => {
      await pending;
      return (await analyses(await driver.read('analyses'))).sort((a, b) =>
        b.created_at.localeCompare(a.created_at),
      );
    },
    saveAnalysis: (value: LocalAiAnalysis) =>
      queue(async () => {
        if (!(await validAnalysis(value))) throw new LocalStorageError('invalid');
        // Validate persisted full rows before entering the synchronous IDB update.
        const prior = await analyses(await driver.read('analyses'));
        const seals = new Map(prior.map((row) => [row.id, canonical(row)]));
        await driver.write('analyses', (rows) => {
          // A concurrent tab may write between read and write: reject rather than
          // treating an unverified row as validated or overwriting it silently.
          if (
            rows.length !== prior.length ||
            rows.some((row) => seals.get((row as LocalAiAnalysis).id) !== canonical(row))
          )
            throw new LocalStorageError('invalid');
          let next = [value, ...prior.filter((row) => row.id !== value.id)]
            .sort((a, b) => b.created_at.localeCompare(a.created_at))
            .slice(0, ANALYSIS_LIMIT);
          while (
            new TextEncoder().encode(canonical(next)).byteLength > TOTAL_ANALYSIS_BYTES &&
            next.length > 1
          )
            next = next.slice(0, -1);
          return next;
        });
      }),
    clearLocalAiData: (scope: ClearScope = 'analyses') =>
      queue(async () => {
        await driver.clear(scope === 'all' ? ['favorites', 'analyses'] : [scope]);
        if (scope !== 'analyses') changed();
      }),
  };
}
const storage = createLocalAiStorage(indexedDbDriver, notifyFavoritesChanged);
export const {
  listFavorites,
  saveFavorite,
  removeFavorite,
  importFavorites,
  listAnalyses,
  saveAnalysis,
  clearLocalAiData,
} = storage;
