import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { apiFetch, apiUrl, type Params } from "./api";

export interface ApiState<T> {
  data: T | undefined;
  error: Error | undefined;
  /** True while a request is in flight; `data` keeps the previous result meanwhile. */
  loading: boolean;
  reload: () => void;
}

/** GET a JSON endpoint. Refetches when the URL changes or every `refreshMs`. */
export function useApi<T>(path: string | null, params: Params = {}, refreshMs?: number): ApiState<T> {
  const url = path === null ? null : apiUrl(path, params);
  const [data, setData] = useState<T>();
  const [error, setError] = useState<Error>();
  const [loading, setLoading] = useState(false);
  const [nonce, setNonce] = useState(0);
  const reload = useCallback(() => setNonce((n) => n + 1), []);

  useEffect(() => {
    if (url === null) return;
    const ctrl = new AbortController();
    setLoading(true);
    apiFetch<T>(url, { signal: ctrl.signal })
      .then((d) => {
        setData(d);
        setError(undefined);
      })
      .catch((e: Error) => {
        if (e.name !== "AbortError") setError(e);
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoading(false);
      });
    return () => ctrl.abort();
  }, [url, nonce]);

  useEffect(() => {
    if (!refreshMs) return;
    const id = window.setInterval(reload, refreshMs);
    return () => window.clearInterval(id);
  }, [refreshMs, reload]);

  return { data, error, loading, reload };
}

const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");
// Same breakpoint as the phone layout in styles.css.
const narrowQuery = window.matchMedia("(max-width: 720px)");

/** True on phone-sized screens, so charts can use fewer labels and a smaller legend. */
export function useNarrow(): boolean {
  return useSyncExternalStore(
    (cb) => {
      narrowQuery.addEventListener("change", cb);
      return () => narrowQuery.removeEventListener("change", cb);
    },
    () => narrowQuery.matches,
  );
}

/** Follows the OS light/dark setting, so charts can switch their own palette. */
export function useDarkMode(): boolean {
  return useSyncExternalStore(
    (cb) => {
      darkQuery.addEventListener("change", cb);
      return () => darkQuery.removeEventListener("change", cb);
    },
    () => darkQuery.matches,
  );
}

function currentHash(): string {
  return window.location.hash.replace(/^#/, "") || "/";
}

/** Hash routing (#/time, #/playlists/...): no server-side fallback route needed. */
export function useRoute(): string {
  return useSyncExternalStore(
    (cb) => {
      window.addEventListener("hashchange", cb);
      return () => window.removeEventListener("hashchange", cb);
    },
    currentHash,
  );
}
