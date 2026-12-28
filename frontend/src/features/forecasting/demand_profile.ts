// Synthetic local-hour weights, not measurements of restaurant opening hours.
const lunch = [2, 4, 5, 4, 5, 10, 17, 16, 11, 5, 3, 3, 4, 5, 4, 2];
const cafe = [3, 6, 7, 6, 5, 9, 12, 12, 9, 5, 4, 4, 5, 6, 5, 2];

export function orderSample(branch: number, day: number, slot: number, isCafe: boolean) {
  // Each order has its own deterministic stream so filtering never changes history.
  let seed = (branch + 1) * 1000000 + day * 1000 + slot;
  function draw() {
    seed = (seed + 0x6d2b79f5) | 0;
    let x = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    x ^= x + Math.imul(x ^ (x >>> 7), 61 | x);
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
  }
  const weights = isCafe ? cafe : lunch;
  let pick = draw() * weights.reduce((sum, w) => sum + w, 0);
  const hour = 7 + weights.findIndex((weight) => (pick -= weight) < 0);
  return {
    hour,
    // Asia/Aden is UTC+3 throughout the demo period.
    utcSecond: (hour - 3) * 3600 + Math.floor(draw() * 3600),
    channel: draw() < 0.46 + (branch % 4) * 0.05 ? 0 : 1,
    minutes: 30 + Math.floor(draw() * 31),
  };
}
