/**
 * #16554: made-up boards for the rank table in the component gallery. Every song, show, model, lab
 * and team is invented, and so is every number. The tests draw the same boards.
 */

import type { RankBoard } from "@/lib/rankTable";

/** A row's chances of #1, #2 and #3. */
const chances = (...probabilities: number[]) => probabilities.map((probability) => ({ probability }));

/** One market for each place, given the highest chance that anybody has of it. */
const places = (period: string, firstMarketId: number, ...highest: number[]) =>
  highest.map((chance, i) => ({ place: i + 1, period, marketId: firstMarketId + i, highest: chance }));

/** An initials chip, where a real list has a cover, a portrait or a logo. */
function Initials({ of }: { of: string }) {
  return (
    <span
      aria-hidden="true"
      className="flex h-6 w-6 items-center justify-center rounded-md bg-surface-elevated text-[10px] font-semibold text-text-secondary-strong"
    >
      {of}
    </span>
  );
}

export const SONGS: RankBoard = {
  title: "Songs of the week",
  subject: "Song",
  contenders: 20,
  places: places("This week", 990101, 0.43, 0.28, 0.24),
  rows: [
    { name: "Paper Lanterns", detail: "Ines Merrow", chances: chances(0.43, 0.21, 0.12) },
    { name: "Night Ferry", detail: "The Calders", chances: chances(0.31, 0.28, 0.15) },
    { name: "Slow Orbit", detail: "Tamsin Row", chances: chances(0.09, 0.18, 0.22) },
    { name: "Glass Harbor", detail: "Juno Vale", chances: chances(0.06, 0.11, 0.17) },
    { name: "Kite Weather", detail: "Moss & Dane", chances: chances(0.04, 0.08, 0.13) },
  ],
};

export const SHOWS: RankBoard = {
  title: "Most watched shows",
  subject: "Show",
  contenders: 10,
  places: places("This week", 990201, 0.58, 0.34, 0.27),
  rows: [
    { name: "The Long Thaw", art: <Initials of="LT" />, chances: chances(0.58, 0.22, 0.09) },
    { name: "The Unusually Quiet Winter on Harbor Street", art: <Initials of="QW" />, chances: chances(0.21, 0.34, 0.18) },
    { name: "Second Kitchen", art: <Initials of="SK" />, chances: chances(0.11, 0.19, 0.27) },
    { name: "Low Tide", art: <Initials of="LO" />, chances: chances(0.004, 0.12, 0.19) },
  ],
};

export const MODELS: RankBoard = {
  title: "Best AI models",
  subject: "Model",
  contenders: 12,
  places: places("End of January", 990301, 0.47, 0.33, 0.34),
  rows: [
    { name: "Juniper 4", detail: "Lab North", chances: chances(0.47, 0.33, 0.12) },
    { name: "Heron", detail: "Open Field", chances: chances(0.36, 0.31, 0.19) },
    { name: "Quartz Mini", detail: "Calder Labs", chances: chances(0.11, 0.21, 0.34) },
    { name: "Wren 2", detail: "Lab North", chances: chances(0.04, 0.09, 0.2) },
  ],
};

export const STANDINGS: RankBoard = {
  title: "Harbor Division",
  subject: "Team",
  contenders: 5,
  places: places("Final standings", 990401, 0.62, 0.41, 0.38),
  rows: [
    { name: "Ashfern Otters", detail: "11–4", art: <Initials of="AO" />, chances: chances(0.62, 0.25, 0.09) },
    { name: "Merrow Kites", detail: "10–5", art: <Initials of="MK" />, chances: chances(0.27, 0.41, 0.2) },
    { name: "Calder Bay", detail: "8–7", art: <Initials of="CB" />, chances: chances(0.08, 0.22, 0.38) },
    { name: "Tamsin Pines", detail: "6–9", art: <Initials of="TP" />, chances: chances(0.02, 0.09, 0.23) },
    { name: "Juno Rovers", detail: "4–11", art: <Initials of="JR" />, chances: chances(0.004, 0.03, 0.1) },
  ],
};

/** The shows again, but nobody sent the chance that Second Kitchen is #3. */
export const INCOMPLETE_SHOWS: RankBoard = {
  ...SHOWS,
  rows: SHOWS.rows.map((row) =>
    row.name === "Second Kitchen" ? { ...row, chances: [row.chances[0], row.chances[1], null] } : row,
  ),
};
