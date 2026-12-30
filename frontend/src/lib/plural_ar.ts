export interface ArabicCountForms {
  readonly one: string;
  readonly two: string;
  /** Plural used with 3 to 10, such as "أصناف". */
  readonly few: string;
  /** Singular accusative used with 11 and above, such as "صنفًا". */
  readonly many: string;
}

/** Counts a noun by the Arabic rules: 1, 2, 3 to 10 (also 103 to 110), then the rest. */
export function count_ar(count: number, forms: ArabicCountForms): string {
  const rest = count % 100;
  if (count === 1) return forms.one;
  if (count === 2) return forms.two;
  return `${count.toLocaleString("en-US")} ${rest >= 3 && rest <= 10 ? forms.few : forms.many}`;
}

export const ORDER_FORMS: ArabicCountForms = { one: "طلب واحد", two: "طلبان", few: "طلبات", many: "طلبًا" };
export const ITEM_FORMS: ArabicCountForms = { one: "صنف واحد", two: "صنفان", few: "أصناف", many: "صنفًا" };
export const LINK_FORMS: ArabicCountForms = { one: "رابط واحد", two: "رابطان", few: "روابط", many: "رابطًا" };
