"use client";

import { useState } from "react";
import { teamLogoUrl, type RankedRowArt } from "@/lib/discover/rankedRowArt";
import { teamCrestInitials } from "@/lib/teamShortName";

/**
 * #13776 — a ranked row's team logo, in the same quiet circle the iPhone app draws.
 * A row with no logo beside rows that have one shows its initials there, so the
 * names stay in one line; so does a logo that fails to load.
 */
export function RowTeamLogo({
  art,
  name,
  testId,
  sizeClass = "h-7 w-7",
}: {
  art?: RankedRowArt | null;
  name: string;
  testId: string;
  sizeClass?: string;
}) {
  const url = teamLogoUrl(art);
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const drawsLogo = url !== null && failedUrl !== url;

  return (
    <span
      aria-hidden="true"
      data-testid={drawsLogo ? testId : `${testId}-initials`}
      className={`inline-flex shrink-0 items-center justify-center overflow-hidden rounded-full border border-surface-border bg-surface-elevated text-[10px] font-bold leading-none text-text-secondary ${sizeClass}`}
    >
      {drawsLogo ? (
        <img
          src={url}
          alt=""
          loading="lazy"
          decoding="async"
          onError={() => setFailedUrl(url)}
          className="h-4/5 w-4/5 object-contain"
        />
      ) : (
        teamCrestInitials(name)
      )}
    </span>
  );
}
