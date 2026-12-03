import { useEffect, useRef } from "react";

/** Clear a transient message `ms` after it appears. The callback sits in a ref so that re-renders
 *  (the dashboard re-renders on every live update) don't restart the countdown. */
export function useAutoClear(value: unknown, clear: () => void, ms = 5000) {
  const clearRef = useRef(clear);
  useEffect(() => {
    clearRef.current = clear;
  });
  useEffect(() => {
    if (!value) return;
    const t = setTimeout(() => clearRef.current(), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
}
