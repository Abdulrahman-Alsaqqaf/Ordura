import { OrduraLogo } from "@/components/brand/ordura_logo";

/** Decorative skyline, delivery route and scooter. */
export function DeliveryScene() {
  return (
    <svg viewBox="0 0 600 320" fill="none" aria-hidden="true" className="delivery-scene">
      <defs>
        <linearGradient id="scooter-body" x2="0.3" y2="1">
          <stop stopColor="#54ece0" />
          <stop offset=".5" stopColor="#11b8ae" />
          <stop offset="1" stopColor="#00757e" />
        </linearGradient>
        <linearGradient id="scooter-box" x2=".2" y2="1">
          <stop stopColor="#ffac49" />
          <stop offset="1" stopColor="#f4630e" />
        </linearGradient>
        <pattern id="windows" width="14" height="18" patternUnits="userSpaceOnUse">
          <rect width="6" height="9" rx="2" fill="#62d3ce" opacity=".22" />
        </pattern>
      </defs>
      <circle cx="301" cy="166" r="140" fill="#0b6773" opacity=".28" />
      <g stroke="#61d2cf" strokeOpacity=".22">
        <path d="M25 273v-67h42v-56h46v32h25v-69h45v48h60v112m110 0v-96h77v-52h41v70h23v-37h39v63h33v52" />
        <path fill="url(#windows)" d="M67 273V150h46v123m25 0V113h45v160m247 0V125h41v148m23 0V158h39v115" />
        <path d="M148 113v-9h25v9m-13-9V83m281 42v-9h21v9m-10-9V94M4 273h592" />
      </g>
      <path d="M72 185C35 54 219 9 279 78S413 102 479 69" stroke="#59dacc" strokeWidth="2" strokeDasharray="5 8" strokeLinecap="round" />
      <circle cx="72" cy="185" r="5" fill="#61e0d3" />
      <g className="delivery-pin">
        <path d="M479 74q-23-24-23-37a23 23 0 1 1 46 0q0 13-23 37" fill="url(#scooter-box)" />
        <circle cx="479" cy="37" r="9" fill="#fff" />
      </g>
      <ellipse cx="297" cy="278" rx="200" ry="12" fill="#041d2b" opacity=".78" />
      <g strokeLinecap="round" strokeLinejoin="round">
        {[195, 406].map((x) => (
          <g key={x}>
            <circle cx={x} cy="241" r="38" fill="#061b2b" stroke="#214955" strokeWidth="3" />
            <circle cx={x} cy="241" r="24" stroke="#aec8cc" strokeWidth="6" fill="#305769" />
            <circle cx={x} cy="241" r="11" fill="#97b9bd" />
          </g>
        ))}
        <path d="M406 241l-32-74M363 113l-23-41" stroke="#adc9ce" strokeWidth="9" />
        <ellipse cx="338" cy="71" rx="13" ry="9" fill="#153849" stroke="#8fb7c0" strokeWidth="3" />
        <path d="M328 240H202l-4-18h129l34-82 18 13z" fill="#102e40" />
        <path d="M363 222c16-40 75-43 88 5-30-18-57-19-88-5" fill="url(#scooter-body)" />
        <path d="M139 219q9-56 68-56h60l20 51h35q27-28 31-94l23-1 19 66q-25 7-46 42l-7 6h-71l-26-14z" fill="url(#scooter-body)" />
        <path d="M132 218q6-43 69-43h33q23 3 29 44z" fill="url(#scooter-body)" stroke="#46d8ce" strokeWidth="2" />
        <path d="M179 192h39m-44 8h35" stroke="#006c79" strokeWidth="4" />
        <path d="M213 244h45" stroke="#537783" strokeWidth="15" />
        <rect x="164" y="149" width="122" height="21" rx="10" fill="#091f2d" stroke="#325465" strokeWidth="2" />
        <path d="M346 119q0-18 37-18v28h-27z" fill="url(#scooter-body)" />
        <ellipse cx="385" cy="115" rx="7" ry="14" fill="#fff5cf" stroke="#ffad42" strokeWidth="4" />
        <path d="M324 119h35" stroke="#19394a" strokeWidth="10" />
        <rect x="145" y="79" width="97" height="72" rx="11" fill="url(#scooter-box)" />
        <path d="M147 95h93" stroke="#de590c" strokeWidth="3" />
        <svg x="168" y="101" width="51" height="42" viewBox="0 0 100 76">
          <OrduraLogo variant="mark" tone="mono-light" decorative className="size-full" />
        </svg>
        <path d="M88 122h43m-69 14h60m-26 14h31" stroke="#38c4bb" strokeWidth="3" />
      </g>
    </svg>
  );
}
