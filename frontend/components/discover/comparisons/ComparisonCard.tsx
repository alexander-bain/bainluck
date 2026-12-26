import { useState } from "react";
import Image from "next/image";
import Link from "next/link";
import { ArrowUpRight, ChartColumn, CloudRain, Landmark, ChevronDown, Clapperboard, ListOrdered, PlayCircle, Trophy } from "lucide-react";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { verifiedFilmPosterUrl } from "@/lib/discover/filmPosterArt";
import { seasonClub } from "./seasonClubs";
import { readerStamp } from "@/lib/readerClock";
import styles from "./comparisons.module.css";
import controls from "./scoreLines.module.css";
import art from "./ladderArt.module.css";
import podium from "./podium.module.css";
import { ThresholdKey, needsKey, columnLetter } from "./ThresholdKey";
import keys from "./thresholdKey.module.css";
import { AwardCountCard, type AwardCount } from "./AwardCountCard";
import { CollegeWinsChart, type CollegeWins } from "./CollegeWinsChart";
import { FootballWinsTable, type FootballWins } from "./FootballWinsTable";
import { RangeScale, deviation, relativeLimit, signedPercent } from "./RelativeRanges";
import { ScoreLines, type ScoreLine } from "./ScoreLines";
import { SeasonTotalsCard, type SeasonTotal } from "./SeasonTotalsCard";

type Base = {
  source: "kalshi" | "polymarket";
  expires_at: string;
  oldest_quote: string | null;
};
type RowMark =
  | { kind: "nba"; detail: string }
  | { kind: "crest" | "portrait"; url: string }
  | { kind: "tmdb_poster"; url: string; detail: string };
type Podium = Base & {
  kind: "podium";
  title: string;
  market_ids: string[];
  field_highs?: (number | null)[];
  rows: { name: string; logo_url?: string; mark?: RowMark; outcome_ids: string[]; probabilities: number[] }[];
} & (
  | { rank_type?: "place" | "team"; columns?: number[] }
  | { rank_type: "top"; columns: [5, 10] | [5, 25] | [5, 10, 25] }
);
type Milestones = Base & {
  kind: "milestones";
  title: string;
  section: string;
  subject: string;
  columns: string[];
  by_subject: boolean;
  market_ids: string[];
  field_highs: (number | null)[];
  cu?: "threshold" | "field" | "podium";
  rows: (Podium["rows"][number] & {
    cell_markets?: string[];
    entity_art?: { kind: "portrait" | "poster" | "crest" | "logo"; url: string; credit?: string };
  })[];
};
type OpeningWeekend = Base & {
  kind: "opening_weekend";
  period: string;
  films: [string, string];
  market_ids: [string, string];
  rows: { low: number; high: number; outcome_ids: string[]; probabilities: number[] }[];
};
type Subject = { name: string; market_id: string; low: number; high: number };
type Ladder = Base & {
  kind: "shared_ladder";
  period: string;
  axis: [number, number];
} & (
  | { measure: "rotten tomatoes score"; method: "peak_quoted_bin"; score_lines?: ScoreLine[]; rows: (Subject & { band_probability: number })[] }
  | { measure: "peak daily youtube views"; method: "linear_quartiles"; rows: (Subject & { median: number })[] }
  | { measure: "government budget balance"; method: "linear_quartiles"; rows: (Subject & { median: number })[] }
  | { measure: "revenue"; method: "linear_quartiles"; rows: (Subject & { median: number; logo_url?: string })[] }
);
export type Comparison = Podium | Milestones | Ladder | OpeningWeekend | AwardCount | SeasonTotal | FootballWins | CollegeWins;

export function comparisonId(card: Comparison) {
  const ids = "market_ids" in card ? card.market_ids : card.rows.map(row => row.market_id);
  return [card.source, ...ids].join("/");
}

const month = new Intl.DateTimeFormat("en-US", { month: "long", year: "numeric", timeZone: "UTC" });

const wnbaCrests = new Map([
  ["Indiana", "ind"], ["Las Vegas", "lv"], ["Minnesota", "min"], ["New York", "ny"],
]);

function rowArt(card: Podium | Milestones, row: Podium["rows"][number]) {
  const mark = row.mark;
  if (!mark || card.source !== "kalshi") return null;
  if (card.kind === "milestones" && /^WNBA postseason · [0-9]{4}$/.test(card.title)) {
    if (card.by_subject || card.subject !== "Team" || card.section !== "Playoffs" || mark.kind !== "crest") return null;
    const team = wnbaCrests.get(row.name);
    return team && mark.url === `https://a.espncdn.com/i/teamlogos/wnba/500/${team}.png` ? mark.url : null;
  }
  if (mark.kind === "crest" && /^https:\/\/a\.espncdn\.com\/(?:i\/teamlogos\/(?:ncaa|soccer)\/500\/[1-9]\d*\.png|guid\/8df51f32-296a-31ef-913b-cd0845841945\/logos\/default\.png)$/.test(mark.url)) {
    return mark.url;
  }
  if (card.kind !== "milestones") return null;
  if (mark.kind === "portrait" && card.subject === "Player" &&
    /^https:\/\/a\.espncdn\.com\/i\/headshots\/(?:nba|nhl)\/players\/full\/[1-9]\d*\.png$/.test(mark.url)) return mark.url;
  if (!card.by_subject) return null;
  if (mark.kind === "nba" && card.subject === "Team" && card.title.startsWith("NBA home playoff games · ") &&
    mark.detail === (row.name === "LA Lakers" ? "Los Angeles L" : row.name)) {
    return seasonClub("nba_wins", mark.detail)?.logo;
  }
  if (mark.kind === "tmdb_poster" && card.subject === "Film" && card.section === "Award wins" &&
    card.title.endsWith(" Critics Choice Awards · " + (Number(mark.detail) + 1)) &&
    /^https:\/\/image\.tmdb\.org\/t\/p\/w\d+\/[A-Za-z0-9]+\.jpg$/.test(mark.url)) {
    return verifiedFilmPosterUrl(mark);
  }
  return null;
}

function RankTable({ card }: { card: Podium | Milestones }) {
  const [column, setColumn] = useState(0);
  const milestones = card.kind === "milestones";
  const top = !milestones && card.rank_type === "top";
  const team = !milestones && card.rank_type === "team";
  const bySubject = milestones && card.by_subject;
  const subjects = milestones && card.cu ? "contenders" : milestones && card.subject === "City" ? "cities" : milestones ? card.subject.toLowerCase() + "s" : "";
  const columns = milestones ? card.columns : card.market_ids;
  const keyed = milestones && card.cu && needsKey(columns);
  function label(i: number, spoken = false) {
    if (milestones) return card.columns[i];
    if (card.rank_type === "top") return "Top " + card.columns[i];
    if (team) return ["1st team", "2nd team", "3rd team"][i];
    return (spoken ? "rank " : "#") + (i + 1);
  }
  // Stable ties keep the server order, even after switching ranks.
  // Bind each subject's own market before sorting the display rows.
  const rows = card.rows.map((row, i) => {
    const cu = milestones && card.cu;
    const art = cu && "entity_art" in row ? row.entity_art : undefined;
    const image = art && /^https:\/\/(?:a\.espncdn\.com|(?:thumb|upload)\.wikimedia\.org|image\.tmdb\.org|static\.tvmaze\.com)\//.test(art.url)
      ? art.url : null;
    return {
      ...row,
      cells: cu && "cell_markets" in row ? row.cell_markets : undefined,
      market: bySubject ? card.market_ids[i] : null,
      image: cu ? image : rowArt(card, row),
      poster: art?.kind === "poster" || row.mark?.kind === "tmdb_poster",
      portrait: art?.kind === "portrait" || row.mark?.kind === "portrait",
      logo: row.logo_url?.startsWith("https://thumb.wikimedia.org/wikipedia/commons/thumb/") ? row.logo_url : null,
    };
  });
  if (column) rows.sort((a, b) => b.probabilities[column] - a.probabilities[column]);

  // Null keeps a column neutral when the best quote isn't a complete row.
  const highs = card.field_highs ?? [];
  const roundedTie = milestones && highs.some((high, i) =>
    high != null && rows.some(({ probabilities }) => probabilities[i] < high &&
      formatProbabilityPercent(probabilities[i]) === formatProbabilityPercent(high))
  );
  const outside = highs.flatMap((high, i) =>
    high != null && high > 0 && card.rows.every(row => row.probabilities[i] < high)
      ? [`${label(i)} at ${formatProbabilityPercent(high)}`] : []
  );
  const illustrated = rows.some(row => row.image);
  const credits = milestones && card.cu ? Array.from(new Set(card.rows.flatMap(row => {
    const art = row.entity_art;
    if (!art) return [];
    if (art.credit) return [art.credit];
    if (art.url.startsWith("https://a.espncdn.com/")) return ["Images by ESPN"];
    if (art.url.startsWith("https://image.tmdb.org/")) return ["Images by TMDB"];
    return [];
  }))).join(" · ") : null;
  const table = (
    <table className={styles.table + " " + podium.ranks + (illustrated ? " " + podium.illustrated : "") +
      (milestones && columns.length === 2 && illustrated ? " " + podium.pair : "")} aria-label={
      milestones ? card.title : top ? "Chance of finishing inside each cutoff" : team ? "Chance of making each team"
        : "Chance of finishing in each position"
    }>
      {milestones && (
        <caption>{roundedTie
          ? "Green marks the highest chance before rounding. Two chances can round to the same percentage."
          : highs.includes(null)
          ? `Selected ${subjects} · A column stays neutral when its highest chance is outside this table.`
          : `Green marks the highest chance among these ${subjects} in each column.`}</caption>
      )}
      {!milestones && outside.length > 0 && (
        <caption>{outside.length === 1 ? "Top chance" : "Top chances"} outside the table · {outside.join(" · ")}</caption>
      )}
      <thead>
        <tr>
          <th scope="col">{milestones ? card.subject : "Contender"}</th>
          {columns.map((id, index) => (
            <th scope="col" key={id} aria-sort={index === column ? "descending" : undefined}>
              {keyed ? (
                <span className={podium.threshold}>
                  <span className={keys.letter}>{columnLetter(index)}</span>
                  <span className="sr-only"> {label(index)}</span>
                </span>
              ) : bySubject ? (
                <span className={card.cu ? podium.threshold + " " + keys.compact : podium.threshold}>{label(index)}</span>
              ) : (
                <Link prefetch={false} href={`/futures/${card.market_ids[index]}`} aria-label={`Open market for ${label(index, true)}`}
                  className={milestones ? podium.stage : undefined}>
                  {team ? <span style={{ maxWidth: "4em" }}>{label(index)}</span> : label(index)}
                  <ArrowUpRight size={13} aria-hidden />
                </Link>
              )}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map(row => (
          <tr key={row.outcome_ids.join("/")}>
            <th scope="row">
              <span className={podium.contender}>
                {(row.image || row.logo) && (
                  <Image
                    unoptimized
                    key={row.image || row.logo}
                    src={(row.image || row.logo)!}
                    className={row.portrait ? podium.portrait : undefined}
                    alt=""
                    width={row.image ? 22 : 20}
                    height={row.image ? (row.poster ? 33 : 22) : 20}
                    onError={event => { event.currentTarget.hidden = true; }}
                  />
                )}
                {row.name}
              </span>
            </th>
            {row.probabilities.map((p, index) => (
              <td key={row.outcome_ids[index]}>
                <Link
                  href={`/futures/${row.cells?.[index] ?? row.market ?? card.market_ids[index]}`}
                  prefetch={false}
                  aria-label={`${row.name}, ${label(index, true)}, ${formatProbabilityPercent(p)}` +
                    (p > 0 && p === highs[index] ? (milestones ? ", highest chance shown" : ", highest chance") : "")}
                  className={p > 0 && p === highs[index] ? styles.leader : undefined}
                >
                  {formatProbabilityPercent(p)}
                  <span aria-hidden className={podium.scale}>
                    <span style={{ width: p * 100 + "%" }} />
                  </span>
                </Link>
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
  return (
    <>
      {keyed ? (
        <ThresholdKey columns={columns} column={column} onSort={setColumn} />
      ) : columns.length > 1 && <label className={controls.picker}>
        <span className="sr-only">{milestones ? "Sort by chance" : "Sort contenders by finish"}</span>
        <select value={column} onChange={event => setColumn(Number(event.currentTarget.value))}>
          {columns.map((id, index) => (
            <option key={id} value={index}>{milestones ? `Sort by · ${label(index)}` : `Sort by ${label(index)} chance`}</option>
          ))}
        </select>
        <ChevronDown aria-hidden size={17} />
      </label>}
      {table}
      {illustrated && credits !== "" && (
        <div className={podium.credit}>
          {credits ?? (rows.some(row => row.image && row.mark?.kind === "tmdb_poster") ? "Posters by TMDB" : "Images by ESPN")}
        </div>
      )}
    </>
  );
}

function WeekendTable({ card }: { card: OpeningWeekend }) {
  // The two markets may have additional, unshared ranges. Keep the quoted
  // probabilities on one 0–100% scale, without redistributing missing mass.
  const best = card.market_ids.map((_, col) => Math.max(...card.rows.map(row => row.probabilities[col])));
  function film(col: number) {
    return (
      <th scope="col">
        <Link prefetch={false} href={`/futures/${card.market_ids[col]}`}>
          {card.films[col]}<ArrowUpRight size={13} aria-hidden />
        </Link>
      </th>
    );
  }

  return (
    <table className={styles.table + " " + styles.weekend} aria-label="Opening weekend by film">
      {best.some(p => p > 0) && (
        <caption>Highlights mark each film’s highest chance among the ranges shown.</caption>
      )}
      <thead>
        <tr>{film(0)}<th scope="col">US dollars</th>{film(1)}</tr>
      </thead>
      <tbody>
        {card.rows.map(row => {
          const label = `$${row.low}M–$${row.high}M`;
          function chance(col: number) {
            const p = row.probabilities[col];
            const top = p > 0 && p === best[col];
            return (
              <td>
                <Link
                  href={`/futures/${card.market_ids[col]}`}
                  prefetch={false}
                  aria-label={`${card.films[col]}, ${label}, ${formatProbabilityPercent(p)}` +
                    (top ? ", highest chance shown for this film" : "")}
                  className={top ? styles.leader : undefined}
                >
                  {formatProbabilityPercent(p)}
                  <span aria-hidden className={styles.chance}>
                    <span style={{ width: p * 100 + "%" }} />
                  </span>
                </Link>
              </td>
            );
          }
          return (
            <tr key={row.outcome_ids.join("/")}>
              {chance(0)}
              <th scope="row">{label}</th>
              {chance(1)}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function views(count: number) {
  return (count / 1_000_000).toLocaleString("en-US", { maximumFractionDigits: 2 }) + "M";
}

// Revenue is in millions of USD.
function dollars(value: number) {
  // Drop interpolation noise before rounding a $5M midpoint to $10M.
  // Keep the original unrounded values for positioning on the axis.
  const billions = Number((value / 1000).toPrecision(14));
  return "$" + billions.toLocaleString("en-US", { maximumFractionDigits: 2 }) + "B";
}

function RevenueMark({ url }: { url: string }) {
  const [failed, setFailed] = useState(false);
  if (failed || !url.startsWith("https://thumb.wikimedia.org/wikipedia/commons/thumb/")) return null;
  return (
    <Image
      unoptimized
      className={art.mark}
      src={url}
      alt=""
      width={48}
      height={22}
      onError={() => setFailed(true)}
    />
  );
}

function gdpShare(value: number) {
  return `${value.toFixed(Number.isInteger(value) ? 0 : 2).replace("-", "−")}%`;
}

function LadderChart({ card }: { card: Ladder }) {
  const scores = card.method === "peak_quoted_bin";
  const balances = card.measure === "government budget balance";
  const format = balances ? gdpShare : card.measure === "peak daily youtube views" ? views : dollars;
  const [showPercent, setShowPercent] = useState(false);
  const limit = scores || balances ? null : relativeLimit(card.rows);
  const relative = showPercent && limit !== null;
  const [min, max] = relative ? [-limit, limit] : card.axis;
  const pos = (x: number) => ((x - min) / (max - min)) * 100;
  return (
    <>
      {limit !== null && (
        <RangeScale unit={card.measure === "revenue" ? "Dollars" : "Views"}
          relative={relative} onChange={setShowPercent} />
      )}
      <div className={styles.labels}>
        <span>{scores ? "Most likely quoted score" : "Middle 50% range"}</span>
        <span>{scores ? "Chance" : "Median"}</span>
      </div>
      <ul className={styles.rows}>
        {card.rows.map(row => {
          const score = "band_probability" in row;
          const low = relative && !score ? deviation(row.low, row.median) : row.low;
          const high = relative && !score ? deviation(row.high, row.median) : row.high;
          const range = score
            ? (row.low === row.high ? `${row.low}%` : `${row.low}–${row.high}%`)
            : balances ? `${format(low)} to ${format(high)}`
            : relative ? `${signedPercent(low)} to ${signedPercent(high)}`
            : `${format(low)} – ${format(high)}`;
          return (
            <li key={row.market_id}>
              <Link prefetch={false} href={`/futures/${row.market_id}`}>
                <span className={styles.subject}>
                  {card.measure === "revenue" && card.source === "kalshi" && "logo_url" in row && row.logo_url &&
                    <RevenueMark key={row.logo_url} url={row.logo_url} />}
                  {row.name} <ArrowUpRight size={13} aria-hidden />
                </span>
                <span className={styles.range}>{range}</span>
                <strong>{score ? formatProbabilityPercent(row.band_probability) : format(row.median)}</strong>
                <span className={styles.track} aria-hidden>
                  <span className={styles.band} style={{ left: pos(low) + "%", right: 100 - pos(high) + "%" }} />
                  {!score && <span className={styles.dot} style={{ left: pos(relative ? 0 : row.median) + "%" }} />}
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
      <div className={styles.axis} aria-hidden>
        {[min, (min + max) / 2, max].map(n => <span key={n}>{scores ? n + "%" : relative ? signedPercent(n) : format(n)}</span>)}
      </div>
    </>
  );
}

export function rankSection(card: Podium) {
  if (card.rank_type === "top") return "Rank cutoffs";
  if (card.rank_type === "team") return "Team selections";
  return "Podium";
}

function heading(card: Exclude<Comparison, AwardCount | SeasonTotal>) {
  if (card.kind === "milestones") {
    const { section, title } = card;
    if (card.cu) {
      const detail = card.cu === "podium" ? "Chance of finishing in each position."
        : card.columns.length === 1 ? "Chance for each contender."
        : "Compare the chances at each threshold.";
      return { Icon: card.cu === "podium" ? ListOrdered : ChartColumn, section, title, detail };
    }
    if (section === "Weather") {
      return { Icon: CloudRain, section, title, detail: "Chance of snow and chance of rain in each city. Both can happen." };
    }
    if (section === "Assignments") {
      return { Icon: Landmark, section, title, detail: "Which committees might each person join? They can serve together." };
    }
    const detail = section === "Season honors" ? "Who could be an MVP finalist or make the All-NBA first team? Players can earn both."
      : section === "Rookie honors" ? "Chance of each honor. A rookie can earn both."
      : section === "League phase" ? "The top eight go straight to the last 16. Others can qualify through a playoff."
      : section === "Postseason" ? "Who could earn the top seed? Who could reach the conference final?"
      : card.subject === "Department" ? "Chance of winning each department in the first round."
      : card.section === "Award wins" ? "Chance of winning at least this many awards."
      : card.by_subject ? "Chance of hosting at least this many games."
      : card.section === "Selections" ? "Chance of selection as an All-Star or a starter."
      : card.subject === "Player" ? "Chance of reaching each season total."
      : "Chance of reaching each round.";
    return { Icon: Trophy, section: card.section, title: card.title, detail };
  }
  if (card.kind === "podium") {
    if (card.rank_type) {
      const section = rankSection(card);
      const detail = card.rank_type === "top"
        ? `Top 5 is part of Top ${card.columns[1]}. Only contenders with quotes at every cutoff are shown.`
        : "Only contenders with quotes in all three columns are shown.";
      return { Icon: ListOrdered, section, title: card.title, detail };
    }
    return { Icon: ListOrdered, section: rankSection(card), title: card.title,
      detail: "Contenders selected by #1 chance" };
  }
  if (card.kind === "college_wins") {
    return { Icon: Trophy, section: "Men’s college basketball", title: "Who reaches 24 wins?",
      detail: card.year + "–" + String(card.year + 1).slice(-2) + " regular season · Selected teams" };
  }
  if (card.kind === "football_wins") {
    return { Icon: Trophy, section: "Sports", title: "Who gets to 10 wins?",
      detail: card.year + " NFL regular season · Selected teams" };
  }
  if (card.kind === "opening_weekend") {
    return { Icon: Clapperboard, section: "Movies", title: "Opening weekend box office",
      detail: "Shared ranges only · Settles in " + month.format(new Date(card.period + "-01T00:00:00Z")) };
  }
  if (card.measure === "government budget balance") {
    return { Icon: Landmark, section: "Economy", title: "Government budget balances",
      detail: `${card.period} estimates as a share of GDP. A larger deficit sits farther left.` };
  }
  if (card.measure === "peak daily youtube views") {
    return { Icon: PlayCircle, section: "Music", title: "Peak daily YouTube views",
      detail: card.period[0].toUpperCase() + card.period.slice(1) + " · Estimated views in one day" };
  }
  if (card.method === "peak_quoted_bin") {
    return { Icon: Clapperboard, section: "Movies", title: "Rotten Tomatoes scores",
      detail: "Settles in " + month.format(new Date(card.period + "-01T00:00:00Z")) };
  }
  return { Icon: ChartColumn, section: "Earnings", title: "Quarterly revenue",
    detail: card.period.toUpperCase() + " · Estimated in US dollars" };
}

function renderFooter(stamp: string | null) {
  const oldest = stamp ? new Date(stamp) : null;
  return (
    <footer>
      {oldest && Number.isFinite(oldest.getTime())
        ? `Oldest update · ${readerStamp(oldest)}`
        : "Update time unavailable"}
    </footer>
  );
}

export function ComparisonCard({ card }: { card: Comparison }) {
  if (card.kind === "award_count") return <AwardCountCard card={card} />;
  if (card.kind === "season_total") return <SeasonTotalsCard card={card} />;
  const { Icon, section, title, detail } = heading(card);
  const content = (
    <>
      {card.kind === "podium" || card.kind === "milestones" ? <RankTable key={comparisonId(card)} card={card} />
        : card.kind === "opening_weekend" ? <WeekendTable card={card} />
        : card.kind === "college_wins" ? <CollegeWinsChart card={card} />
        : card.kind === "football_wins" ? <FootballWinsTable card={card} />
        : <LadderChart card={card} />}
      {renderFooter(card.oldest_quote)}
    </>
  );
  return (
    <article className={styles.card} aria-label={title}>
      <div className={styles.caption}>
        <span><Icon size={16} aria-hidden />{section}</span>
        {card.source === "kalshi" ? "Kalshi" : "Polymarket"}
      </div>
      <h3 style={card.kind === "milestones" || (card.kind === "podium" && card.rank_type) ? { textWrap: "balance" } : undefined}>{title}</h3>
      <p className={styles.detail}>{detail}</p>
      {card.kind === "shared_ladder" && card.method === "peak_quoted_bin" && card.score_lines?.length ? (
        <ScoreLines rows={card.rows} lines={card.score_lines} renderFooter={renderFooter}>
          {content}
        </ScoreLines>
      ) : content}
    </article>
  );
}
