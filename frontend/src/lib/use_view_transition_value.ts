import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";

/**
 * Holds `value` back for one frame when `layoutKey` changes, so the browser can animate elements
 * with a `view-transition-name` from their old place to the new one. Where the browser cannot do
 * that, or the user prefers less motion, the newest value is returned at once.
 */
export function use_view_transition_value<T>(value: T, layoutKey: string): T {
  const [shown, setShown] = useState({ value, layoutKey });
  const latest = useRef({ value, layoutKey });
  latest.current = { value, layoutKey };
  const canAnimate =
    typeof document.startViewTransition === "function" &&
    !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const mustMove = canAnimate && shown.layoutKey !== layoutKey;

  useEffect(() => {
    if (!mustMove) return;
    const transition = document.startViewTransition(() => {
      flushSync(() => setShown(latest.current));
    });
    // A newer transition skips this one; that is expected and not an error.
    transition.ready.catch(() => undefined);
    transition.finished.catch(() => undefined);
  }, [mustMove, layoutKey]);

  return mustMove ? shown.value : value;
}
