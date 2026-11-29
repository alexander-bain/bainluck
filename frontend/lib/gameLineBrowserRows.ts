import { outcomeRowVerdict } from "@/components/futures/OutcomeRow";
import type { GameMarketsResponse } from "@/lib/api";
import { eventSideForLabel } from "@/lib/otherMarketGroups";
import { sourceIsStale } from "@/lib/sourceAge";

export type TeamTotalRow = GameMarketsResponse["team_totals"][number];
export type PeriodMarketRow = GameMarketsResponse["period_markets"][number];

export interface NormalizedOutcomeLeg {
  key: string;
  label: string;
  probability: number | null;
  verdict: "won" | "lost" | null;
  stale: boolean;
}

export interface NormalizedLineRow {
  key: string;
  group: "Team scoring" | "Periods";
  title: string;
  search: string;
  periodKey: string | null;
  outcomes: NormalizedOutcomeLeg[];
  anyStale: boolean;
}

const PERIOD_GAME_ORDER: Record<string, number> = {
  "1Q": 10,
  "2Q": 20,
  "1H": 25,
  "3Q": 30,
  "4Q": 40,
  "2H": 45,
  "1P": 10,
  "2P": 20,
  "3P": 30,
  "1I": 11,
  "2I": 12,
  "3I": 13,
  "4I": 14,
  "5I": 15,
  F5: 16,
  "6I": 26,
  "7I": 27,
  "8I": 28,
  "9I": 29,
  OT: 50,
};

const PERIOD_WINNER_DISPLAY_NAMES: Record<string, string> = {
  "1Q": "First quarter",
  "2Q": "Second quarter",
  "1H": "First half",
  "3Q": "Third quarter",
  "4Q": "Fourth quarter",
  "2H": "Second half",
  "1P": "First period",
  "2P": "Second period",
  "3P": "Third period",
  F5: "First 5 innings",
  OT: "Overtime",
};

const ORDINAL_INNING: Record<string, string> = {
  "1I": "1st inning",
  "2I": "2nd inning",
  "3I": "3rd inning",
  "4I": "4th inning",
  "5I": "5th inning",
  "6I": "6th inning",
  "7I": "7th inning",
  "8I": "8th inning",
  "9I": "9th inning",
};

const PERIOD_WINNER_TYPES = new Set([
  "quarter_winner",
  "half_winner",
  "period_winner",
  "inning_winner",
  "set_winner",
]);

const CITY_ABBREVIATIONS: Record<string, string[]> = {
  phi: ["philadelphia"],
  jac: ["jacksonville"],
  jax: ["jacksonville"],
  ny: ["new", "york"],
  la: ["los", "angeles"],
  sf: ["san", "francisco"],
  tb: ["tampa", "bay"],
  kc: ["kansas", "city"],
  gb: ["green", "bay"],
  no: ["new", "orleans"],
  ne: ["new", "england"],
  lv: ["las", "vegas"],
};

function isOver(outcome: string): boolean {
  return /\bover\b/i.test(outcome);
}

function isUnderLeg(outcome: string): boolean {
  return !isOver(outcome) && /^\s*(under\b|no\s*$)/i.test(outcome);
}

function expandedNameTokens(value: string): string[] {
  const raw = value
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter(Boolean);
  const out: string[] = [];
  for (let i = 0; i < raw.length; i += 1) {
    const t = raw[i];
    if (i === 0 && t in CITY_ABBREVIATIONS) {
      out.push(...CITY_ABBREVIATIONS[t]);
    } else if (t === "st" && i > 0) {
      out.push("state");
    } else {
      out.push(t);
    }
  }
  return out;
}

function expandedSideForLabel(
  label: string,
  homeTeam?: string | null,
  awayTeam?: string | null,
): "home" | "away" | null {
  const strict = eventSideForLabel(label, homeTeam, awayTeam);
  if (strict) return strict;
  if (!homeTeam || !awayTeam) return null;
  const sideTokens = expandedNameTokens(label);
  if (sideTokens.length === 0) return null;
  const matches = (team: string) => {
    const teamTokens = expandedNameTokens(team);
    if (teamTokens.length === 0) return false;
    const teamSet = new Set(teamTokens);
    const sideSet = new Set(sideTokens);
    return (
      sideTokens.every((t) => teamSet.has(t)) ||
      teamTokens.every((t) => sideSet.has(t))
    );
  };
  const isHome = matches(homeTeam);
  const isAway = matches(awayTeam);
  if (isHome === isAway) return null;
  return isHome ? "home" : "away";
}

/**
 * Strip repeated `<Side A> vs <Side B>: ` (or ` - `) matchup prefixes so every
 * row under "Team scoring & period lines" names only the question itself.
 */
export function stripMatchupPrefix(
  marketName: string | null | undefined,
  homeTeam?: string | null,
  awayTeam?: string | null,
): string {
  const name = (marketName ?? "").trim();
  if (!name) return "";

  const colonIdx = name.indexOf(":");
  if (colonIdx > 0) {
    const prefix = name.slice(0, colonIdx).trim();
    const rest = name.slice(colonIdx + 1).trim();
    if (rest) {
      const sides = prefix.split(/\s+(?:vs\.?|v\.?|@)\s+/i);
      if (sides.length === 2 && sides[0].trim() && sides[1].trim()) {
        if (!homeTeam || !awayTeam) return rest;
        const first = expandedSideForLabel(sides[0], homeTeam, awayTeam);
        const second = expandedSideForLabel(sides[1], homeTeam, awayTeam);
        if (first && second && first !== second) return rest;
      }
    }
  }

  const dashMatch = name.match(
    /^(.+?)\s+(?:vs\.?|v\.?|@)\s+(.+?)\s+[-–—]\s+(.+)$/i,
  );
  if (dashMatch) {
    const [, sideA, sideB, rest] = dashMatch;
    if (rest.trim()) {
      if (!homeTeam || !awayTeam) return rest.trim();
      const first = expandedSideForLabel(sideA, homeTeam, awayTeam);
      const second = expandedSideForLabel(sideB, homeTeam, awayTeam);
      if (first && second && first !== second) return rest.trim();
    }
  }

  return name;
}

/** Remove matchup prefix and banned "Moneyline" jargon from a line title. */
export function sanitizeLineTitle(
  marketName: string | null | undefined,
  homeTeam?: string | null,
  awayTeam?: string | null,
): string {
  const stripped = stripMatchupPrefix(marketName, homeTeam, awayTeam);
  return stripped
    .replace(/\bmoneyline\b/gi, "Winner")
    .replace(/\s{2,}/g, " ")
    .trim();
}

/** Normalize raw `period` or title wording into a canonical period token (e.g. `1Q`, `1H`, `3Q`). */
export function canonicalPeriodKey(
  period: string | null | undefined,
  marketName?: string | null,
): string | null {
  const raw = (period ?? "").trim().toUpperCase();
  if (raw) {
    if (raw === "H1" || raw === "1ST HALF") return "1H";
    if (raw === "H2" || raw === "2ND HALF") return "2H";
    if (raw === "Q1") return "1Q";
    if (raw === "Q2") return "2Q";
    if (raw === "Q3") return "3Q";
    if (raw === "Q4") return "4Q";
    if (raw === "F5" || raw === "1ST 5 INNINGS") return "F5";
    return raw;
  }

  const text = (marketName ?? "").trim();
  if (!text) return null;
  if (/\b(?:first\s+5|1st\s+5|f5)\b/i.test(text)) return "F5";
  if (/\b(?:1st\s+quarter|first\s+quarter|1q)\b/i.test(text)) return "1Q";
  if (/\b(?:2nd\s+quarter|second\s+quarter|2q)\b/i.test(text)) return "2Q";
  if (/\b(?:1st\s+half|first\s+half|1h)\b/i.test(text)) return "1H";
  if (/\b(?:3rd\s+quarter|third\s+quarter|3q)\b/i.test(text)) return "3Q";
  if (/\b(?:4th\s+quarter|fourth\s+quarter|4q)\b/i.test(text)) return "4Q";
  if (/\b(?:2nd\s+half|second\s+half|2h)\b/i.test(text)) return "2H";
  if (/\b(?:1st\s+period|first\s+period|1p)\b/i.test(text)) return "1P";
  if (/\b(?:2nd\s+period|second\s+period|2p)\b/i.test(text)) return "2P";
  if (/\b(?:3rd\s+period|third\s+period|3p)\b/i.test(text)) return "3P";
  const inningMatch = text.match(/\b([1-9])(?:st|nd|rd|th)\s+inning\b/i);
  if (inningMatch) return `${inningMatch[1]}I`;
  if (/\bovertime\b|\bot\b/i.test(text)) return "OT";
  return null;
}

export function periodGameOrderRank(periodKey: string | null): number {
  if (!periodKey) return 999;
  return PERIOD_GAME_ORDER[periodKey] ?? 900;
}

function periodWinnerDisplayName(
  periodKey: string | null,
  fallbackTitle: string,
): string {
  if (periodKey && periodKey in PERIOD_WINNER_DISPLAY_NAMES) {
    return PERIOD_WINNER_DISPLAY_NAMES[periodKey];
  }
  if (periodKey && periodKey in ORDINAL_INNING) {
    return ORDINAL_INNING[periodKey];
  }
  return fallbackTitle;
}

function isPeriodWinnerRow(row: PeriodMarketRow): boolean {
  if (PERIOD_WINNER_TYPES.has(row.market_type)) return true;
  if (row.threshold != null || row.over_probability != null) return false;
  return (
    /\b(?:winner|moneyline)\b/i.test(row.market_name) &&
    !/\b(?:spread|total|o\/u|over|under)\b/i.test(row.market_name)
  );
}

function isTieOutcome(outcome: string): boolean {
  return /^(?:tie|draw)$/i.test(outcome.trim());
}

interface PeriodWinnerCandidate {
  leg: PeriodMarketRow;
  sideKey: string;
  sortOrder: number;
  label: string;
}

/**
 * Build ordered, deduplicated period-winner rows: strictly one row per period
 * in game order (1Q, 2Q, 1H, 3Q, 4Q, 2H, OT), with both teams and Tie on that row.
 */
function buildPeriodWinnerRows({
  rows,
  homeTeam,
  awayTeam,
  settled,
  live,
  now,
}: {
  rows: PeriodMarketRow[];
  homeTeam?: string | null;
  awayTeam?: string | null;
  settled: boolean;
  live: boolean;
  now: number;
}): NormalizedLineRow[] {
  const byPeriod = new Map<string, PeriodMarketRow[]>();
  for (const row of rows) {
    const pKey = canonicalPeriodKey(row.period, row.market_name);
    const groupKey =
      pKey ?? `title:${sanitizeLineTitle(row.market_name, homeTeam, awayTeam)}`;
    const bucket = byPeriod.get(groupKey);
    if (bucket) bucket.push(row);
    else byPeriod.set(groupKey, [row]);
  }

  const results: Array<{ rank: number; line: NormalizedLineRow }> = [];

  for (const [groupKey, groupRows] of byPeriod.entries()) {
    const periodKey = groupKey.startsWith("title:") ? null : groupKey;
    const bySourceMarket = new Map<string, PeriodMarketRow[]>();
    for (const r of groupRows) {
      const mk = `${r.source}|${r.market_name}`;
      const list = bySourceMarket.get(mk);
      if (list) list.push(r);
      else bySourceMarket.set(mk, [r]);
    }

    const marketGroups = Array.from(bySourceMarket.values());
    const threeWayGroups = marketGroups.filter((g) =>
      g.some((r) => isTieOutcome(r.outcome_name)),
    );
    // Never blend 2-way Draw-No-Bet quotes with 3-way (Team A / Team B / Tie) markets.
    const chosenGroups =
      threeWayGroups.length > 0 ? threeWayGroups : marketGroups;

    const chosenRows = chosenGroups.flat();
    const legsBySide = new Map<string, PeriodWinnerCandidate[]>();
    let unknownSideIdx = 0;

    for (const row of chosenRows) {
      const outcome = row.outcome_name.trim();
      let sideKey: string;
      let sortOrder: number;
      if (isTieOutcome(outcome)) {
        sideKey = "tie";
        sortOrder = 50;
      } else {
        const side = expandedSideForLabel(outcome, homeTeam, awayTeam);
        if (side === "away") {
          sideKey = "away";
          sortOrder = 0;
        } else if (side === "home") {
          sideKey = "home";
          sortOrder = 1;
        } else {
          sideKey = `other:${outcome.toLowerCase()}`;
          sortOrder = 10 + unknownSideIdx;
          unknownSideIdx += 1;
        }
      }

      const cand: PeriodWinnerCandidate = {
        leg: row,
        sideKey,
        sortOrder,
        label: isTieOutcome(outcome) ? "Tie" : outcome,
      };
      const existing = legsBySide.get(sideKey);
      if (existing) existing.push(cand);
      else legsBySide.set(sideKey, [cand]);
    }

    const orderedSides = Array.from(legsBySide.entries()).sort(
      (a, b) => a[1][0].sortOrder - b[1][0].sortOrder,
    );

    const anyAuthoritativeWin = chosenRows.some(
      (r) => outcomeRowVerdict(r, settled) === "won",
    );

    let rowAnyStale = false;
    const outcomes: NormalizedOutcomeLeg[] = orderedSides.map(
      ([sideKey, candidates]) => {
        // Pick fullest clean label for the side.
        const label = candidates
          .map((c) => c.label)
          .sort((a, b) => b.length - a.length)[0];

        let wonCount = 0;
        let lostCount = 0;
        const freshProbs: number[] = [];
        let sawStale = false;

        for (const { leg } of candidates) {
          const served = outcomeRowVerdict(leg, settled);
          if (served === "won") wonCount += 1;
          else if (served === "lost") lostCount += 1;

          const p = leg.probability;
          if (typeof p === "number" && Number.isFinite(p)) {
            if (live && sourceIsStale(leg.observed_at, now)) {
              sawStale = true;
            } else {
              freshProbs.push(p);
            }
          }
        }

        const verdict: "won" | "lost" | null =
          wonCount > 0 ? "won" : lostCount > 0 ? "lost" : null;
        if (sawStale && verdict == null) rowAnyStale = true;

        let probability: number | null = null;
        if (verdict == null && !(live && anyAuthoritativeWin) && freshProbs.length > 0) {
          probability =
            freshProbs.reduce((acc, v) => acc + v, 0) / freshProbs.length;
        }

        return {
          key: sideKey,
          label,
          probability,
          verdict,
          stale: sawStale && verdict == null && probability == null,
        };
      },
    );

    const fallbackTitle = sanitizeLineTitle(
      chosenRows[0]?.market_name,
      homeTeam,
      awayTeam,
    );
    const title = periodWinnerDisplayName(periodKey, fallbackTitle);
    const searchParts = [
      title,
      ...outcomes.map((o) => o.label),
      ...chosenRows.map((r) => `${r.market_name} ${r.outcome_name}`),
    ];

    results.push({
      rank: periodGameOrderRank(periodKey),
      line: {
        key: `Periods-winner-${groupKey}`,
        group: "Periods",
        title,
        search: searchParts.join(" "),
        periodKey,
        outcomes,
        anyStale: rowAnyStale,
      },
    });
  }

  results.sort((a, b) => a.rank - b.rank);
  return results.map((r) => r.line);
}

function buildStandardGroupRows({
  group,
  rows,
  homeTeam,
  awayTeam,
  settled,
  live,
  now,
}: {
  group: "Team scoring" | "Periods";
  rows: Array<TeamTotalRow | PeriodMarketRow>;
  homeTeam?: string | null;
  awayTeam?: string | null;
  settled: boolean;
  live: boolean;
  now: number;
}): Array<{ rank: number; index: number; line: NormalizedLineRow }> {
  const lineKey = (row: {
    market_name: string;
    threshold: number | null;
    source: string;
  }) => `${row.source}|${row.market_name}|${row.threshold}`;
  const overLines = new Set(
    rows.filter((row) => isOver(row.outcome_name)).map(lineKey),
  );

  const out: Array<{ rank: number; index: number; line: NormalizedLineRow }> = [];

  rows.forEach((row, index) => {
    if (
      !("probability" in row) &&
      /\bunder\b/i.test(row.outcome_name) &&
      overLines.has(lineKey(row))
    ) {
      return;
    }

    const rawProbability =
      "probability" in row
        ? row.probability
        : isOver(row.outcome_name)
          ? row.over_probability
          : null;
    const stale =
      live &&
      typeof rawProbability === "number" &&
      Number.isFinite(rawProbability) &&
      sourceIsStale(row.observed_at, now);
    const probability = stale ? null : rawProbability;

    const served = outcomeRowVerdict(row, settled);
    const verdict =
      served != null &&
      !("probability" in row) &&
      isUnderLeg(row.outcome_name)
        ? served === "won"
          ? "lost"
          : "won"
        : served;

    const title = sanitizeLineTitle(row.market_name, homeTeam, awayTeam);
    const pKey =
      group === "Periods"
        ? canonicalPeriodKey(
            "period" in row ? row.period : null,
            row.market_name,
          )
        : null;

    out.push({
      rank: group === "Periods" ? periodGameOrderRank(pKey) : index,
      index,
      line: {
        key: `${group}-${index}`,
        group,
        title,
        search: `${title} ${row.market_name} ${row.outcome_name}`,
        periodKey: pKey,
        outcomes: [
          {
            key: row.outcome_name,
            label: row.outcome_name,
            probability: verdict != null ? null : probability ?? null,
            verdict,
            stale,
          },
        ],
        anyStale: stale,
      },
    });
  });

  if (group === "Periods") {
    out.sort((a, b) => a.rank - b.rank || a.index - b.index);
  }
  return out;
}

/** Build normalized rows for `GameLineBrowser` ("Team scoring & period lines"). */
export function buildGameLineBrowserRows({
  data,
  status,
  now = Date.now(),
  settled,
  live,
}: {
  data: GameMarketsResponse;
  status?: string;
  now?: number;
  settled: boolean;
  live: boolean;
}): NormalizedLineRow[] {
  void status;
  const homeTeam = data.home_team;
  const awayTeam = data.away_team;

  const teamScoringRows = buildStandardGroupRows({
    group: "Team scoring",
    rows: data.team_totals ?? [],
    homeTeam,
    awayTeam,
    settled,
    live,
    now,
  }).map((entry) => entry.line);

  const periodMarkets = data.period_markets ?? [];
  const winnerRowsRaw = periodMarkets.filter(isPeriodWinnerRow);
  const otherPeriodRowsRaw = periodMarkets.filter((r) => !isPeriodWinnerRow(r));

  const periodWinnerLines = buildPeriodWinnerRows({
    rows: winnerRowsRaw,
    homeTeam,
    awayTeam,
    settled,
    live,
    now,
  });

  const otherPeriodLines = buildStandardGroupRows({
    group: "Periods",
    rows: otherPeriodRowsRaw,
    homeTeam,
    awayTeam,
    settled,
    live,
    now,
  }).map((entry) => entry.line);

  return [...teamScoringRows, ...periodWinnerLines, ...otherPeriodLines];
}
