import { useEffect } from "react";
import { fetchChampionshipGrid } from "@/lib/api";
import type { ChampionshipGridResponse } from "@/lib/types";

/** The full grid page asks this often too (`/playoffs/[sport]`). */
export const GRID_REREAD_MS = 60_000;

/**
 * Keep a championship grid on an open page in step with the sections around it (#13609).
 *
 * The server answers at once with its copy, and rebuilds the copy behind that answer when it is
 * more than five minutes old. So the page has to ask again to show the new one. It asks only
 * while somebody can see it, and a read that fails or comes back empty leaves the grid alone.
 *
 * `gridSlug` is null until the page has a grid to keep up.
 */
export function useGridReread(
  gridSlug: string | null,
  onGrid: (grid: ChampionshipGridResponse) => void
): void {
  useEffect(() => {
    if (!gridSlug) return;
    let left = false;
    const timer = setInterval(() => {
      if (document.visibilityState === "hidden") return;
      fetchChampionshipGrid(gridSlug).then(
        (next) => {
          if (!left && next?.teams?.length) onGrid(next);
        },
        () => undefined
      );
    }, GRID_REREAD_MS);
    return () => {
      left = true;
      clearInterval(timer);
    };
  }, [gridSlug, onGrid]);
}
