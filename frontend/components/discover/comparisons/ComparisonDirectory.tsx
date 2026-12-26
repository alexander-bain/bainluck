import { thresholdSearch } from "./comparisonThresholds";
import { ChevronRight, Search, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { comparisonId, rankSection, type Comparison } from "./ComparisonCard";
import { seasonClub } from "./seasonClubs";
import styles from "./comparisonDirectory.module.css";

const month = new Intl.DateTimeFormat("en-US", { month: "short", year: "numeric", timeZone: "UTC" });

function title(card: Comparison) {
  switch (card.kind) {
    case "milestones":
    case "podium": return card.title;
    case "opening_weekend": return "Opening weekend · " + month.format(new Date(card.period + "-01T00:00:00Z"));
    case "shared_ladder":
      if (card.measure === "government budget balance") return "Government budget balances · " + card.period + " · % of GDP";
      if (card.measure === "revenue") return "Quarterly revenue · " + card.period.toUpperCase();
      if (card.measure === "rotten tomatoes score") {
        return "Rotten Tomatoes · " + month.format(new Date(card.period + "-01T00:00:00Z"));
      }
      return "Peak daily YouTube views · " + card.period[0].toUpperCase() + card.period.slice(1);
    case "award_count":
      return (card.measure === "oscar_nominations" ? "Oscar nominations" : "Golden Globe wins") + " · " + card.year;
    case "season_total":
      return (card.measure === "nba_wins" ? "NBA wins" : "NHL points")
        + ` · ${card.year - 1}–${String(card.year).slice(-2)}`;
    case "football_wins": return "NFL wins · " + card.year;
    case "college_wins": return `Men’s college basketball wins · ${card.year}–${String(card.year + 1).slice(-2)}`;
  }
}

function normalize(value: string) {
  return value.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "")
    .replace(/['’]/g, "").replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

function subjects(card: Comparison) {
  if (card.kind === "opening_weekend") return card.films;
  return card.rows.map(row => {
    if (card.kind === "season_total") return seasonClub(card.measure, row.name)?.name ?? row.name;
    if ("city" in row) return row.city + " " + row.name;
    return row.name;
  });
}

function preview(names: string[], films: boolean) {
  if (films) return names.join(" and ");
  const sample = names.slice(0, 2).join(", ");
  return names.length > 2 ? sample + " and\u00a0" + (names.length - 2) + "\u00a0more" : sample;
}

function hasThresholds(card: Comparison) {
  return card.kind === "milestones" && card.cu && card.columns.every(label => /^[<>≤≥] /.test(label));
}

export function ComparisonDirectory({ cards, start, end, onChoose, onClose }: {
  cards: Comparison[];
  start: number;
  end: number;
  onChoose: (index: number) => void;
  onClose: () => void;
}) {
  const [query, setQuery] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLOListElement>(null);
  useEffect(() => {
    // The native dialog also closes on Escape and after a jump.
    const dialog = input.current?.closest("dialog");
    const reset = () => setQuery("");
    dialog?.addEventListener("close", reset);
    return () => dialog?.removeEventListener("close", reset);
  }, []);

  const words = normalize(query).split(" ").filter(Boolean);
  const columns = cards.flatMap(card => card.kind === "milestones" && hasThresholds(card) ? card.columns : []);
  const thresholdQuery = columns.length ? thresholdSearch(query, columns) : null;
  const exact = thresholdQuery?.explicit ?? [];
  const results = cards.flatMap((card, index) => {
    const heading = title(card);
    const venue = card.source === "kalshi" ? "Kalshi" : "Polymarket";
    const names = subjects(card);
    // Only whole topic and venue words can qualify a query. "Mark" in
    // "Polymarket" cannot supply half a name. Keep any name on one row.
    const terms = [heading, venue];
    if (card.kind === "podium") {
      terms.push(rankSection(card));
      if (card.rank_type === "top") terms.push(...card.columns.map(n => "Top " + n));
    }
    let search = words;
    let thresholds = "";
    if (card.kind === "milestones") {
      terms.push(card.section);
      if (thresholdQuery && hasThresholds(card)) {
        const filter = thresholdQuery.filter(card.columns);
        if (!filter) return [];
        search = normalize(filter.rest).split(" ").filter(Boolean);
        terms.push(...filter.units);
        thresholds = filter.labels;
      } else {
        terms.push(...card.columns);
      }
    }
    if (!thresholds && exact.length && !exact.every(text =>
      [...terms, ...names].some(label => (" " + label + " ").includes(" " + text + " "))
    )) return [];
    const topic = normalize(terms.join(" ")).split(" ");
    const remaining = search.filter(word => !topic.includes(word));
    const required = remaining.length ? remaining : search;
    const matches = search.length ? names.filter(name => {
      const label = normalize(name);
      return required.every(word => label.includes(word));
    }) : [];
    if (remaining.length && !matches.length) return [];
    const summary = matches.length ? matches.join(", ") : preview(names, card.kind === "opening_weekend");
    return [{ card, index, heading, venue, summary, thresholds }];
  });

  function filter(value: string) {
    if (list.current) list.current.scrollTop = 0;
    setQuery(value);
  }

  return (
    <>
      <header>
        <h2 aria-live="polite">
          {!words.length ? "All comparisons" : results.length === 1 ? "1 match" : results.length + " matches"}
        </h2>
        <button type="button" onClick={onClose} aria-label="Close comparisons"><X size={20} aria-hidden /></button>
        <div className={styles.filter}>
          <Search size={18} aria-hidden />
          <input ref={input} type="search" aria-label="Filter comparisons"
            placeholder="Name, topic or venue" autoComplete="off" value={query}
            onChange={event => filter(event.target.value)}
            onKeyDown={event => {
              if (event.key === "Enter" && !event.nativeEvent.isComposing && results.length === 1) {
                event.preventDefault();
                onChoose(results[0].index);
              }
            }}
          />
          {query && (
            <button type="button" aria-label="Clear filter" onClick={() => {
              filter("");
              input.current?.focus();
            }}><X size={16} aria-hidden /></button>
          )}
        </div>
      </header>
      {!results.length && <p className={styles.empty}>Try another name, topic or venue.</p>}
      <ol ref={list}>
        {results.map(({ card, index, heading, venue, summary, thresholds }) => (
          <li key={comparisonId(card)}>
            <button type="button" onClick={() => onChoose(index)}>
              <span className={styles.number}>{index + 1}</span>
              <span>
                <strong>{heading}</strong>
                {thresholds && <span className={styles.summary}>{thresholds}</span>}
                <span className={styles.summary}>{venue} · {summary}</span>
              </span>
              {index + 1 >= start && index + 1 <= end
                ? <span className={styles.here}>In view</span>
                : <ChevronRight size={16} aria-hidden />}
            </button>
          </li>
        ))}
      </ol>
    </>
  );
}
