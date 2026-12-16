import { useCallback, useEffect, useRef, useState } from "react";

export function useStreamSmoother() {
  const [streamingText, setStreamingText] = useState("");
  const targetRef = useRef("");
  const displayedLenRef = useRef(0);
  const rafRef = useRef<number | null>(null);
  const drainWaiterRef = useRef<(() => void) | null>(null);

  const reset = useCallback(() => {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    targetRef.current = "";
    displayedLenRef.current = 0;
    setStreamingText("");
    drainWaiterRef.current?.();
    drainWaiterRef.current = null;
  }, []);

  const pump = useCallback(() => {
    if (rafRef.current !== null) return;
    const step = () => {
      const target = targetRef.current;
      const remaining = target.length - displayedLenRef.current;
      if (remaining <= 0) {
        rafRef.current = null;
        const done = drainWaiterRef.current;
        drainWaiterRef.current = null;
        done?.();
        return;
      }
      // Smooth adaptive pacing: gentle 2 chars/frame when steady, speeds up smoothly on bursts
      const advance = Math.max(2, Math.ceil(remaining * 0.18));
      displayedLenRef.current = Math.min(target.length, displayedLenRef.current + advance);
      setStreamingText(target.slice(0, displayedLenRef.current));
      rafRef.current = requestAnimationFrame(step);
    };
    rafRef.current = requestAnimationFrame(step);
  }, []);

  const pushDelta = useCallback(
    (text: string, shouldReset = false) => {
      if (shouldReset) {
        reset();
        targetRef.current = text;
      } else {
        targetRef.current += text;
      }
      pump();
    },
    [pump, reset],
  );

  const waitForDrain = useCallback(
    (signal: AbortSignal): Promise<void> => {
      if (signal.aborted || displayedLenRef.current >= targetRef.current.length) {
        return Promise.resolve();
      }
      return new Promise((resolve) => {
        const finish = () => {
          signal.removeEventListener("abort", finish);
          if (drainWaiterRef.current === finish) {
            drainWaiterRef.current = null;
          }
          resolve();
        };
        drainWaiterRef.current = finish;
        signal.addEventListener("abort", finish, { once: true });
        pump();
      });
    },
    [pump],
  );

  useEffect(() => {
    return () => {
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    };
  }, []);

  return { streamingText, pushDelta, reset, waitForDrain };
}
