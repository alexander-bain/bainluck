import { ChevronRight, X } from "lucide-react";
import { comparisonId, type Comparison } from "./ComparisonCard";
import { seasonClub } from "./seasonClubs";
import styles from "./comparisonDirectory.module.css";

const month = new Intl.DateTimeFormat("en-US", { month: "short", year: "numeric", timeZone: "UTC" });

function title(card: Comparison) {
  switch (card.kind) {
    case "podium": return card.title;
    case "opening_weekend": return "Opening weekend · " + month.format(new Date(card.period + "-01T00:00:00Z"));
    case "shared_ladder":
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

// A venue and quarter can have more than one comparison. Preview actual
// subjects from each card, keeping the shelf's order and contract identities.
function subjects(card: Comparison) {
  if (card.kind === "opening_weekend") return card.films.join(" and ");
  const sample = card.rows.slice(0, 2).map(row => {
    if (card.kind === "season_total") return seasonClub(card.measure, row.name)?.name ?? row.name;
    if ("city" in row) return row.city + " " + row.name;
    return row.name;
  }).join(", ");
  return card.rows.length > 2 ? sample + " and\u00a0" + (card.rows.length - 2) + "\u00a0more" : sample;
}

export function ComparisonDirectory({ cards, start, end, onChoose, onClose }: {
  cards: Comparison[];
  start: number;
  end: number;
  onChoose: (index: number) => void;
  onClose: () => void;
}) {
  return (
    <>
      <header>
        <h2>All comparisons</h2>
        <button type="button" onClick={onClose} aria-label="Close comparisons"><X size={20} aria-hidden /></button>
      </header>
      <ol>
        {cards.map((card, index) => (
          <li key={comparisonId(card)}>
            <button type="button" onClick={() => onChoose(index)}>
              <span className={styles.number}>{index + 1}</span>
              <span>
                <strong>{title(card)}</strong>
                <span className={styles.summary}>
                  {card.source === "kalshi" ? "Kalshi" : "Polymarket"} · {subjects(card)}
                </span>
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
