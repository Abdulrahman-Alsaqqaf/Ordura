/** Known technical reasons from the sync worker, in words a restaurant manager can act on. */
const REASONS: ReadonlyArray<readonly [RegExp, string]> = [
  [/not configured|endpoint url/i, "التطبيق لم يفعّل استقبال التحديثات لمطعمك بعد"],
  [/time[d ]?\s?out|timeout/i, "لم يرد التطبيق في الوقت المحدد"],
  [/circuit/i, "توقف الإرسال مؤقتاً بعد فشل متكرر"],
  [/connect|network|unreachable|refused|dns/i, "تعذّر الاتصال بالتطبيق"],
  [/\b(401|403)\b|unauthori[sz]ed|forbidden|signature/i, "رفض التطبيق بيانات الربط"],
  [/\b404\b|not found/i, "لم يجد التطبيق هذا العنصر"],
  [/\b429\b|rate limit/i, "التطبيق مشغول، سيُعاد الإرسال لاحقاً"],
  [/\b5\d\d\b|outage|server error/i, "حدث عطل في التطبيق"],
];

/** Arabic messages are already written for people and pass through unchanged. */
export function sync_error_ar(message: string): string {
  if (/[\u0600-\u06FF]/.test(message)) return message;
  return REASONS.find(([pattern]) => pattern.test(message))?.[1] ?? "لم يقبل التطبيق التحديث";
}
