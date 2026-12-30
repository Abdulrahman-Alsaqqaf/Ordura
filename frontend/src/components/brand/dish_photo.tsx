import { useState } from "react";
import { cn } from "@/lib/cn";
import { dish_photo_url } from "@/lib/restaurant_media";

export interface DishPhotoProps {
  readonly name: string;
  readonly imageUrl?: string | null;
  readonly className?: string;
}

/** Photo of a menu item, always beside its written name. Shows nothing when there is no photo. */
export function DishPhoto({ name, imageUrl, className }: DishPhotoProps) {
  const url = dish_photo_url(name, imageUrl);
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  if (!url || failedUrl === url) return null;
  return (
    <img
      src={url}
      alt=""
      loading="lazy"
      onError={() => setFailedUrl(url)}
      className={cn("h-12 w-12 shrink-0 rounded-[var(--primitive-radius-md)] object-cover", className)}
    />
  );
}
