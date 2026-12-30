import { useEffect, useRef, useState } from "react";

const DURATION_MS = 650;

interface RollingNumberProps {
  readonly value: number;
  readonly format: (value: number) => string;
}

function motion_allowed(): boolean {
  return window.matchMedia?.("(prefers-reduced-motion: no-preference)").matches ?? false;
}

/** Counts from the last shown number to the new one, so a change in the figure is seen happening. */
export function RollingNumber({ value, format }: RollingNumberProps) {
  const [shown, setShown] = useState(() => (motion_allowed() ? 0 : value));
  const shownRef = useRef(shown);

  useEffect(() => {
    const from = shownRef.current;
    const show = (next: number) => {
      shownRef.current = next;
      setShown(next);
    };
    if (from === value) return;
    if (!motion_allowed()) return show(value);
    let frame = 0;
    let start: number | null = null;
    const step = (time: number) => {
      start ??= time;
      const progress = Math.min((time - start) / DURATION_MS, 1);
      show(progress === 1 ? value : Math.round(from + (value - from) * (1 - (1 - progress) ** 3)));
      if (progress < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    // Frames stop in a hidden tab; the right number must still be there.
    const settle = setTimeout(() => show(value), DURATION_MS + 200);
    return () => {
      cancelAnimationFrame(frame);
      clearTimeout(settle);
    };
  }, [value]);

  return <>{format(shown)}</>;
}
