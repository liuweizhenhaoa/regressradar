import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import type { Dispatch, ReactNode, SetStateAction } from 'react';
import { AlertCircle, CheckCircle2, X } from 'lucide-react';
import { api } from './api';
import { entityLabel, errorMessage } from './domain';
import {
  normalizeCrossPlatformContext,
  resolveInitialCrossPlatformContext,
  writeStoredCrossPlatformContext,
} from './crossPlatform.ts';
import type { CrossPlatformContext } from './crossPlatform.ts';
import type { Bootstrap, EntityMap, EntityName } from './types';
interface Toast {
  id: number;
  text: string;
  type: 'success' | 'error';
}
interface Store {
  data: Bootstrap | null;
  loading: boolean;
  error: string;
  refreshing: boolean;
  selectedCaseIds: string[];
  setSelectedCaseIds: Dispatch<SetStateAction<string[]>>;
  /** 跨平台深链上下文（batch / traceId / runId），刷新后从 sessionStorage 恢复。 */
  crossPlatform: CrossPlatformContext;
  updateCrossPlatform: (patch: Partial<CrossPlatformContext>) => void;
  clearCrossPlatform: () => void;
  refresh: () => Promise<void>;
  save: <K extends EntityName>(entity: K, body: unknown, id?: string, options?: { silent?: boolean }) => Promise<EntityMap[K]>;
  remove: (entity: EntityName, id: string) => Promise<void>;
  mutate: <T>(path: string, body?: unknown, method?: string) => Promise<T>;
  notify: (text: string, type?: 'success' | 'error') => void;
}
const Context = createContext<Store | null>(null);
export function DataProvider({ children }: { children: ReactNode }) {
  const [data, setData] = useState<Bootstrap | null>(null);
  const [selectedCaseIds, setSelectedCaseIds] = useState<string[]>([]);
  const [crossPlatform, setCrossPlatform] = useState<CrossPlatformContext>(() =>
    resolveInitialCrossPlatformContext(typeof window === 'undefined' ? '' : window.location.search),
  );
  const updateCrossPlatform = useCallback((patch: Partial<CrossPlatformContext>) => {
    setCrossPlatform((current) => normalizeCrossPlatformContext({ ...current, ...patch }));
  }, []);
  const clearCrossPlatform = useCallback(() => setCrossPlatform(normalizeCrossPlatformContext({})), []);
  useEffect(() => {
    writeStoredCrossPlatformContext(crossPlatform);
  }, [crossPlatform]);
  useEffect(() => {
    if (!data) return;
    const existing = new Set(data.cases.map((c) => c.id));
    setSelectedCaseIds((ids) => (ids.every((id) => existing.has(id)) ? ids : ids.filter((id) => existing.has(id))));
  }, [data]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');
  const [toasts, setToasts] = useState<Toast[]>([]);
  const toastSeq = useRef(0);
  const generation = useRef(0);
  const mounted = useRef(false);
  const inFlight = useRef<Promise<void> | null>(null);
  const controller = useRef<AbortController | null>(null);
  const refresh = useCallback((): Promise<void> => {
    if (!mounted.current) return Promise.resolve();
    if (inFlight.current) return inFlight.current;
    const ticket = ++generation.current;
    const requestController = new AbortController();
    controller.current = requestController;
    setRefreshing(true);
    const isCurrent = () => mounted.current && ticket === generation.current && !requestController.signal.aborted;
    const request = (async () => {
      try {
        const next = await api<Bootstrap>('/bootstrap', { signal: requestController.signal });
        if (isCurrent()) {
          setData(next);
          setError('');
        }
      } catch (e) {
        if (isCurrent()) setError(errorMessage(e));
      } finally {
        if (controller.current === requestController) {
          inFlight.current = null;
          controller.current = null;
        }
        if (isCurrent()) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    })();
    inFlight.current = request;
    return request;
  }, []);
  useEffect(() => {
    mounted.current = true;
    void refresh();
    return () => {
      mounted.current = false;
      ++generation.current;
      controller.current?.abort();
      controller.current = null;
      inFlight.current = null;
    };
  }, [refresh]);
  const notify = useCallback((text: string, type: 'success' | 'error' = 'success') => {
    const id = ++toastSeq.current;
    setToasts((list) => [...list.slice(-3), { id, text, type }]);
    setTimeout(() => setToasts((list) => list.filter((t) => t.id !== id)), 4200);
  }, []);
  const mutate = useCallback(
    async <T,>(path: string, body?: unknown, method = 'POST') => {
      const result = await api<T>(path, { method, body });
      if (mounted.current) {
        // An existing snapshot predates this mutation. Ignore it, drain it, then fetch anew.
        ++generation.current;
        await inFlight.current;
        await refresh();
      }
      return result;
    },
    [refresh],
  );
  const save = useCallback(
    async <K extends EntityName>(entity: K, body: unknown, id?: string, options?: { silent?: boolean }) => {
      const result = await mutate<EntityMap[K]>(`/${entity}${id ? `/${encodeURIComponent(id)}` : ''}`, body, id ? 'PUT' : 'POST');
      if (!options?.silent) notify(`${entityLabel(entity)}已保存`);
      return result;
    },
    [mutate, notify],
  );
  const remove = useCallback(
    async (entity: EntityName, id: string) => {
      await mutate(`/${entity}/${encodeURIComponent(id)}`, undefined, 'DELETE');
      notify(`${entityLabel(entity)}已删除`);
    },
    [mutate, notify],
  );
  return (
    <Context.Provider
      value={{
        data,
        loading,
        refreshing,
        error,
        refresh,
        save,
        remove,
        mutate,
        notify,
        selectedCaseIds,
        setSelectedCaseIds,
        crossPlatform,
        updateCrossPlatform,
        clearCrossPlatform,
      }}
    >
      {children}
      <div className="toast-stack" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.type}`} role="status">
            {t.type === 'success' ? <CheckCircle2 size={15} /> : <AlertCircle size={15} />}
            <span>{t.text}</span>
            <button
              type="button"
              className="toast-close"
              aria-label="关闭通知"
              onClick={() => setToasts((list) => list.filter((x) => x.id !== t.id))}
            >
              <X size={13} />
            </button>
          </div>
        ))}
      </div>
    </Context.Provider>
  );
}
export function useStore() {
  const store = useContext(Context);
  if (!store) throw new Error('DataProvider missing');
  return store;
}
export function useData() {
  const { data } = useStore();
  if (!data) throw new Error('工作区数据尚未载入。');
  return data;
}
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const locked = useRef(false);
  async function act<T>(fn: () => Promise<T>): Promise<T | undefined> {
    if (locked.current) return;
    locked.current = true;
    setBusy(true);
    setError('');
    try {
      return await fn();
    } catch (e) {
      setError(errorMessage(e));
      return undefined;
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }
  return { busy, error, setError, act };
}
