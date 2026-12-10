import { useCallback, useEffect, useRef, useState } from "react";

function sameDependencies(a: unknown[], b: unknown[]) {
  return a.length === b.length && a.every((value, index) => Object.is(value, b[index]));
}

/**
 * 비동기 로더 상태 관리. deps 가 바뀌면 다시 불러오고, 늦게 도착한 이전 응답은 무시한다.
 */
export function useLoader<T>(load: () => Promise<T>, deps: unknown[], { keepPreviousData = true, autoLoad = true } = {}) {
  const [state, setState] = useState<{ deps: unknown[]; data: T | null; error: string | null; loading: boolean }>({
    deps, data: null, error: null, loading: true,
  });
  const seq = useRef(0);
  const loadRef = useRef({ load, deps, keepPreviousData });
  useEffect(() => {
    loadRef.current = { load, deps, keepPreviousData };
  });

  const reload = useCallback(async () => {
    const id = ++seq.current;
    const current = loadRef.current;
    setState((previous) => ({
      deps: current.deps,
      data: current.keepPreviousData || sameDependencies(previous.deps, current.deps) ? previous.data : null,
      error: null,
      loading: true,
    }));
    try {
      const value = await current.load();
      if (id === seq.current) {
        setState({ deps: current.deps, data: value, error: null, loading: false });
      }
    } catch (err) {
      if (id === seq.current) setState((previous) => ({
        ...previous, error: err instanceof Error ? err.message : String(err), loading: false,
      }));
    }
  }, []);

  useEffect(() => {
    let active = true;
    if (autoLoad) void Promise.resolve().then(() => { if (active) return reload(); });
    return () => { active = false; seq.current += 1; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoLoad, ...deps]);

  const current = sameDependencies(state.deps, deps);
  return {
    data: current || keepPreviousData ? state.data : null,
    error: current ? state.error : null,
    loading: !current || state.loading,
    reload,
  };
}
