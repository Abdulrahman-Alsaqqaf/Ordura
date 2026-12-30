import { useCallback, useState } from "react";

export interface Point {
  readonly x: number;
  readonly y: number;
}

/** The real width of a drawing, so text in it is never stretched; null until it is known. */
export function use_width(): readonly [number | null, (node: HTMLDivElement | null) => (() => void) | undefined] {
  const [width, setWidth] = useState<number | null>(null);
  const ref = useCallback((node: HTMLDivElement | null) => {
    if (!node) return undefined;
    setWidth(node.clientWidth || 640);
    if (typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(() => setWidth(node.clientWidth || 640));
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return [width, ref];
}

/** A soft line that never rises above or dips below the days it joins (monotone cubic). */
export function smooth_path(points: readonly Point[]): string {
  const first = points[0];
  if (!first) return "";
  const slopes = points.slice(1).map((to, i) => (to.y - points[i]!.y) / (to.x - points[i]!.x));
  const tangents = points.map((_, i) => {
    const before = slopes[i - 1] ?? slopes[i] ?? 0;
    const after = slopes[i] ?? before;
    return before * after <= 0 ? 0 : (2 * before * after) / (before + after);
  });
  let path = `M${first.x.toFixed(1)},${first.y.toFixed(1)}`;
  for (let i = 1; i < points.length; i++) {
    const from = points[i - 1]!;
    const to = points[i]!;
    const third = (to.x - from.x) / 3;
    path += `C${(from.x + third).toFixed(1)},${(from.y + tangents[i - 1]! * third).toFixed(1)} ${(to.x - third).toFixed(1)},${(to.y - tangents[i]! * third).toFixed(1)} ${to.x.toFixed(1)},${to.y.toFixed(1)}`;
  }
  return path;
}
