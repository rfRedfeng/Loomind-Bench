import { useEffect, useRef, useState, useCallback } from "react";

export type Async<T> = {
  data: T | null;
  error: string;
  loading: boolean;
  reload: () => void;
};

/**
 * Minimal async-resource hook.
 *
 * Every page uses this instead of hand-rolling useEffect + three states, so
 * loading/error handling looks identical everywhere and can be changed once.
 */
export function useApi<T>(fn: () => Promise<T>, deps: unknown[] = []): Async<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [nonce, setNonce] = useState(0);
  const alive = useRef(true);
  const hasData=useRef(false);

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  useEffect(() => {
    let current = true;
    if(!hasData.current)setLoading(true);
    setError("");
    fn()
      .then((d) => { if (alive.current && current) { setData(previous=>{if(previous!==null&&JSON.stringify(previous)===JSON.stringify(d))return previous;return d;}); hasData.current=true; setLoading(false); } })
      .catch((e) => {
        if (alive.current && current) { setError(e?.message || "加载失败"); setLoading(false); }
      });
    return () => { current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, nonce]);

  const reload = useCallback(() => setNonce((n) => n + 1), []);
  return { data, error, loading, reload };
}

/** Poll an endpoint on an interval. Used by the connections page. */
export function usePoll<T>(fn: () => Promise<T>, ms: number, deps: unknown[] = []): Async<T> {
  const res = useApi(fn, deps);
  const { reload } = res;
  useEffect(() => {
    const t = setInterval(reload, ms);
    return () => clearInterval(t);
  }, [reload, ms]);
  return res;
}
