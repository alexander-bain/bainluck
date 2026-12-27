/**
 * #14073: a school's three Search cards (football, men's and women's basketball) carry one
 * name. Each must say which sport it is and lead to that sport's own team page, or a reader
 * sees one school listed three times with no way to tell the rows apart.
 */
import { renderToStaticMarkup } from "react-dom/server";

import SearchTeamCard from "@/components/SearchTeamCard";
import type { SearchTeam } from "@/lib/types";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
jest.mock("@/lib/analytics", () => ({ track: jest.fn(), markSearchDestination: jest.fn() }));

const school = (id: number, sport_key: string, record: string, sport_label?: string): SearchTeam => ({
  id,
  name: "Harbor State Gulls",
  slug: `gulls-${id}`,
  abbreviation: "HSG",
  logo: null,
  record,
  sport_key,
  ...(sport_label ? { sport_label } : {}),
  query_names_team: true,
});

const CARDS = [
  school(10, "americanfootball_ncaaf", "8-5", "Football"),
  school(11, "basketball_ncaab", "7-4", "Men's Basketball"),
  school(12, "basketball_wncaab", "9-2", "Women's Basketball"),
];

const text = (html: string) => html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
const href = (html: string) => /href="([^"]+)"/.exec(html)?.[1];

describe("a school's three Search cards", () => {
  const html = CARDS.map((team) => renderToStaticMarkup(<SearchTeamCard team={team} />));

  test("each names its sport, and no two say the same", () => {
    const labels = html.map((one, i) => text(one).replace("Harbor State Gulls", "").replace(CARDS[i].record ?? "", ""));
    expect(new Set(labels).size).toBe(3);
    for (const label of labels) expect(label.replace(/[^A-Za-z]/g, "").length).toBeGreaterThan(3);
  });

  test("each says its sport in the plain words the server sent", () => {
    const said = html.map((one) => text(one.replace(/&#x27;/g, "'")));
    expect(said[0]).toBe("HSG Harbor State Gulls 8-5 · Football");
    expect(said[1]).toBe("HSG Harbor State Gulls 7-4 · Men's Basketball");
    expect(said[2]).toBe("HSG Harbor State Gulls 9-2 · Women's Basketball");
    for (const one of said) expect(one).not.toMatch(/NCAA/i);
  });

  test("a card the server sent no such words for names its league as before", () => {
    const older = renderToStaticMarkup(<SearchTeamCard team={school(11, "basketball_ncaab", "7-4")} />);
    expect(text(older)).toBe("HSG Harbor State Gulls 7-4 · NCAAB");
    const blank = renderToStaticMarkup(
      <SearchTeamCard team={{ ...school(11, "basketball_ncaab", "7-4"), sport_label: "  " }} />,
    );
    expect(text(blank)).toBe("HSG Harbor State Gulls 7-4 · NCAAB");
  });

  test("each shows its own record", () => {
    html.forEach((one, i) => expect(text(one)).toContain(CARDS[i].record));
  });

  test("each leads to its own sport's team page", () => {
    const links = html.map(href);
    expect(new Set(links).size).toBe(3);
    for (const link of links) expect(link).toMatch(/\/team\/harbor-state-gulls$/);
  });
});
