/** @jest-environment jsdom */

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { CollegeWinsChart, type CollegeWins } from "@/components/discover/comparisons/CollegeWinsChart";
import bracket from "../fixtures/uxp176_playoffs_ncaab_control.json";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch: boolean }) => <a {...props} />,
}));

const flags = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean };
const previous = flags.IS_REACT_ACT_ENVIRONMENT;
let root: Root;
let host: HTMLElement;

beforeEach(() => {
  flags.IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div");
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  flags.IS_REACT_ACT_ENVIRONMENT = previous;
});

function render(names: string[]) {
  const card: CollegeWins = {
    kind: "college_wins", source: "kalshi", year: 2030, thresholds: [24, 27],
    oldest_quote: new Date().toISOString(), expires_at: new Date(Date.now() + 3600000).toISOString(),
    rows: names.map((name, i) => ({
      name, market_id: String(i + 1), outcome_ids: [String(i * 2), String(i * 2 + 1)], probabilities: [.65, .28],
    })),
  };
  act(() => root.render(<CollegeWinsChart card={card} />));
  return Array.from(host.querySelectorAll("a"));
}

it("uses each school's own captured crest and prints only the school", () => {
  const teams = [
    "Arizona Wildcats", "Arkansas Razorbacks", "Duke Blue Devils", "Gonzaga Bulldogs",
    "Illinois Fighting Illini", "Kansas Jayhawks", "Louisville Cardinals", "UCLA Bruins", "Virginia Cavaliers",
  ];
  expect(bracket.league).toBe("ncaa-basketball");
  const labels = teams.map(team => team.split(" ")[0]);
  const links = render(labels);
  expect(links).toHaveLength(teams.length);
  links.forEach((link, i) => {
    const matches = bracket.teams.filter(t => t.name === teams[i]);
    expect(matches).toHaveLength(1);
    const image = link.querySelector("img")!;
    expect(image.src).toBe(matches[0].logo_url);
    expect(image.alt).toBe("");
    expect(link.querySelector(".school")!.textContent!.trim()).toBe(labels[i]);
    expect(link.getAttribute("href")).toBe("/futures/" + (i + 1));
  });
});

it("refuses state schools, suffixes, fragments and lookalikes", () => {
  const names = ["Arizona State", "Kansas State", "West Virginia", "Illinois State", "Virginia Tech",
    "Gonzaga Prep", "UC", "Duke City", "Louisville State", "Arkansas State", "Ucla", "Duke ", "toString"];
  const links = render(names);
  expect(host.querySelectorAll("img")).toHaveLength(0);
  expect(links).toHaveLength(names.length);
});

it("keeps the link and both chances after an image error and resets on school change", () => {
  const [link] = render(["Duke"]);
  const image = link.querySelector("img")!;
  act(() => { image.dispatchEvent(new Event("error")); });
  expect(image.hidden).toBe(true);
  expect(link.getAttribute("href")).toBe("/futures/1");
  expect(link.textContent).toContain("Duke");
  expect(link.textContent).toContain("24+ wins, 65%");
  expect(link.textContent).toContain("27+ wins, 28%");
  const [changed] = render(["Kansas"]);
  expect(changed.querySelector("img")!.hidden).toBe(false);
  expect(changed.querySelector("img")!.src).not.toBe(image.src);
  expect(render(["Kansas State"])[0].querySelector("img")).toBeNull();
});
