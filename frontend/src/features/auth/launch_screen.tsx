import { BrandMotion } from "./brand_motion";
import "./launch_screen.css";

interface LaunchScreenProps {
  readonly message?: string;
  readonly onRetry?: () => void;
}

/**
 * First screen of the app. Same colour, size and place of the mark as the phone's splash
 * (`public/app.webmanifest`) and the picture inside `index.html`, so the three look like one.
 */
export function LaunchScreen({ message = "جارٍ فتح المنصة", onRetry }: LaunchScreenProps) {
  return (
    <div dir="rtl" role="status" aria-live="polite" className="launch-screen">
      <BrandMotion label="ORDURA" busy={false} still />
      <div className="launch-status">
        <p>{message}</p>
        {onRetry ? (
          <button type="button" onClick={onRetry}>
            إعادة المحاولة الآن
          </button>
        ) : null}
      </div>
    </div>
  );
}
