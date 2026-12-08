"use client";

import { useEffect, useState } from "react";
import { verifiedFilmPosterUrl, type FilmPosterArt } from "@/lib/discover/filmPosterArt";

export function FilmPosterThumb({
  art,
  widthClass = "w-7",
  heightClass = "h-[42px]",
  testId = "film-poster-thumb",
  reserveSlot = false,
}: {
  art?: FilmPosterArt | null;
  widthClass?: string;
  heightClass?: string;
  testId?: string;
  reserveSlot?: boolean;
}) {
  const url = verifiedFilmPosterUrl(art);
  const [failedUrl, setFailedUrl] = useState<string | null>(null);

  useEffect(() => {
    setFailedUrl(null);
  }, [url]);

  if (!url || failedUrl === url) {
    if (!reserveSlot) return null;
    return (
      <span
        aria-hidden="true"
        data-testid={`${testId}-spacer`}
        className={`shrink-0 ${widthClass} ${heightClass}`}
      />
    );
  }

  return (
    <img
      src={url}
      alt=""
      aria-hidden="true"
      loading="lazy"
      decoding="async"
      onError={() => setFailedUrl(url)}
      data-testid={testId}
      className={`shrink-0 rounded-md border border-surface-border bg-surface-elevated object-cover object-top ${widthClass} ${heightClass}`}
    />
  );
}
