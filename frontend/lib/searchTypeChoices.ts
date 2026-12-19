import { buildTeamPageUrl } from "@/lib/teamUrls";
import type {
  Event,
  FuturesFamily,
  FuturesMarket,
  SearchEventConcept,
  SearchTeam,
} from "@/lib/types";

export type SearchResultKind =
  | "team"
  | "event"
  | "futures"
  | "event_concept"
  | "collection";

export interface SearchTypeGroupSummary {
  kind: SearchResultKind;
  label: string;
  singularLabel: string;
  count: number;
}

export interface ExactTitleHit {
  kind: SearchResultKind;
  title: string;
}

export interface SearchTypeChoicesDecision {
  mode: "empty" | "single-type" | "exact-hit" | "labeled-choices";
  groups: SearchTypeGroupSummary[];
  uniqueExactHit: ExactTitleHit | null;
}

const KIND_META: Record<SearchResultKind, { label: string; singularLabel: string }> = {
  collection: { label: "Collections", singularLabel: "Collection" },
  event_concept: { label: "Events", singularLabel: "Event" },
  team: { label: "Teams", singularLabel: "Team" },
  event: { label: "Games", singularLabel: "Game" },
  futures: { label: "Markets", singularLabel: "Market" },
};

const KIND_ORDER: readonly SearchResultKind[] = [
  "collection",
  "event_concept",
  "team",
  "event",
  "futures",
];

/**
 * Normalize a result title or query for exact-title equality (#15847 / 840: D).
 * Preserves Unicode letters/digits so non-Latin suffixes stay distinct.
 */
export function normalizeSearchTitle(value: string): string {
  if (typeof value !== "string") return "";
  return value
    .toLowerCase()
    .replace(/['’`]/g, "")
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();
}

/** Match `SearchTeamCard`'s render guard so null/unmapped `sport_key` rows never form a phantom `Teams` pill or count. */
export function hasSearchTeamPage(team: Pick<SearchTeam, "name" | "sport_key">): boolean {
  if (!team || typeof team !== "object" || typeof team.name !== "string") return false;
  return Boolean(buildTeamPageUrl(team.name, team.sport_key));
}

function eventCandidateTitles(event: Event): string[] {
  const candidates: string[] = [];
  const away = (event.away_team ?? "").trim();
  const home = (event.home_team ?? "").trim();
  if (away && home) {
    candidates.push(`${away} vs ${home}`, `${away} at ${home}`, `${away} v ${home}`);
  } else if (away) {
    candidates.push(away);
  } else if (home) {
    candidates.push(home);
  }
  const eventName = (event as Event & { name?: string | null }).name;
  if (typeof eventName === "string" && eventName.trim()) {
    candidates.push(eventName.trim());
  }
  return candidates;
}

/**
 * Classify submitted search results under 840: D:
 * - One result type present -> `single-type` (no extra disambiguation bar)
 * - Two or more result types AND one unique exact title match -> `exact-hit`
 * - Two or more result types AND zero or >= 2 exact title matches -> `labeled-choices`
 */
export function classifySearchTypeChoices(input: {
  query: string;
  teams: readonly SearchTeam[];
  events: readonly Event[];
  eventsTotalCount?: number;
  futures: readonly FuturesMarket[];
  families?: readonly FuturesFamily[];
  eventConcepts?: readonly SearchEventConcept[];
  collections?: readonly { slug: string; title?: string | null; name?: string | null }[];
}): SearchTypeChoicesDecision {
  const linkedTeams = input.teams.filter((team) => hasSearchTeamPage(team));
  const families = input.families ?? [];
  const eventConcepts = input.eventConcepts ?? [];
  const collections = input.collections ?? [];

  const futuresById = new Map<number, FuturesMarket>();
  const familyShownIdsSet = new Set<number>();
  for (const m of input.futures) futuresById.set(m.id, m);
  for (const family of families) {
    futuresById.set(family.headline.id, family.headline);
    familyShownIdsSet.add(family.headline.id);
    for (const member of family.members) {
      futuresById.set(member.id, member);
      familyShownIdsSet.add(member.id);
    }
  }
  const flatFuturesCount = input.futures.filter((m) => !familyShownIdsSet.has(m.id)).length;

  const counts: Record<SearchResultKind, number> = {
    collection: collections.length,
    event_concept: eventConcepts.length,
    team: linkedTeams.length,
    event:
      input.events.length > 0
        ? Math.max(input.events.length, input.eventsTotalCount ?? 0)
        : 0,
    futures: families.length + flatFuturesCount,
  };

  const groups: SearchTypeGroupSummary[] = [];
  for (const kind of KIND_ORDER) {
    if (counts[kind] > 0) {
      groups.push({
        kind,
        label: KIND_META[kind].label,
        singularLabel: KIND_META[kind].singularLabel,
        count: counts[kind],
      });
    }
  }

  if (groups.length === 0) {
    return { mode: "empty", groups: [], uniqueExactHit: null };
  }

  const normQuery = normalizeSearchTitle(input.query);
  const exactHits: ExactTitleHit[] = [];

  if (normQuery.length > 0) {
    for (const col of collections) {
      const colTitle = (col.title ?? col.name ?? "").trim();
      if (colTitle && normalizeSearchTitle(colTitle) === normQuery) {
        exactHits.push({ kind: "collection", title: colTitle });
      }
    }
    for (const ec of eventConcepts) {
      if (normalizeSearchTitle(ec.name) === normQuery) {
        exactHits.push({ kind: "event_concept", title: ec.name });
      }
    }
    for (const team of linkedTeams) {
      if (normalizeSearchTitle(team.name) === normQuery) {
        exactHits.push({ kind: "team", title: team.name });
      }
    }
    for (const ev of input.events) {
      const matched = eventCandidateTitles(ev).find(
        (title) => normalizeSearchTitle(title) === normQuery,
      );
      if (matched) {
        exactHits.push({ kind: "event", title: matched });
      }
    }
    for (const m of futuresById.values()) {
      if (normalizeSearchTitle(m.name) === normQuery) {
        exactHits.push({ kind: "futures", title: m.name });
      }
    }
  }

  const uniqueExactHit = exactHits.length === 1 ? exactHits[0] : null;

  if (groups.length < 2) {
    return { mode: "single-type", groups, uniqueExactHit };
  }

  if (uniqueExactHit) {
    return { mode: "exact-hit", groups, uniqueExactHit };
  }

  return { mode: "labeled-choices", groups, uniqueExactHit: null };
}
