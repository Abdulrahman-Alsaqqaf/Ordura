/**
 * Logos and dish photos of the seven Sanaa restaurants, under `/media/<slug>/`.
 *
 * Every picture is a real photograph or the restaurant's own logo. Where each one comes from
 * and its licence are in `docs/development/photo_sources.md` and `/photo-credits.html`.
 * Same set as `shared/restaurant_media.ts` in Ordura-Partners.
 */
export interface RestaurantMedia {
  readonly slug: string;
  /** False where the restaurant's own logo has not been found. Never stand in another picture. */
  readonly hasLogo: boolean;
  /** Dish name in the menu → photo file name. */
  readonly dishes: Readonly<Record<string, string>>;
}

export const RESTAURANT_MEDIA: Readonly<Record<string, RestaurantMedia>> = {
  "الشيباني جولدن": {
    slug: "sanaa-shaibani-golden",
    hasLogo: true,
    dishes: {
      "بروست دجاج": "chicken-broast",
      "أصابع سمك بروست": "fish-broast",
      "ربع بروست صدر": "breast-broast",
      "نفر شبس": "fries",
      "نفر ثومة": "garlic",
      "صوص": "sauce",
    },
  },
  "شواية الطازج": {
    slug: "sanaa-shawaya-altazaj",
    hasLogo: true,
    dishes: {
      "حبة دجاج شواية": "rotisserie-whole",
      "حبة دجاج فحم": "charcoal-whole",
      "ربع دجاج فحم": "charcoal-quarter",
      "نفر الرز": "rice",
      "نص دجاج شواية": "half-grill",
      "نص دجاج فحم": "half-coal",
    },
  },
  "باستري بايونير": {
    slug: "sanaa-pastry-pioneer",
    hasLogo: true,
    dishes: {
      "برجريتزا": "burger-pizza",
      "بيتزا رانش": "ranch-pizza",
      "زنجر": "zinger",
      "بروست قطعتين": "broast-two",
      "برجريتزا + زنجر": "combo-1",
      "بيتزا رانش + بروست قطعتين": "combo-2",
    },
  },
  "المذاق الراقي": {
    slug: "sanaa-almathaq-alraqi",
    hasLogo: true,
    dishes: {
      "بروست": "broast",
      "مضغوط": "madghoot",
      "دجاج مشوي": "grilled-chicken",
      "عصير مشكل": "mixed-juice",
      "دجاج فحم": "coal",
    },
  },
  "مطعم القلعة": {
    slug: "sanaa-castle",
    hasLogo: true,
    dishes: {
      "نصف زربيان دجاج": "chicken-zurbian",
      "زربيان لحم": "lamb-zurbian",
      "نصف دجاج محمر تندوري": "tandoori-half",
      "فتة بر": "wheat-fatta",
      "نصف زربيان دجاج + نصف دجاج محمر تندوري": "combo-1",
      "زربيان لحم + فتة بر": "combo-2",
    },
  },
  "مطعم حازم": {
    slug: "sanaa-hazem",
    hasLogo: true,
    dishes: {
      "شاورما عربي كبير": "shawarma-large",
      "شاورما عربي كبير بالجبن": "shawarma-cheese",
      "شاورما عربي وسط": "shawarma-medium",
      "تورتيلا فاهيتا": "fajita-tortilla",
      "شاورما عربي كبير + شاورما عربي وسط": "combo-1",
      "شاورما عربي كبير بالجبن + تورتيلا فاهيتا": "combo-2",
    },
  },
  "داونتاون": {
    slug: "sanaa-downtown",
    hasLogo: false,
    dishes: {
      "موهيتو بلو بيري": "blueberry-mojito",
      "موهيتو روز بيري": "roseberry-mojito",
      "موهيتو رمان": "pomegranate-mojito",
      "شبس بجبن الشيدر والهالبينو": "cheddar-fries",
      "آيس تي خوخ": "peach-tea",
      "مشروب غازي": "soda",
      "ماء": "water",
      "ليفت أب": "lift-up",
    },
  },
};

function normalize_ar(raw: string | null | undefined): string {
  return (raw ?? "")
    .trim()
    .replace(/[\u0640\u064B-\u065F]/g, "")
    .replace(/[أإآ]/g, "ا")
    .replace(/ى/g, "ي")
    .replace(/ة/g, "ه");
}

const MEDIA_ROOT = `${import.meta.env.BASE_URL}media`;

const LOGOS: ReadonlyMap<string, string> = new Map(
  Object.entries(RESTAURANT_MEDIA)
    .filter(([, media]) => media.hasLogo)
    .map(([name, media]) => [normalize_ar(name), `${MEDIA_ROOT}/${media.slug}/logo.webp`]),
);

const DISH_PHOTOS: ReadonlyMap<string, string> = new Map(
  Object.values(RESTAURANT_MEDIA).flatMap((media) =>
    Object.entries(media.dishes).map(
      ([dish, file]) => [normalize_ar(dish), `${MEDIA_ROOT}/${media.slug}/${file}.webp`] as const,
    ),
  ),
);

export function restaurant_logo_url(name: string | null | undefined): string | null {
  return LOGOS.get(normalize_ar(name)) ?? null;
}

/** A full web address saved on the item wins; a bare path belongs to the delivery apps, not here. */
export function dish_photo_url(name: string, savedUrl?: string | null): string | null {
  if (savedUrl && /^https:\/\//.test(savedUrl)) return savedUrl;
  return DISH_PHOTOS.get(normalize_ar(name)) ?? null;
}
