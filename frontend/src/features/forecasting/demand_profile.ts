type Menu = readonly { price_yer: number }[];

export type YemenDaypartCode = "MORNING" | "LUNCH" | "AFTERNOON" | "DINNER" | "LATE_NIGHT";

export interface YemenDaypartSpec {
  readonly code: YemenDaypartCode;
  readonly label_ar: string;
  readonly start_hour_local: number;
  readonly end_hour_local: number;
  readonly window_label_local: string;
  readonly hours: readonly number[];
}

/**
 * Canonical 5 Yemen (`Asia/Aden`, UTC+3) operational dayparts — identical across Backend API,
 * Live Frontend, and `/demo`.
 */
export const YEMEN_DAYPARTS: readonly YemenDaypartSpec[] = [
  {
    code: "MORNING",
    label_ar: "الصباح",
    start_hour_local: 6,
    end_hour_local: 11,
    window_label_local: "06:00–11:59",
    hours: [6, 7, 8, 9, 10, 11],
  },
  {
    code: "LUNCH",
    label_ar: "الغداء",
    start_hour_local: 12,
    end_hour_local: 15,
    window_label_local: "12:00–15:59",
    hours: [12, 13, 14, 15],
  },
  {
    code: "AFTERNOON",
    label_ar: "العصر",
    start_hour_local: 16,
    end_hour_local: 18,
    window_label_local: "16:00–18:59",
    hours: [16, 17, 18],
  },
  {
    code: "DINNER",
    label_ar: "العشاء",
    start_hour_local: 19,
    end_hour_local: 22,
    window_label_local: "19:00–22:59",
    hours: [19, 20, 21, 22],
  },
  {
    code: "LATE_NIGHT",
    label_ar: "آخر الليل",
    start_hour_local: 23,
    end_hour_local: 5,
    window_label_local: "23:00–05:59",
    hours: [23, 0, 1, 2, 3, 4, 5],
  },
] as const;

const YEMEN_OFFSET_MS = 3 * 3_600_000;

export function classifyYemenDaypart(localHour: number): YemenDaypartCode {
  if (localHour >= 6 && localHour <= 11) return "MORNING";
  if (localHour >= 12 && localHour <= 15) return "LUNCH";
  if (localHour >= 16 && localHour <= 18) return "AFTERNOON";
  if (localHour >= 19 && localHour <= 22) return "DINNER";
  return "LATE_NIGHT";
}

export function classifyYemenDaypartFromIso(iso: string, fallbackMs = Date.now()): YemenDaypartCode {
  const ms = Date.parse(iso);
  const localHour = new Date((Number.isNaN(ms) ? fallbackMs : ms) + YEMEN_OFFSET_MS).getUTCHours();
  return classifyYemenDaypart(localHour);
}

export function toYemenLocalDate(iso: string, fallbackMs = Date.now()): string {
  const ms = Date.parse(iso);
  return new Date((Number.isNaN(ms) ? fallbackMs : ms) + YEMEN_OFFSET_MS).toISOString().slice(0, 10);
}

// Each token encodes one order, including its channel, UTC seconds and distinct SKU lines.
export function decodeDay(encoded: string, count: number, menu: Menu) {
  const tokens = encoded ? encoded.split(",") : [];
  if (count > tokens.length || count < 0) throw Error("Invalid delivered count");
  return tokens.map((token, slot) => {
    if (!/^[01]\d{5}(?:\d[1-3]){1,3}$/.test(token)) throw Error("Malformed Sanaa order");
    const channel = Number(token[0]);
    const utcSecond = Number(token.slice(1, 6));
    const hour = Math.floor(utcSecond / 3600) + 3;
    if (hour < 7 || hour > 22) throw Error("Invalid local hour");
    const lines: { index: number; quantity: number }[] = [];
    let subtotal = 0;
    for (let pos = 6; pos < token.length; pos += 2) {
      const index = Number(token[pos]);
      const quantity = Number(token[pos + 1]);
      const item = menu[index];
      if (!item || lines.some(line => line.index === index)) throw Error("Invalid SKU");
      lines.push({ index, quantity });
      subtotal += item.price_yer * quantity;
    }
    return { channel, hour, utcSecond, lines, subtotal, cancelled: slot >= count };
  });
}

export function summarizeDay(encoded: string, count: number, menu: Menu) {
  const hours = Array<number>(24).fill(0);
  const units = menu.map(() => 0);
  const channels = [0, 1].map(() => ({ orders: 0, gross: 0, subtotals: [] as number[] }));
  const orders = decodeDay(encoded, count, menu);
  for (const order of orders) {
    if (order.cancelled) continue;
    const source = channels[order.channel]!;
    source.orders++;
    source.gross += order.subtotal;
    source.subtotals.push(order.subtotal);
    hours[order.hour]!++;
    for (const line of order.lines) units[line.index]! += line.quantity;
  }
  return { channels, units, hours, cancelled: orders.length - count, sales: channels[0]!.gross + channels[1]!.gross };
}
