import { count_ar } from "@/lib/plural_ar";

const MINUTE_FORMS = { one: "دقيقة", two: "دقيقتين", few: "دقائق", many: "دقيقة" };
const HOUR_FORMS = { one: "ساعة", two: "ساعتين", few: "ساعات", many: "ساعة" };
const DAY_FORMS = { one: "يوم", two: "يومين", few: "أيام", many: "يومًا" };

/** How long ago something happened, in words: "الآن", "قبل 5 دقائق", "قبل يومين". */
export function relative_time_ar(iso: string, now: number = Date.now()): string {
  const minutes = Math.floor((now - Date.parse(iso)) / 60_000);
  if (Number.isNaN(minutes)) return "";
  if (minutes < 1) return "الآن";
  if (minutes < 60) return `قبل ${count_ar(minutes, MINUTE_FORMS)}`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `قبل ${count_ar(hours, HOUR_FORMS)}`;
  return `قبل ${count_ar(Math.floor(hours / 24), DAY_FORMS)}`;
}
