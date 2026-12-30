import { useLayoutEffect, useRef } from "react";
import { useLocation } from "react-router-dom";
import { cn } from "@/lib/cn";

interface MarkerBox {
  readonly x: number;
  readonly y: number;
  readonly width: number;
  readonly height: number;
}

/** Where each marker was last seen, so it can travel even when the page around it is replaced. */
const lastBoxes = new Map<string, MarkerBox>();

export interface ActiveMarkerProps {
  readonly id: string;
  /** `"fill"` covers the open link, `"bottom"` underlines it. */
  readonly edge?: "fill" | "bottom";
  /** Changes when the links move for another reason, e.g. a collapsed sidebar. */
  readonly layoutKey?: string;
  readonly className?: string;
}

/**
 * The highlight of the open link. It sits behind the links of its parent (which must be
 * `relative`) and slides from the previous link to the current one.
 */
export function ActiveMarker({ id, edge = "fill", layoutKey, className }: ActiveMarkerProps) {
  const ref = useRef<HTMLSpanElement>(null);
  const { pathname } = useLocation();

  useLayoutEffect(() => {
    const marker = ref.current;
    const parent = marker?.parentElement;
    if (!marker || !parent) return undefined;

    const read_box = (): MarkerBox | null => {
      const link = parent.querySelector<HTMLElement>("[data-active-link], [aria-current=page]");
      if (!link) return null;
      const outer = parent.getBoundingClientRect();
      const inner = link.getBoundingClientRect();
      const lineHeight = edge === "bottom" ? 2 : inner.height;
      return {
        x: inner.left - outer.left - parent.clientLeft + parent.scrollLeft,
        y: inner.bottom - outer.top - parent.clientTop + parent.scrollTop - lineHeight + (edge === "bottom" ? 1 : 0),
        width: inner.width,
        height: lineHeight,
      };
    };
    const place = (box: MarkerBox | null) => {
      marker.style.opacity = box ? "1" : "0";
      if (!box) return;
      marker.style.width = `${box.width}px`;
      marker.style.height = `${box.height}px`;
      marker.style.transform = `translate(${box.x}px, ${box.y}px)`;
    };

    const next = read_box();
    const previous = lastBoxes.get(id);
    place(next);
    if (next) lastBoxes.set(id, next);
    else lastBoxes.delete(id);
    const moved = next && previous && (next.x !== previous.x || next.y !== previous.y);
    if (moved && !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      marker.animate?.(
        [
          { transform: `translate(${previous.x}px, ${previous.y}px)`, width: `${previous.width}px`, height: `${previous.height}px` },
          { transform: `translate(${next.x}px, ${next.y}px)`, width: `${next.width}px`, height: `${next.height}px` },
        ],
        { duration: 240, easing: "cubic-bezier(0.2, 0, 0, 1)" },
      );
    }

    if (typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(() => {
      const box = read_box();
      place(box);
      if (box) lastBoxes.set(id, box);
    });
    observer.observe(parent);
    return () => observer.disconnect();
  }, [id, edge, pathname, layoutKey]);

  return (
    <span
      ref={ref}
      aria-hidden="true"
      className={cn("pointer-events-none absolute top-0 left-0 opacity-0", edge === "fill" && "-z-10", className)}
    />
  );
}
