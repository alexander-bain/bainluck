"use client";

import React from "react";

import type { TuckedGamesLabel } from "@/lib/sports/tuckedGames";

/**
 * #14727 (268: A) — the row the Sports page folds a section's small-league games
 * behind. Shut, it is a card that says how many and from which leagues. Open, it
 * is a slim bar with the same words and "Hide", and the page draws the games
 * under it. One button in both states, so the keyboard's place is kept.
 */
export function TuckedGamesRow({
  label,
  open,
  controls,
  onToggle,
}: {
  label: TuckedGamesLabel;
  open: boolean;
  /** The id of the block the page draws the games in while this is open. */
  controls: string;
  onToggle: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={open}
      aria-controls={open ? controls : undefined}
      data-testid="tucked-games-row"
      className={`flex min-h-[44px] w-full items-center justify-between gap-3 rounded-xl border border-surface-border px-4 text-left ${
        open ? "bg-surface-deep py-2.5" : "bg-surface-card py-3 transition-shadow hover:shadow-sm"
      }`}
    >
      {open ? (
        <span className="min-w-0 text-xs font-medium text-kit-secondary">
          {label.leagues ? `${label.headline} · ${label.leagues}` : label.headline}
        </span>
      ) : (
        <span className="min-w-0">
          <span className="block text-sm font-semibold text-text-primary">{label.headline}</span>
          {label.leagues && (
            <span className="mt-0.5 block text-xs text-kit-secondary">{label.leagues}</span>
          )}
        </span>
      )}
      <span
        className={`flex shrink-0 items-center gap-1.5 text-xs font-semibold ${
          open ? "text-kit-accent" : "text-kit-secondary"
        }`}
      >
        {open && "Hide"}
        <svg
          aria-hidden="true"
          className={`h-4 w-4 ${open ? "rotate-180" : ""}`}
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2}
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="M19 9l-7 7-7-7" />
        </svg>
      </span>
    </button>
  );
}
