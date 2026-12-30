/**
 * Order number as shown on screen. The API marks simulated orders with a `SIM-` prefix, which stays in the
 * data, in exports of the API and in `source_status_raw`; the interface shows the plain number.
 */
export function display_order_reference(externalOrderId: string): string {
  return externalOrderId.replace(/^SIM-/, "");
}
