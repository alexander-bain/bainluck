import type { FilmPosterArt } from "@/lib/discover/filmPosterArt";
import { teamTextColor } from "@/lib/teamColors";

/** The picture served beside one ranked row: a film's poster or a team's logo. */
export interface RankedRowArt extends FilmPosterArt {
  /** The team's own colour, `#RRGGBB`; empty when the server holds none (#14888). */
  accent_color?: string | null;
}

/** The team logo a row draws, or `null` when it was served none (#13776). */
export function teamLogoUrl(art: RankedRowArt | null | undefined): string | null {
  if (art?.kind !== "team_logo") return null;
  const url = typeof art.url === "string" ? art.url.trim() : "";
  return url.startsWith("https://") ? url : null;
}

/**
 * The bar colour of a row that draws its team's logo. `undefined` keeps the bar
 * the card already draws: no logo, no colour, or a colour too pale to see on white.
 */
export function teamBarColor(art: RankedRowArt | null | undefined): string | undefined {
  return teamLogoUrl(art) ? teamTextColor(art?.accent_color) : undefined;
}
