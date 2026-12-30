import { clampWords, type UnfurlCardRow } from "@/components/og/UnfurlCard";
import type { CollectionHub, CollectionMember } from "@/lib/collections";
import { heroOutcome } from "@/lib/discover/heroOutcome";
import { hasNoReportedResultForShare, isFinishedForShare, shareForecastPercents } from "@/lib/eventShareMeta";
import { formatOpenShareProbability } from "@/lib/share";
import { namesAPerson } from "@/lib/teamShortName";
import type { FeedEventData, FeedFuturesData } from "@/lib/types";

/**
 * #13103: the picture sent with a shared set shows the set. Its first rows, each
 * with its chance, and when those chances were read: the picture outlives the
 * number, so no row is drawn without a reading time.
 */
const SHARE_ROWS = 3;
const SUBLABEL_MAX = 48;
const SETTLED_MARKET_STATUSES = new Set(["resolved", "closed", "settled", "finalized", "final", "withdrawn"]);

type SetGameCard = FeedEventData & { current_odds?: { captured_at?: string | null } };
type SetMarketCard = FeedFuturesData & { prices_updated_at?: string | null; settled_winner?: string };

interface ReadRow {
  row: UnfurlCardRow;
  readAt: number;
}

function readTime(iso: string | null | undefined): number | null {
  const at = iso ? Date.parse(iso) : Number.NaN;
  return Number.isFinite(at) ? at : null;
}

/** The favored side of an open game, by the pair the set's own card prints. */
function gameRow(card: SetGameCard): ReadRow | null {
  const readAt = readTime(card.current_odds?.captured_at);
  if (readAt === null || isFinishedForShare(card) || hasNoReportedResultForShare(card)) return null;
  const percents = shareForecastPercents(card);
  const home = card.current_odds?.home_probability, away = card.current_odds?.away_probability;
  if (!percents || home == null || away == null) return null;
  const homeLeads = home >= away;
  return {
    readAt,
    row: {
      name: homeLeads ? card.home_team : card.away_team,
      probability: homeLeads ? percents.home : percents.away,
      fraction: homeLeads ? home : away,
      sublabel: clampWords(`${card.away_team} ${namesAPerson(card.sport) ? "vs" : "at"} ${card.home_team}`, SUBLABEL_MAX),
    },
  };
}

/** The answer an open market leads with, over the market's own name. */
function marketRow(card: SetMarketCard): ReadRow | null {
  const readAt = readTime(card.prices_updated_at);
  if (readAt === null || SETTLED_MARKET_STATUSES.has(card.status) || card.resolved || card.settled_winner) return null;
  const priced = (card.top_outcomes ?? [])
    .filter((outcome) => typeof outcome.probability === "number")
    .sort((a, b) => b.probability! - a.probability!);
  const leader = heroOutcome(priced, card.name);
  const probability = formatOpenShareProbability(leader?.probability, { rendered: leader?.rendered_percent });
  if (!leader?.name?.trim() || leader.probability == null || !probability) return null;
  return {
    readAt,
    row: {
      name: leader.name.trim(),
      probability,
      fraction: leader.probability,
      sublabel: clampWords(card.name, SUBLABEL_MAX),
    },
  };
}

function asOfNote(readAt: number): string {
  const at = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Los_Angeles",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(new Date(readAt));
  // Newer engines put a narrow space before AM and PM; the picture's font has no such letter.
  return `As of ${at.replace(/\u202f/g, " ")} PT`;
}

/**
 * The first open members of a published set, in the set's own order, and the
 * oldest reading among them. Settled members, and members with no chance or no
 * reading time, are passed over. No row at all means no note.
 */
export function collectionShareRows(hub: CollectionHub): { rows: UnfurlCardRow[]; note: string | null } {
  if (hub.state !== "published") return { rows: [], note: null };
  const seen = new Set<string>();
  const read: ReadRow[] = [];
  const members: CollectionMember[] = [...hub.sections.flatMap((section) => section.members), ...hub.members];
  for (const member of members) {
    if (read.length === SHARE_ROWS) break;
    if (seen.has(member.key)) continue;
    seen.add(member.key);
    const row = member.type === "event"
      ? gameRow(member.item.data as SetGameCard)
      : marketRow(member.item.data as SetMarketCard);
    if (row) read.push(row);
  }
  if (read.length === 0) return { rows: [], note: null };
  return { rows: read.map(({ row }) => row), note: asOfNote(Math.min(...read.map(({ readAt }) => readAt))) };
}
