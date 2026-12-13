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

/**
 * Canonical file key for an image URL so TMDB size variants
 * (e.g. `w500` vs `w780`) of the same poster compare equal (#15166).
 */
export function posterImageIdentityKey(url: string | null | undefined): string | null {
  const trimmed = typeof url === "string" ? url.trim() : "";
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.hostname.toLowerCase() === "image.tmdb.org") {
      const normalizedPath = parsed.pathname.replace(/^\/t\/p\/[^/]+\//i, "");
      return `tmdb:${normalizedPath.toLowerCase()}`;
    }
    return `${parsed.origin}${parsed.pathname}`.toLowerCase();
  } catch {
    return trimmed.toLowerCase();
  }
}
