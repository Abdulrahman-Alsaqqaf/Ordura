/** The kitchen slip the platform exists for. A drawing, not live data. */
export function OrderSlip() {
  return (
    <div aria-hidden="true" className="order-slip">
      <div className="order-slip-paper">
        <div className="order-slip-head">
          <span>وصّلي</span>
          <span>8:14 م</span>
        </div>
        <p className="order-slip-number">1012</p>
        <ul>
          <li>
            <b>1×</b> زربيان لحم
          </li>
          <li>
            <b>3×</b> فتة بر
          </li>
          <li>
            <b>2×</b> سحاوق
          </li>
        </ul>
        <p className="order-slip-note">بدون بصل</p>
        <div className="order-slip-total">
          <span>المجموع</span>
          <span>6,300 ر.ي</span>
        </div>
        <p className="order-slip-stamp">قُبل</p>
      </div>
    </div>
  );
}
