import { useEffect, useRef, useState } from "react";

/**
 * Ids that joined the list since it was last shown. The first list of each `scope` (a filter, a
 * branch) counts as already seen, so only orders that really arrive are pointed out.
 */
export function use_arrivals(ids: readonly string[], scope: string, ready: boolean): ReadonlySet<string> {
  const seen = useRef<{ scope: string; ids: Set<string> } | null>(null);
  const [arrived, setArrived] = useState<ReadonlySet<string>>(new Set());
  const key = ids.join();

  useEffect(() => {
    if (!ready) return;
    const current = key === "" ? [] : key.split(",");
    const known = seen.current?.scope === scope ? seen.current.ids : null;
    setArrived(new Set(known ? current.filter((id) => !known.has(id)) : []));
    seen.current = { scope, ids: new Set([...(known ?? []), ...current]) };
  }, [key, scope, ready]);

  return arrived;
}
