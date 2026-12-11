import { useCallback, useEffect, useState } from "react";
import { api } from "./api";

/** Like useApi, but refreshes every `ms` (refreshes are sent as polls and not logged as user activity). */
export function usePolling<T>(path: string | null, ms: number, deps: unknown[] = []) {
  const r = useApi<T>(path, deps);
  const { setData } = r;
  useEffect(() => {
    if (!path) return;
    const id = setInterval(() => {
      if (document.visibilityState === "visible") api.poll<T>(path).then(setData).catch(() => undefined);
    }, ms);
    return () => clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ms, ...deps]);
  return r;
}

export function useApi<T>(path: string | null, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const reload = useCallback(() => {
    if (!path) return;
    setLoading(true);
    setError(null);
    api.get<T>(path).then(setData).catch((e) => setError(String(e.message ?? e))).finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps]);
  useEffect(() => { reload(); }, [reload]);
  return { data, error, loading, reload, setData };
}

export function useAction<A extends unknown[], R>(fn: (...a: A) => Promise<R>) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<R | null>(null);
  const run = async (...a: A) => {
    setBusy(true);
    setError(null);
    try {
      const r = await fn(...a);
      setResult(r);
      return r;
    } catch (e) {
      setError(String((e as Error).message ?? e));
      return null;
    } finally {
      setBusy(false);
    }
  };
  return { run, busy, error, result, setResult };
}
