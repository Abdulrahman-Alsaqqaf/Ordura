import type { HTMLAttributes } from "react";
import { cn } from "@/lib/cn";

export function Card({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] text-[var(--color-text-primary)] shadow-[var(--elevation-raised)] transition-[border-color,box-shadow] duration-[var(--primitive-duration-fast)]",
        className,
      )}
      {...props}
    />
  );
}

export function CardHeader({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("flex flex-col gap-1.5 p-5 sm:p-6", className)} {...props} />;
}

export function CardTitle({ className, ...props }: HTMLAttributes<HTMLHeadingElement>) {
  return (
    <h2
      className={cn(
        "m-0 text-base font-semibold leading-snug tracking-tight text-[var(--color-text-primary)]",
        className,
      )}
      {...props}
    />
  );
}

export function CardDescription({ className, ...props }: HTMLAttributes<HTMLParagraphElement>) {
  return (
    <p
      className={cn("m-0 text-sm leading-relaxed text-[var(--color-text-secondary)]", className)}
      {...props}
    />
  );
}

export function CardContent({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  // A caller that sets its own padding has no header above it, so the default must not cut the top.
  const hasOwnPadding = /(^|\s)p-\d/.test(className ?? "");
  return <div className={cn(!hasOwnPadding && "p-5 pt-0 sm:p-6 sm:pt-0", className)} {...props} />;
}

export function CardFooter({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "flex flex-wrap items-center gap-3 rounded-b-[var(--comp-card-radius)] border-t border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)]/70 px-5 py-3.5 sm:px-6",
        className,
      )}
      {...props}
    />
  );
}
