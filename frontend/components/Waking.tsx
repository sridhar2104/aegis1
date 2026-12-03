"use client";
import { useEffect, useState } from "react";

/** Waiting for the server. The free host sleeps when nobody uses it and needs up to a minute to start, so after a few
 *  seconds this explains the wait and counts the seconds instead of looking stuck. */
export default function Waking({ loading = "Connecting to the AEGIS server…",
  text = "Waking up the server. It sleeps when nobody is using it, and starting can take up to a minute. This page opens by itself.",
  seconds = (n) => `${n} s` }: { loading?: string; text?: string; seconds?: (n: number) => string }) {
  const [n, setN] = useState(0);
  useEffect(() => {
    const iv = setInterval(() => setN((x) => x + 1), 1000);
    return () => clearInterval(iv);
  }, []);
  const slow = n >= 4;
  return (
    <div className="text-center text-[14px] text-dim space-y-2 max-w-md mx-auto">
      <p role="status">{slow ? text : loading}</p>
      {slow && (
        <div className="flex items-center justify-center gap-2" aria-hidden="true">
          <span className="h-1.5 w-40 rounded-full bg-track overflow-hidden">
            <span className="block h-full rounded-full bg-act transition-[width] duration-1000" style={{ width: `${Math.min(95, (n / 60) * 100)}%` }} />
          </span>
          <span className="num">{seconds(n)}</span>
        </div>
      )}
    </div>
  );
}
