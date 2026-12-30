/** The playoff grid cells where two sources were joined, biggest gap first. */

export interface GridSource {
  source: string;
  probability: number;
  market_name?: string;
  last_updated?: string;
  market_id?: number | null;
}

export interface GridCell {
  merged_probability: number;
  sources: GridSource[];
}

export interface GridTeam {
  name: string;
  cells: Record<string, GridCell>;
  position?: string;
  total_score?: number | null;
  thru?: string | null;
}

export interface GridData {
  name: string;
  columns: { key: string; label: string }[];
  teams: GridTeam[];
  tournament?: { status?: string; current_round?: number | null };
}

/** What helps to judge a gap: the same source's other numbers for this team, and
 *  its numbers for the leading teams in the same column. */
export interface MatchContext {
  otherColumns: Record<string, { label: string; probability: number }[]>;
  peers: Record<string, { name: string; probability: number }[]>;
}

export interface MatchCandidate {
  key: string;
  team: GridTeam;
  column: string;
  columnLabel: string;
  cell: GridCell;
  spread: number;
  context: MatchContext;
}

/**
 * The season a market's name points at, or "current" when it names none. A gap
 * between two seasons is not a disagreement, so both sides always carry one.
 */
export function seasonLabelFromName(name?: string): string {
  if (!name) return "current";
  const hyphen = name.match(/\b(20\d{2})[–\-/](\d{2})\b/);
  if (hyphen) return `${hyphen[1]}-${hyphen[2]}`;
  const year = name.match(/\b(20\d{2})\b/);
  return year ? year[1] : "current";
}

export function matchCandidates(league: string, grid: GridData): MatchCandidate[] {
  const columns = grid.columns ?? [];
  const teams = grid.teams ?? [];
  const from = (team: GridTeam, column: string, source: string) =>
    team.cells?.[column]?.sources?.find((s) => s.source === source);

  const out: MatchCandidate[] = [];
  for (const team of teams) {
    for (const column of columns) {
      const cell = team.cells?.[column.key];
      if (!cell?.sources || cell.sources.length < 2) continue;

      const context: MatchContext = { otherColumns: {}, peers: {} };
      for (const { source } of cell.sources) {
        const others = columns
          .filter((c) => c.key !== column.key)
          .flatMap((c) => {
            const match = from(team, c.key, source);
            return match ? [{ label: c.label, probability: match.probability }] : [];
          });
        if (others.length > 0) context.otherColumns[source] = others;

        const peers = teams
          .filter((t) => t.name !== team.name)
          .flatMap((t) => {
            const match = from(t, column.key, source);
            return match ? [{ name: t.name, probability: match.probability }] : [];
          })
          .sort((a, b) => b.probability - a.probability)
          .slice(0, 4);
        if (peers.length > 0) context.peers[source] = peers;
      }

      const values = cell.sources.map((s) => s.probability);
      out.push({
        key: `${league}:${team.name}:${column.key}`,
        team,
        column: column.key,
        columnLabel: column.label || column.key.replace(/_/g, " "),
        cell,
        spread: Math.max(...values) - Math.min(...values),
        context,
      });
    }
  }
  return out.sort((a, b) => b.spread - a.spread);
}
