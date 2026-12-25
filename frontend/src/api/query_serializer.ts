export type QueryParamPrimitive = string | number | boolean;
export type QueryParamValue =
  | QueryParamPrimitive
  | readonly QueryParamPrimitive[]
  | null
  | undefined;

/**
 * Serializes query parameters following FastAPI / ORDURA v2.3.0 conventions:
 * - Null and undefined entries are omitted.
 * - Arrays are emitted as repeated parameters (`?status=PREPARING&status=READY`),
 *   NEVER comma-separated CSV strings.
 */
export function serialize_query_params(
  params?: Readonly<Record<string, QueryParamValue>>,
): string {
  if (!params) {
    return "";
  }

  const searchParams = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null) {
      continue;
    }

    if (Array.isArray(value)) {
      for (const item of value) {
        searchParams.append(key, String(item));
      }
      continue;
    }

    searchParams.append(key, String(value));
  }

  const serialized = searchParams.toString();
  return serialized === "" ? "" : `?${serialized}`;
}
