type Menu = readonly { price_yer: number }[];

// Each token encodes one order, including its channel, UTC seconds and distinct SKU lines.
export function decodeDay(encoded: string, count: number, menu: Menu) {
  const tokens = encoded.split(",");
  if (count > tokens.length || count < 0) throw Error("Invalid delivered count");
  return tokens.map((token, slot) => {
    if (!/^[01]\d{5}(?:\d[1-3]){1,2}$/.test(token)) throw Error("Malformed Sanaa order");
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
