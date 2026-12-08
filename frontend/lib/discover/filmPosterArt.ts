export interface FilmPosterArt {
  url?: string | null;
  kind?: string | null;
  detail?: string | null;
}

/**
 * Return the vetted TMDB poster URL when `art` represents a `tmdb_poster`
 * served over HTTPS from `image.tmdb.org`, or `null` otherwise.
 */
export function verifiedFilmPosterUrl(
  art: FilmPosterArt | null | undefined,
): string | null {
  if (!art || typeof art !== "object") return null;
  const kind = typeof art.kind === "string" ? art.kind.trim().toLowerCase() : "";
  if (kind !== "tmdb_poster") return null;
  const rawUrl = typeof art.url === "string" ? art.url.trim() : "";
  if (!rawUrl) return null;
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol !== "https:") return null;
    if (parsed.hostname.toLowerCase() !== "image.tmdb.org") return null;
    return rawUrl;
  } catch {
    return null;
  }
}
