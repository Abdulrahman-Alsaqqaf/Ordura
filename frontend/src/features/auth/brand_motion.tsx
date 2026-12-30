import { useEffect, useId, useRef } from "react";
import { ORDURA_MARK_PATHS } from "@/components/brand/ordura_logo";
import "./brand_motion.css";

/** Heights of the mark's own three speed lines, which the orders ride in on. */
const LANES = [
  { y: 32.6, start: 38 },
  { y: 41.8, start: 37 },
  { y: 52.8, start: 28 },
] as const;

const BUSY_RATE = 3.5;

interface BrandMotionProps {
  readonly label: string;
  /** Signing in: the orders run faster until the answer comes back. */
  readonly busy: boolean;
  /** Starts fully drawn, for a screen that takes over from a still picture of the mark. */
  readonly still?: boolean;
}

/**
 * The ORDURA mark, large and alive: the O draws itself, the arrow sweeps through it,
 * then orders keep arriving along the speed lines and leave with the arrow.
 * Uses the official paths, so the resting picture is exactly the logo.
 */
export function BrandMotion({ label, busy, still = false }: BrandMotionProps) {
  const id = useId();
  const flowRef = useRef<SVGGElement>(null);

  useEffect(() => {
    const flow = flowRef.current;
    if (!flow || typeof flow.getAnimations !== "function") return;
    for (const animation of flow.getAnimations({ subtree: true })) {
      animation.updatePlaybackRate(busy ? BUSY_RATE : 1);
    }
  }, [busy]);

  return (
    <svg viewBox="0 0 100 76" fill="none" role="img" aria-label={label} className={still ? "brand-motion brand-still" : "brand-motion"}>
      <defs>
        <mask id={`${id}-o`} maskUnits="userSpaceOnUse" x="20" y="-5" width="90" height="90">
          <path
            className="brand-draw-top"
            pathLength={1}
            d="M34 34 C35 13 42 7.4 53 7.4 H76 C88 7.4 93 13 91 32"
          />
          <path
            className="brand-draw-bottom"
            pathLength={1}
            d="M94 34 C88 62 82 69 68 69 H43 C37 69 34 68 30 62"
          />
        </mask>
        <mask id={`${id}-arrow`} maskUnits="userSpaceOnUse" x="15" y="15" width="95" height="70">
          <path
            className="brand-draw-arrow"
            pathLength={1}
            d="M30 80 C24 60 38 53 62 46 C78 42 90 37 104 24"
          />
        </mask>
        <clipPath id={`${id}-arrow-shape`}>
          <path d={ORDURA_MARK_PATHS.ascendingArrow} />
        </clipPath>
      </defs>

      <g ref={flowRef} className="brand-flow">
        {LANES.map((lane, index) => (
          <g key={lane.y} className={`brand-lane brand-lane-${index + 1}`}>
            <rect x={lane.start - 26} y={lane.y - 0.9} width="26" height="1.8" rx="0.9" />
            <rect x={lane.start - 58} y={lane.y - 0.9} width="11" height="1.8" rx="0.9" />
          </g>
        ))}
      </g>

      <g className="brand-speed">
        <path d={ORDURA_MARK_PATHS.speedLine1} />
        <path d={ORDURA_MARK_PATHS.speedLine2} />
        <path d={ORDURA_MARK_PATHS.speedLine3} />
      </g>
      <g mask={`url(#${id}-o)`} className="brand-o">
        <path d={ORDURA_MARK_PATHS.topArch} />
        <path d={ORDURA_MARK_PATHS.bottomArch} />
      </g>
      <g mask={`url(#${id}-arrow)`}>
        <path d={ORDURA_MARK_PATHS.ascendingArrow} className="brand-arrow" />
        <g clipPath={`url(#${id}-arrow-shape)`}>
          <path
            className="brand-glint"
            pathLength={1}
            d="M30 80 C24 60 38 53 62 46 C78 42 90 37 104 24"
          />
        </g>
      </g>
    </svg>
  );
}
