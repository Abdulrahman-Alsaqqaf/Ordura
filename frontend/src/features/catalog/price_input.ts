/** Reads a price as people type it, with Arabic digits or a thousands comma. Null when it is not a price. */
export function parse_price_input(raw: string): string | null {
  const text = raw
    .trim()
    .replace(/[\u0660-\u0669]/g, (digit) => String(digit.charCodeAt(0) - 0x0660))
    .replace(/\u066b/g, ".")
    .replace(/[,\u066c](?=\d{3})/g, "");
  return /^\d{1,9}(\.\d{1,3})?$/.test(text) && Number(text) > 0 ? text : null;
}
