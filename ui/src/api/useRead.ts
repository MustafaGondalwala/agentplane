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

export type ReadState = "connected" | "offline" | "signed_out";

const connectionListeners = new Set<(state: ReadState, asOf: string | null) => void>();

export function subscribeConnection(listener: (state: ReadState, asOf: string | null) => void): () => void {
  connectionListeners.add(listener);
  return () => connectionListeners.delete(listener);
}

function publish(state: ReadState, asOf: string | null): void {
  for (const listener of connectionListeners) listener(state, asOf);
}

/** Set by a 401. While it is set nothing reads again on its own. */
let signedOut = false;

/**
 * For a read that always asks the daemon for something only a session gets, and throws when it is
 * refused: its success ends the pause. The shell's read of the project list is one.
 */
export function noteSignedInAgain(): void {
  if (!signedOut) return;
  signedOut = false;
  publish("connected", null);
}

/** True when the failure says the session has ended; repeated reads then pause. */
export function noteSignedOut(err: unknown, asOf: string | null): boolean {
  if (!(err instanceof ApiClientError) || err.status !== 401) return false;
  signedOut = true;
  publish("signed_out", asOf);
  return true;
}

/**
 * Read again every 15 s and when the window gets focus. Signed out, it waits instead: the sign-in
 * page stores a new token, and the other tabs of this dashboard hear that. Returns how to stop.
 */
export function readAgain(read: () => void): () => void {
  const repeat = () => {
    if (!signedOut && document.visibilityState !== "hidden") read();
  };
  const onSignIn = (event: StorageEvent) => {
    if (event.key !== "ap_csrf" || !event.newValue) return;
    signedOut = false;
    read();
  };
  const timer = window.setInterval(repeat, 15_000);
  window.addEventListener("focus", repeat);
  window.addEventListener("storage", onSignIn);
  return () => {
    window.clearInterval(timer);
    window.removeEventListener("focus", repeat);
    window.removeEventListener("storage", onSignIn);
  };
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

  // The data on screen stays while it reads again.
  useEffect(() => readAgain(() => setTick((value) => value + 1)), []);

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
        // Not a proof of a session: a read may hide its own refusal, or ask for nothing at all.
        if (!signedOut) publish("connected", stamp);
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
        if (noteSignedOut(err, asOfState.current)) return;
        if (code === "daemon_unavailable" || http === 0 || http >= 500 || http === 403) {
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
