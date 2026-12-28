const NUMERIC_14_3_PATTERN = /^(-?)(\d{1,11})\.(\d{3})$/;

/** Restaurant sales before commission. The customer total includes the courier fee. */
export function restaurant_amount(order: { total_amount: string; delivery_fee?: string | null }): string | null {
  const fee = order.delivery_fee ?? "0.000";
  if (![order.total_amount, fee].every(v => NUMERIC_14_3_PATTERN.test(v) && !v.startsWith("-"))) return null;
  const minor = BigInt(order.total_amount.replace(".", "")) - BigInt(fee.replace(".", ""));
  if (minor < 0n) return null;
  return (minor / 1000n).toString() + "." + (minor % 1000n).toString().padStart(3, "0");
}

const CURRENCY_LABELS_AR: Readonly<Record<string, string>> = {
  YER: "ر.ي",
  SAR: "ر.س",
  AED: "د.إ",
  KWD: "د.ك",
  QAR: "ر.ق",
  BHD: "د.ب",
  OMR: "ر.ع",
  USD: "USD",
};

export interface FormatMoneyOptions {
  readonly currency?: string;
  readonly fractionDigits?: 0 | 2 | 3;
  readonly useArabicCurrencySymbol?: boolean;
  readonly emptyPlaceholder?: string;
}

function add_thousands_separators(integerDigits: string): string {
  return integerDigits.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

/**
 * Formats exact NUMERIC(14, 3) decimal strings (e.g. "6500.000") using pure string
 * operations to guarantee zero IEEE-754 floating-point rounding drift.
 *
 * Yemen localization behavior (`YER` — ر.ي):
 * - When `currency === "YER"` and `fractionDigits` is omitted: omits trailing `.000`
 *   for clean daily reading (`6,500 ر.ي`), while preserving exact 3 decimals if any
 *   non-zero fractional digit exists (`6,500.250 ر.ي`) — zero silent rounding.
 * - Explicit `fractionDigits: 3` always prints all 3 decimal digits (`6,500.000 ر.ي`),
 *   used in Cashier audit precision toggle.
 */
export function format_money(
  amount: string | null | undefined,
  options: FormatMoneyOptions = {},
): string {
  const {
    currency,
    fractionDigits,
    useArabicCurrencySymbol = true,
    emptyPlaceholder = "—",
  } = options;

  if (amount === null || amount === undefined) {
    return emptyPlaceholder;
  }

  const trimmed = amount.trim();
  const match = NUMERIC_14_3_PATTERN.exec(trimmed);
  if (!match) {
    return emptyPlaceholder;
  }

  const sign = match[1] ?? "";
  const rawInt = match[2] ?? "0";
  const rawFrac = match[3] ?? "000";
  const upperCurrency = currency?.trim().toUpperCase();

  const normalizedInt = rawInt.replace(/^0+(?=\d)/, "");
  const formattedInt = add_thousands_separators(normalizedInt);

  let numericPart: string;
  if (fractionDigits === 0) {
    numericPart = `${sign}${formattedInt}`;
  } else if (fractionDigits === 2) {
    numericPart = `${sign}${formattedInt}.${rawFrac.slice(0, 2)}`;
  } else if (fractionDigits === 3) {
    numericPart = `${sign}${formattedInt}.${rawFrac}`;
  } else if (upperCurrency === "YER" && rawFrac === "000") {
    numericPart = `${sign}${formattedInt}`;
  } else {
    numericPart = `${sign}${formattedInt}.${rawFrac}`;
  }

  if (!upperCurrency) {
    return numericPart;
  }

  const label = useArabicCurrencySymbol
    ? (CURRENCY_LABELS_AR[upperCurrency] ?? upperCurrency)
    : upperCurrency;

  return `${numericPart} ${label}`;
}

/**
 * Exact integer comparison for NUMERIC(14, 3) strings using BigInt scaled by 1000.
 */
export function compare_money_strings(left: string, right: string): number {
  const toMicro = (value: string): bigint => {
    const match = NUMERIC_14_3_PATTERN.exec(value.trim());
    if (!match) {
      throw new Error(`Invalid NUMERIC(14, 3) monetary value: "${value}"`);
    }
    const sign = match[1] === "-" ? -1n : 1n;
    const whole = BigInt(match[2] ?? "0");
    const frac = BigInt(match[3] ?? "000");
    return sign * (whole * 1000n + frac);
  };

  const a = toMicro(left);
  const b = toMicro(right);
  if (a < b) return -1;
  if (a > b) return 1;
  return 0;
}

/**
 * Sums exact NUMERIC(14, 3) decimal strings using BigInt scaled by 1000 (zero float drift).
 */
export function sum_money_strings(values: readonly string[]): string {
  let totalMicro = 0n;
  for (const value of values) {
    const match = NUMERIC_14_3_PATTERN.exec(value.trim());
    if (!match) {
      continue;
    }
    const sign = match[1] === "-" ? -1n : 1n;
    const whole = BigInt(match[2] ?? "0");
    const frac = BigInt(match[3] ?? "000");
    totalMicro += sign * (whole * 1000n + frac);
  }
  const isNeg = totalMicro < 0n;
  const abs = isNeg ? -totalMicro : totalMicro;
  const whole = abs / 1000n;
  const frac = (abs % 1000n).toString().padStart(3, "0");
  return `${isNeg ? "-" : ""}${whole.toString()}.${frac}`;
}
