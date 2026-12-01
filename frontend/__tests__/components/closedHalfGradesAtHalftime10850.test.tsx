/**
 * #10850 — AT HALFTIME THE 1ST HALF CARDS SHOW HOW THE HALF FINISHED.
 *
 * Seen 2026-10-10 17:24Z (Army 7–3 Tulane, `15324325`): at Halftime the map
 * tabs went from `Margin map · 1st half margin · 2nd half margin · …` to
 * `Margin map · 2nd half margin · Points map`. The server stops quoting a
 * finished half until the venue grades it (#1588) — correctly — and that left
 * the half's cards with nothing to draw at the moment the half had a result.
 *
 * The contract (ux on #10850, comment 6100526979): those rows come back under
 * a NEW key, `closed_period_markets`, each with `probability: null`,
 * `window_closed: true` and the server's evidenced `period_score`. The card
 * grades every rung from that score and draws no forecast: no band, no
 * projection, no percentage. Installed builds never read the key.
 *
 * ═══ THE BYTES ═══
 *
 * The 1H rows of `15322373` (Indiana @ Nebraska, banked 16:41Z for #10830),
 * every one Polymarket, moved to the new key with their prices removed —
 * which is exactly what the server half will do. The halftime score is the
 * one the production look read at 17:56Z: Nebraska 10–3. The server half is
 * not built yet, so these closed rows are the contract applied to real rows,
 * not served bytes.
 *
 * Non-vacuous by construction: every arm renders the REAL component, and the
 * control (same payload, no new key) renders today's empty half — the card
 * is drawn by the new key and nothing else.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import MarketMapSection from "@/components/MarketMapSection";
import { closedHalfRows, type ClosedPeriodRow } from "@/lib/marketMapUtils";

import live15322373 from "../fixtures/ux10830_game_markets_15322373.20261010T1641Z.json";
import mnfHalftime from "../fixtures/ux10850_game_markets_14780558.20261013T0137Z.json";
import mnfFourth from "../fixtures/ux10850_game_markets_14780558.20261013T0304Z.json";

function visibleText(html: string): string {
  return html
    .replace(/<[^>]+>/g, " ")
    .replace(/&#x27;/g, "'")
    .replace(/&amp;/g, "&")
    .replace(/&[a-z]+;/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

const HOME = "Nebraska Cornhuskers";
const AWAY = "Indiana Hoosiers";

type Row = (typeof live15322373.period_markets)[number];
const isFirstHalf = (r: Row) =>
  (r.market_type === "half_spread" || r.market_type === "half_total") && r.period === "1H";

/** The contract applied to a served row: no price, closed, the half's score. */
function closedRow(r: Row, score: { home: number; away: number }): ClosedPeriodRow {
  return {
    ...(r as unknown as ClosedPeriodRow),
    probability: null,
    over_probability: undefined,
    window_closed: true,
    period_score: score,
  };
}

const HALFTIME = { home: 10, away: 3 };
const HALFTIME_HISTORY = [
  { period: "1st Quarter", home_score: 3, away_score: 3, timestamp: "2026-10-10T16:41:00Z" },
  { period: "2nd Quarter", home_score: 10, away_score: 3, timestamp: "2026-10-10T17:20:00Z" },
  { period: "Halftime", home_score: 10, away_score: 3, timestamp: "2026-10-10T17:50:00Z" },
];

function payload(closed: ClosedPeriodRow[] | undefined) {
  return {
    ...live15322373,
    home_score: 10,
    away_score: 3,
    period_markets: live15322373.period_markets.filter((r) => !isFirstHalf(r)),
    ...(closed ? { closed_period_markets: closed } : {}),
  };
}

const closedAt = (score: { home: number; away: number }) =>
  live15322373.period_markets.filter(isFirstHalf).map((r) => closedRow(r, score));

function render(gameMarkets: unknown, eventStatus = "live"): string {
  const p = {
    gameMarkets,
    eventStatus,
    homeTeam: HOME,
    awayTeam: AWAY,
    homeAbbr: "NEB",
    awayAbbr: "IU",
    homeSpread: 6.4,
    openingHomeSpread: 9.0,
    sportKey: "americanfootball_ncaaf",
    // The scoreboard at the break, as the page passes it. It is what gives a
    // live half card its `Actual` tile, so the no-Actual case below can fail.
    espnHistory: HALFTIME_HISTORY,
  } as unknown as React.ComponentProps<typeof MarketMapSection>;
  return visibleText(renderToStaticMarkup(<MarketMapSection {...p} />));
}

const HEADINGS = ["Margin map", "1st half margin", "2nd half margin", "Points map", "1st half points", "2nd half points"];

/** One card's text, bounded by the next card heading after it. */
function cardBody(text: string, heading: string): string {
  const at = text.indexOf(heading);
  if (at === -1) return "";
  const rest = text.slice(at + heading.length);
  const ends = HEADINGS.filter((h) => h !== heading)
    .map((h) => rest.indexOf(h))
    .filter((i) => i >= 0);
  return heading + (ends.length ? rest.slice(0, Math.min(...ends)) : rest);
}

describe("#10850 closedHalfRows — the contract, read strictly", () => {
  const rows = closedAt(HALFTIME);

  it("hands back the half's rows and the score they grade by", () => {
    const got = closedHalfRows(rows, payload(undefined).period_markets, "half_spread", "1H");
    expect(got?.score).toEqual(HALFTIME);
    expect(got?.rows).toHaveLength(12);
  });

  it("refuses a half that still quotes — a row is never in both lists", () => {
    expect(closedHalfRows(rows, live15322373.period_markets, "half_spread", "1H")).toBeNull();
  });

  it("refuses a priced row: a closed window never carries a price", () => {
    const priced = rows.map((r, i) => (i === 0 ? { ...r, probability: 0.5 } : r));
    expect(closedHalfRows(priced, [], "half_spread", "1H")).toBeNull();
  });

  it("refuses a row with no evidenced score, rather than inferring one", () => {
    const blank = rows.map((r, i) => (i === 0 ? { ...r, period_score: null } : r));
    expect(closedHalfRows(blank, [], "half_spread", "1H")).toBeNull();
  });

  it("refuses a half whose rows disagree on the score", () => {
    const split = rows.map((r, i) => (i === 0 ? { ...r, period_score: { home: 7, away: 3 } } : r));
    expect(closedHalfRows(split, [], "half_spread", "1H")).toBeNull();
  });

  it("refuses a row that does not say its window closed", () => {
    const open = rows.map((r, i) => (i === 0 ? { ...r, window_closed: undefined } : r));
    expect(closedHalfRows(open, [], "half_spread", "1H")).toBeNull();
  });
});

describe("#10850 the live page at halftime", () => {
  it("control: without the new key the 1st half cards are gone — today's page", () => {
    const text = render(payload(undefined));
    expect(text).toContain("2nd half margin");
    expect(text).not.toContain("1st half margin");
    expect(text).not.toContain("1st half points");
  });

  it("the 1st half margin card is back with the half's FINAL, NEB by 7", () => {
    const body = cardBody(render(payload(closedAt(HALFTIME))), "1st half margin");
    expect(body).toContain("1st half margin");
    expect(body).toMatch(/Final\s+NEB by 7/);
  });

  it("every rung is graded from the score — Indiana lost the half, so none happened", () => {
    const body = cardBody(render(payload(closedAt(HALFTIME))), "1st half margin");
    for (const line of [2.5, 4.5, 5.5, 6.5, 7.5, 9.5]) {
      expect(body).toMatch(new RegExp(`IU by ${line.toString().replace(".", "\\.")}\\+\\s+✗ Did not happen`));
    }
  });

  it("and it draws no forecast: no percentage, no projection, no live Actual tile", () => {
    const body = cardBody(render(payload(closedAt(HALFTIME))), "1st half margin");
    expect(body).toContain("Final");
    expect(body).not.toMatch(/\d%/);
    expect(body).not.toContain("Projection");
    expect(body).not.toContain("Pre-game");
    expect(body).not.toContain("Actual");
  });

  it("the grade follows the score rung by rung (invented score: IU 10–3)", () => {
    // Not the specimen's score: a half Indiana won by 7 clears its lines below
    // 7 and misses those above, so a card that graded everything one way
    // could not pass both this case and the one above.
    const body = cardBody(render(payload(closedAt({ home: 3, away: 10 }))), "1st half margin");
    expect(body).toMatch(/Final\s+IU by 7/);
    expect(body).toMatch(/IU by 6\.5\+\s+✓ Happened/);
    expect(body).toMatch(/IU by 7\.5\+\s+✗ Did not happen/);
  });

  it("the 1st half points card is back too, graded from 13 points", () => {
    const body = cardBody(render(payload(closedAt(HALFTIME))), "1st half points");
    expect(body).toContain("1st half points");
    expect(body).toMatch(/Final\s+13/);
    expect(body).toMatch(/Over 24\.5\s+✗ Did not happen/);
    expect(body).not.toMatch(/\d%/);
    expect(body).not.toContain("O/U");
  });

  it("control: the 2nd half is still quoting and keeps its prices", () => {
    const body = cardBody(render(payload(closedAt(HALFTIME))), "2nd half margin");
    expect(body).toMatch(/\d%/);
  });

  it("a game that is not live never reads the key", () => {
    expect(render(payload(closedAt(HALFTIME)), "scheduled")).not.toContain("1st half margin");
  });
});

/**
 * Root's two counterexamples on 90b1dc9f62 (ROOT-INDEPENDENT-90B1.md). Both
 * payloads are synthetic contract violations — the server half (6eaa74a28c)
 * emits one shared score and a numeric line — so these are refusals the
 * client owes, not defects seen in production.
 */
describe("#10850 one half, one score, real lines only", () => {
  /** Spread rows claim the half ended 10–3, total rows claim 7–3. */
  const splitAcrossCards = () =>
    live15322373.period_markets
      .filter(isFirstHalf)
      .map((r) => closedRow(r, r.market_type === "half_spread" ? HALFTIME : { home: 7, away: 3 }));

  /** One Over row of an otherwise valid closed ladder loses its line. */
  const withTotalLine = (line: number | null) =>
    closedAt(HALFTIME).map((r) =>
      r.market_type === "half_total" && r.outcome_name === "Over" && r.threshold === 27.5 ? { ...r, threshold: line } : r
    );

  it("refuses BOTH cards when the margin and total rows disagree on the half's score", () => {
    const rows = splitAcrossCards();
    expect(closedHalfRows(rows, [], "half_spread", "1H")).toBeNull();
    expect(closedHalfRows(rows, [], "half_total", "1H")).toBeNull();
  });

  it("the page draws neither 1st half card from conflicting finals", () => {
    const text = render(payload(splitAcrossCards()));
    expect(text).not.toContain("1st half margin");
    expect(text).not.toContain("1st half points");
    expect(text).toContain("2nd half margin");
  });

  it("control: agreeing rows draw both cards from the one final", () => {
    const text = render(payload(closedAt(HALFTIME)));
    expect(cardBody(text, "1st half margin")).toMatch(/Final\s+NEB by 7/);
    expect(cardBody(text, "1st half points")).toMatch(/Final\s+13/);
  });

  it("refuses the closed total card when a row has no line — never an Over 0", () => {
    expect(closedHalfRows(withTotalLine(null), [], "half_total", "1H")).toBeNull();
    expect(closedHalfRows(withTotalLine(Number.NaN), [], "half_total", "1H")).toBeNull();
    expect(closedHalfRows(withTotalLine(Number.POSITIVE_INFINITY), [], "half_total", "1H")).toBeNull();
  });

  it("the page withholds only that card: no 1st half points, no Over 0, margin intact", () => {
    const text = render(payload(withTotalLine(null)));
    expect(text).not.toContain("1st half points");
    expect(text).not.toMatch(/Over 0\b/);
    expect(cardBody(text, "1st half margin")).toMatch(/Final\s+NEB by 7/);
  });

  it("a spread's cut lives in its title, so a null threshold there still draws", () => {
    // The specimen's spread rows all serve `threshold: null`.
    expect(closedAt(HALFTIME).filter((r) => r.market_type === "half_spread").every((r) => r.threshold == null)).toBe(true);
    expect(closedHalfRows(closedAt(HALFTIME), [], "half_spread", "1H")).not.toBeNull();
  });

  it("an explicit line of 0 is a real line, not a missing one", () => {
    expect(closedHalfRows(withTotalLine(0), [], "half_total", "1H")?.score).toEqual(HALFTIME);
  });
});

/**
 * Production, Bills @ Rams (`/events/14780558`, MNF), Halftime 13–7, served
 * 01:37Z 10/13 and banked whole except the prop lists. The 1st half margin card
 * came back; the 1st half points card did not. Two Polymarket 1H Overs
 * (`16.5`, `19.5`) had already resolved when the total passed them, so they
 * stayed in `period_markets` with `is_winner: true` while the other 19 total
 * rows came back closed — and the quoting check counted them as quoting.
 */
describe("#10850 a rung the venue already resolved is not quoting (MNF, 14780558)", () => {
  const MNF_HISTORY = [
    { period: "1st Quarter", home_score: 0, away_score: 6, timestamp: "2026-10-13T00:15:00Z" },
    { period: "2nd Quarter", home_score: 7, away_score: 13, timestamp: "2026-10-13T00:48:00Z" },
    { period: "Halftime", home_score: 7, away_score: 13, timestamp: "2026-10-13T01:36:00Z" },
  ];
  const renderMnf = (gameMarkets: unknown) => {
    const p = {
      gameMarkets,
      eventStatus: "live",
      homeTeam: "Los Angeles Rams",
      awayTeam: "Buffalo Bills",
      homeAbbr: "LAR",
      awayAbbr: "BUF",
      homeSpread: -2.5,
      openingHomeSpread: -3.5,
      sportKey: "americanfootball_nfl",
      espnHistory: MNF_HISTORY,
    } as unknown as React.ComponentProps<typeof MarketMapSection>;
    return visibleText(renderToStaticMarkup(<MarketMapSection {...p} />));
  };
  type MnfRow = (typeof mnfHalftime.period_markets)[number] & { is_winner?: boolean | null };
  const resolved1H = (mnfHalftime.period_markets as MnfRow[]).filter(
    (r) => r.market_type === "half_total" && r.period === "1H"
  );

  it("the specimen: the half's only total rows left in period_markets are resolved", () => {
    expect(resolved1H.map((r) => `${r.market_name} ${r.outcome_name}`)).toEqual([
      "Bills vs. Rams: 1H O/U 16.5 Over",
      "Bills vs. Rams: 1H O/U 16.5 Under",
      "Bills vs. Rams: 1H O/U 19.5 Over",
      "Bills vs. Rams: 1H O/U 19.5 Under",
    ]);
    expect(resolved1H.every((r) => r.is_winner != null)).toBe(true);
    expect(mnfHalftime.closed_period_markets.filter((r) => r.market_type === "half_total")).toHaveLength(19);
  });

  it("the 1st half points card draws, graded from 20 points", () => {
    const body = cardBody(renderMnf(mnfHalftime), "1st half points");
    expect(body).toMatch(/Final\s+20/);
    expect(body).toMatch(/Over 17\.5\s+✓ Happened/);
    expect(body).toMatch(/Over 20\.5\s+✗ Did not happen/);
    expect(body).not.toMatch(/\d%/);
  });

  it("the 1st half margin card is unchanged: BUF by 6", () => {
    expect(cardBody(renderMnf(mnfHalftime), "1st half margin")).toMatch(/Final\s+BUF by 6/);
  });

  it("control: the same two rows unresolved still quote, and the card stays the live one's", () => {
    const quoting = {
      ...mnfHalftime,
      period_markets: (mnfHalftime.period_markets as MnfRow[]).map((r) =>
        resolved1H.includes(r) ? { ...r, is_winner: null } : r
      ),
    };
    expect(closedHalfRows(mnfHalftime.closed_period_markets as ClosedPeriodRow[], quoting.period_markets, "half_total", "1H")).toBeNull();
    expect(closedHalfRows(mnfHalftime.closed_period_markets as ClosedPeriodRow[], mnfHalftime.period_markets, "half_total", "1H")?.score).toEqual({ home: 7, away: 13 });
  });
});

/**
 * The same game in the 4th quarter (27–27, served 03:04Z 10/13). After the break
 * the venue graded the half in pieces, and each graded row moved from the closed
 * key back to `period_markets`. All 24 1H total rows and 51 of 61 spread rows
 * were back there; only 10 closed spread rows remained. On production the 1st
 * half points card was gone again, and the margin card read "Five lines settled".
 */
describe("#10850 a half the venue grades after the break keeps both cards (MNF, 4th quarter)", () => {
  const history = [
    { period: "1st Quarter", home_score: 0, away_score: 6, timestamp: "2026-10-13T00:15:00Z" },
    { period: "Halftime", home_score: 7, away_score: 13, timestamp: "2026-10-13T01:36:00Z" },
    { period: "4th Quarter", home_score: 27, away_score: 27, timestamp: "2026-10-13T03:00:00Z" },
  ];
  const renderQ4 = (gameMarkets: unknown) => {
    const p = {
      gameMarkets,
      eventStatus: "live",
      homeTeam: "Los Angeles Rams",
      awayTeam: "Buffalo Bills",
      homeAbbr: "LAR",
      awayAbbr: "BUF",
      homeSpread: -1.5,
      openingHomeSpread: -3.5,
      sportKey: "americanfootball_nfl",
      espnHistory: history,
    } as unknown as React.ComponentProps<typeof MarketMapSection>;
    return visibleText(renderToStaticMarkup(<MarketMapSection {...p} />));
  };
  type Q4Row = (typeof mnfFourth.period_markets)[number] & { is_winner?: boolean | null };
  const firstHalf = (mnfFourth.period_markets as Q4Row[]).filter((r) => r.period === "1H");

  it("the specimen: every 1H row in period_markets is graded, and only spread rows are still closed", () => {
    expect(firstHalf.filter((r) => r.market_type === "half_total")).toHaveLength(24);
    expect(firstHalf.every((r) => r.is_winner != null)).toBe(true);
    expect(new Set(mnfFourth.closed_period_markets.map((r) => r.market_type))).toEqual(new Set(["half_spread"]));
  });

  it("the 1st half points card draws from the graded rows, against the closed rows' 20 points", () => {
    const body = cardBody(renderQ4(mnfFourth), "1st half points");
    expect(body).toMatch(/Final\s+20/);
    expect(body).toMatch(/Over 17\.5\s+✓ Happened/);
    expect(body).toMatch(/Over 20\.5\s+✗ Did not happen/);
    expect(body).not.toMatch(/\d%/);
  });

  it("the 1st half margin card counts every line again, not only the 10 closed rows", () => {
    const body = cardBody(renderQ4(mnfFourth), "1st half margin");
    expect(body).toMatch(/Final\s+BUF by 6/);
    expect(body).not.toContain("Five lines settled");
    expect(body).not.toMatch(/\d%/);
  });

  it("control: with no closed row left there is no score, so the closed cards do not draw", () => {
    // What is left is the page from before this key: no points card, and the
    // margin card falls back to quoting the graded ladder (99% / 1%).
    const text = renderQ4({ ...mnfFourth, closed_period_markets: [] });
    expect(text).not.toContain("1st half points");
    expect(cardBody(text, "1st half margin")).toMatch(/\d%/);
    expect(cardBody(text, "1st half margin")).not.toMatch(/Final\s+BUF by 6/);
  });

  it("the grade comes from the score, never the venue: a flipped is_winner changes nothing", () => {
    const flipped = {
      ...mnfFourth,
      period_markets: (mnfFourth.period_markets as Q4Row[]).map((r) =>
        r.period === "1H" ? { ...r, is_winner: !r.is_winner } : r
      ),
    };
    expect(cardBody(renderQ4(flipped), "1st half points")).toBe(cardBody(renderQ4(mnfFourth), "1st half points"));
  });
});
