import { readFileSync } from "node:fs";
import path from "node:path";
import { renderToStaticMarkup } from "react-dom/server";

import SearchTypeChoices from "@/components/SearchTypeChoices";
import { classifySearchTypeChoices, normalizeSearchTitle } from "@/lib/searchTypeChoices";
import type { Event, FuturesMarket, SearchEventConcept, SearchTeam } from "@/lib/types";

const SEARCH_PAGE_CODE = readFileSync(
  path.join(process.cwd(), "app/search/page.tsx"),
  "utf8",
);

function makeTeam(id: number, name: string): SearchTeam {
  return {
    id,
    name,
    slug: name.toLowerCase().replace(/[^a-z0-9]+/g, "-"),
    abbreviation: null,
    logo: null,
    record: null,
    sport_key: "soccer_epl",
  };
}

function makeConcept(key: string, name: string): SearchEventConcept {
  return {
    key,
    name,
    domain: "weather",
    market_id: 901,
  };
}

function makeFuture(id: number, name: string): FuturesMarket {
  return {
    id,
    source: "kalshi",
    external_id: `ext-${id}`,
    sport: "culture",
    sport_name: "Culture",
    name,
    market_type: "binary",
    resolution_date: "2024-11-15T20:00:00Z",
    status: "open",
    outcomes: [
      { id: id * 10 + 1, name: "Yes", probability: 0.55, rank: 1 },
      { id: id * 10 + 2, name: "No", probability: 0.45, rank: 2 },
    ],
  } as FuturesMarket;
}

function makeEvent(id: number, awayTeam: string, homeTeam: string): Event {
  return {
    id,
    external_id: `ev-${id}`,
    sport: "soccer_epl",
    sport_name: "Soccer",
    away_team: awayTeam,
    home_team: homeTeam,
    commence_time: "2024-11-15T20:00:00Z",
    status: "scheduled",
  } as Event;
}

describe("840: D search labeled choices by type", () => {
  it("labels both types when Tavora spans a team and a place/event without a unique exact title", () => {
    const decision = classifySearchTypeChoices({
      query: "Tavora",
      teams: [makeTeam(1, "Tavora Athletic")],
      events: [],
      futures: [],
      eventConcepts: [makeConcept("weather:tavora-coast", "Tavora Coast Storms")],
    });

    expect(decision.mode).toBe("labeled-choices");
    expect(decision.groups.map((g) => g.label)).toEqual(["Events", "Teams"]);

    const html = renderToStaticMarkup(
      <SearchTypeChoices
        decision={decision}
        query="Tavora"
        totalCount={2}
        selectedType={null}
        onSelectType={() => {}}
      />,
    );
    expect(html).toContain('data-testid="search-type-choices"');
    expect(html).toContain("Teams (1)");
    expect(html).toContain("Events (1)");
  });

  it("treats five team results alone as a single type with no multi-type bar", () => {
    const decision = classifySearchTypeChoices({
      query: "Tavora",
      teams: [
        makeTeam(1, "Tavora United"),
        makeTeam(2, "Tavora Rovers"),
        makeTeam(3, "Tavora City"),
        makeTeam(4, "Tavora North"),
        makeTeam(5, "Tavora Academy"),
      ],
      events: [],
      futures: [],
    });

    expect(decision.mode).toBe("single-type");
    expect(decision.groups).toHaveLength(1);

    const html = renderToStaticMarkup(
      <SearchTypeChoices
        decision={decision}
        query="Tavora"
        totalCount={5}
        selectedType={null}
        onSelectType={() => {}}
      />,
    );
    expect(html).toBe("");
  });

  it("keeps the unique exact Tavora hit when longer titles also match in another type", () => {
    const decision = classifySearchTypeChoices({
      query: "Tavora",
      teams: [makeTeam(1, "Tavora"), makeTeam(2, "Tavora Reserves")],
      events: [makeEvent(10, "Tavora Athletic", "Harbor Stags")],
      futures: [makeFuture(20, "Tavora Championship Winner")],
    });

    expect(decision.mode).toBe("exact-hit");
    expect(decision.uniqueExactHit).toEqual({ kind: "team", title: "Tavora" });

    const html = renderToStaticMarkup(
      <SearchTypeChoices
        decision={decision}
        query="Tavora"
        totalCount={4}
        selectedType={null}
        onSelectType={() => {}}
      />,
    );
    expect(html).toBe("");
  });

  it("labels both types when two exact Tavora titles exist across different types", () => {
    const decision = classifySearchTypeChoices({
      query: "Tavora",
      teams: [makeTeam(1, "Tavora")],
      events: [],
      futures: [makeFuture(20, "Tavora")],
    });

    expect(decision.mode).toBe("labeled-choices");
    expect(decision.uniqueExactHit).toBeNull();
    expect(decision.groups.map((g) => g.label)).toEqual(["Teams", "Markets"]);

    const html = renderToStaticMarkup(
      <SearchTypeChoices
        decision={decision}
        query="Tavora"
        totalCount={2}
        selectedType={null}
        onSelectType={() => {}}
      />,
    );
    expect(html).toContain('data-testid="search-type-choices"');
    expect(html).toContain("Teams (1)");
    expect(html).toContain("Markets (1)");
  });

  it("uses total_results for the Games pill when games span multiple pages", () => {
    const decision = classifySearchTypeChoices({
      query: "Tavora",
      teams: [],
      events: [makeEvent(26, "Tavora Athletic", "Harbor Stags")],
      eventsTotalCount: 26,
      futures: [makeFuture(20, "Tavora Championship Winner")],
    });

    expect(decision.mode).toBe("labeled-choices");
    const gamesGroup = decision.groups.find((g) => g.kind === "event");
    expect(gamesGroup?.count).toBe(26);
  });

  it("matches the Markets pill and All pill to the rendered Markets and Teams section headers when a family and flat market appear together", () => {
    const familyHeadline = makeFuture(101, "Tavora Cup Winner");
    const familyMemberA = makeFuture(102, "Tavora Runner Up");
    const familyMemberB = makeFuture(103, "Tavora Top Scorer");
    const flatMarket = makeFuture(201, "Tavora Coach Next Team");
    const team = makeTeam(1, "Tavora Athletic");

    const families = [
      {
        family_key: "tavora-cup",
        label: "Tavora Cup",
        headline: familyHeadline,
        members: [familyMemberA, familyMemberB],
        more_count: 0,
        member_count: 3,
      },
    ];
    const allFutures = [familyHeadline, familyMemberA, familyMemberB, flatMarket];

    const shownIds = new Set<number>([
      families[0].headline.id,
      ...families[0].members.map((m) => m.id),
    ]);
    const renderedFlatFutures = allFutures.filter((m) => !shownIds.has(m.id));
    const renderedHeaderTotal = families.length + renderedFlatFutures.length;

    const decision = classifySearchTypeChoices({
      query: "Tavora",
      teams: [team],
      events: [],
      futures: allFutures,
      families,
    });

    expect(decision.mode).toBe("labeled-choices");
    const marketsGroup = decision.groups.find((g) => g.kind === "futures");
    expect(marketsGroup?.count).toBe(renderedHeaderTotal);
    expect(marketsGroup?.count).toBe(2);

    const totalCount = 1 + renderedHeaderTotal;
    const html = renderToStaticMarkup(
      <SearchTypeChoices
        decision={decision}
        query="Tavora"
        totalCount={totalCount}
        selectedType={null}
        onSelectType={() => {}}
      />,
    );
    expect(html).toContain("All (3)");
    expect(html).toContain("Teams (1)");
    expect(html).toContain("Markets (2)");
    expect(SEARCH_PAGE_CODE).toContain("const futuresDisplayCount = families.length + flatFutures.length;");
    expect(SEARCH_PAGE_CODE).toContain("+ futuresDisplayCount");
  });

  it("resets and ignores selectedResultType when pagination moves to a page without that type", () => {
    expect(SEARCH_PAGE_CODE).toContain("useEffect(() => {\n    setSelectedResultType(null);\n  }, [query, sportFilter, currentPage]);");
    expect(SEARCH_PAGE_CODE).toContain("typeChoices.groups.some((group) => group.kind === selectedResultType)");
    expect(SEARCH_PAGE_CODE).toContain("selectedType={activeTypeFilter}");
  });

  it("ignores teams with a null sport_key so phantom Teams pills never hide working results", () => {
    const nullSportTeam = { ...makeTeam(10, "Tavora Ghost"), sport_key: null as unknown as string };
    const onlyGhostAndGame = classifySearchTypeChoices({
      query: "Tavora",
      teams: [nullSportTeam],
      events: [makeEvent(1, "Tavora Athletic", "Harbor Rovers")],
      eventsTotalCount: 1,
      futures: [],
    });
    expect(onlyGhostAndGame.mode).toBe("single-type");
    expect(onlyGhostAndGame.groups.map((g) => g.kind)).toEqual(["event"]);

    const mixedWithValidTeam = classifySearchTypeChoices({
      query: "Tavora",
      teams: [nullSportTeam, makeTeam(11, "Tavora Real")],
      events: [makeEvent(1, "Tavora Athletic", "Harbor Rovers")],
      eventsTotalCount: 1,
      futures: [],
    });
    expect(mixedWithValidTeam.mode).toBe("labeled-choices");
    expect(mixedWithValidTeam.groups.find((g) => g.kind === "team")?.count).toBe(1);
    expect(SEARCH_PAGE_CODE).toContain("isRenderableSearchTeam(team)");
  });

  it("keeps distinct non-Latin suffixes from collapsing into the same normalized title", () => {
    expect(normalizeSearchTitle("Tavora 世界")).not.toBe(normalizeSearchTitle("Tavora 東京"));
    expect(normalizeSearchTitle("Tavora α")).not.toBe(normalizeSearchTitle("Tavora"));

    const decision = classifySearchTypeChoices({
      query: "Tavora",
      teams: [makeTeam(1, "Tavora α")],
      events: [],
      futures: [makeFuture(20, "Tavora β")],
    });
    expect(decision.mode).toBe("labeled-choices");
    expect(decision.uniqueExactHit).toBeNull();
  });

  it("wires classifySearchTypeChoices and SearchTypeChoices cleanly in app/search/page.tsx", () => {
    expect(SEARCH_PAGE_CODE).toContain("classifySearchTypeChoices");
    expect(SEARCH_PAGE_CODE).toContain("<SearchTypeChoices");
    expect(SEARCH_PAGE_CODE).toContain("search-section-");
  });
});
