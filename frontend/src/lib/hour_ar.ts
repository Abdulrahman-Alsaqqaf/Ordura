/** 12 -> "12 ظهرًا", 16 -> "4 عصرًا", the way hours are said in Sanaa. */
export function hour_ar(hour: number): string {
  if (hour === 0) return "12 ليلًا";
  const part = hour < 5 ? "فجرًا" : hour < 12 ? "صباحًا" : hour < 15 ? "ظهرًا" : hour < 18 ? "عصرًا" : "مساءً";
  return `${hour % 12 || 12} ${part}`;
}
