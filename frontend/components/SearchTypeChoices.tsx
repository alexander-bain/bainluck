"use client";

import type {
  SearchResultKind,
  SearchTypeChoicesDecision,
} from "@/lib/searchTypeChoices";

/**
 * Type-label picker shown on `/search` under 840: D when results span two or
 * more result types with no unique exact title match.
 */
export default function SearchTypeChoices({
  decision,
  query,
  totalCount,
  selectedType,
  onSelectType,
}: {
  decision: SearchTypeChoicesDecision;
  query: string;
  totalCount: number;
  selectedType: SearchResultKind | null;
  onSelectType: (next: SearchResultKind | null) => void;
}) {
  if (decision.mode !== "labeled-choices") return null;

  const groupsTotal = decision.groups.reduce((sum, group) => sum + group.count, 0);
  const shownTotal = Math.max(totalCount, groupsTotal);

  return (
    <div
      className="mb-6 rounded-card border border-surface-border bg-surface-card p-3.5"
      data-testid="search-type-choices"
    >
      <div className="text-sm font-semibold text-text-primary" data-testid="search-type-choices-heading">
        Multiple result types for &quot;{query}&quot;
      </div>
      <p className="mt-0.5 text-xs text-text-secondary">
        Pick a type or scan each labeled group below.
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => onSelectType(null)}
          aria-pressed={selectedType === null}
          data-testid="search-type-choice-all"
          className={`inline-flex min-h-[44px] items-center rounded-full px-3.5 text-xs font-semibold transition-colors ${
            selectedType === null
              ? "bg-text-primary text-surface-deep"
              : "border border-surface-border bg-surface-elevated text-text-secondary hover:text-text-primary"
          }`}
        >
          All ({shownTotal})
        </button>
        {decision.groups.map((group) => {
          const active = selectedType === group.kind;
          return (
            <button
              key={group.kind}
              type="button"
              onClick={() => onSelectType(active ? null : group.kind)}
              aria-pressed={active}
              data-testid={`search-type-choice-${group.kind}`}
              className={`inline-flex min-h-[44px] items-center rounded-full px-3.5 text-xs font-semibold transition-colors ${
                active
                  ? "bg-text-primary text-surface-deep"
                  : "border border-surface-border bg-surface-elevated text-text-primary hover:border-text-primary"
              }`}
            >
              {group.label} ({group.count})
            </button>
          );
        })}
      </div>
    </div>
  );
}
