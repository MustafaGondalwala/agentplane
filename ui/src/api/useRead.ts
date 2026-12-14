import { useEffect, useRef, useState } from "preact/hooks";
import { ApiClientError } from "./client";
import type { LoadPhase } from "./types";

export interface ReadResult<T> {
  phase: LoadPhase;
  data: T | null;
  error: string | null;
  errorCode: string | null;
  status: number | null;
  asOf: string | null;
  retry: () => void;
}

const connectionListeners = new Set<(state: "connected" | "offline", asOf: string | null) => void>();

export function subscribeConnection(
  listener: (state: "connected" | "offline", asOf: string | null) => void,
): () => void {
  connectionListeners.add(listener);
  return () => connectionListeners.delete(listener);
}

function publish(state: "connected" | "offline", asOf: string | null): void {
  for (const listener of connectionListeners) listener(state, asOf);
}

export function useRead<T>(key: string, load: () => Promise<T>, asOfOf?: (data: T) => string | null): ReadResult<T> {
  const loadRef = useRef(load);
  loadRef.current = load;
  const asOfRef = useRef(asOfOf);
  asOfRef.current = asOfOf;
  const [tick, setTick] = useState(0);
  const [phase, setPhase] = useState<LoadPhase>("loading");
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [errorCode, setErrorCode] = useState<string | null>(null);
  const [status, setStatus] = useState<number | null>(null);
  const [asOf, setAsOf] = useState<string | null>(null);
  const asOfState = useRef<string | null>(null);
  const [seenKey, setSeenKey] = useState(key);
  const dataRef = useRef<T | null>(null);
  if (seenKey !== key) {
    setSeenKey(key);
    setData(null);
    setPhase("loading");
    setError(null);
    setErrorCode(null);
    setStatus(null);
    setAsOf(null);
    asOfState.current = null;
    dataRef.current = null;
  }

  // Every 15 s, and when the window gets focus, read again. The data on screen stays while it loads.
  useEffect(() => {
    const refresh = () => {
      if (typeof document === "undefined" || document.visibilityState !== "hidden") {
        setTick((value) => value + 1);
      }
    };
    const timer = window.setInterval(refresh, 15_000);
    window.addEventListener("focus", refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    if (dataRef.current === null) setPhase("loading");
    setError(null);
    setErrorCode(null);
    loadRef
      .current()
      .then((next) => {
        if (cancelled) return;
        const stamp = asOfRef.current?.(next) ?? null;
        dataRef.current = next;
        setData(next);
        setAsOf(stamp);
        asOfState.current = stamp;
        setPhase("ready");
        setStatus(null);
        publish("connected", stamp);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        const message = err instanceof Error ? err.message : "Could not load this page.";
        const code = err instanceof ApiClientError ? err.code : "daemon_unavailable";
        const http = err instanceof ApiClientError ? err.status : 0;
        setError(message);
        setErrorCode(code);
        setStatus(http);
        setPhase("error");
        if (code === "daemon_unavailable" || http === 0 || http >= 500 || http === 401 || http === 403) {
          publish("offline", asOfState.current);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [key, tick]);

  return {
    phase,
    data,
    error,
    errorCode,
    status,
    asOf,
    retry: () => setTick((value) => value + 1),
  };
}
