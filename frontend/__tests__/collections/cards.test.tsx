import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("next/link", () => {
  const ReactLib = require("react");
  return { __esModule: true, default: ({ href, children, ...props }: { href: string; children: React.ReactNode }) => ReactLib.createElement("a", { href, ...props }, children) };
});
jest.mock("@/components/Analytics", () => ({ useAnalyticsContext: () => ({ track: () => {} }) }));

import { CollectionMemberCard, isRelatedMixedListing } from "@/components/collections/CollectionMemberCard";
import CollectionHub from "@/components/collections/CollectionHub";
import { forgetAcceptedCollections, parseCollection, settleCollectionRead } from "@/lib/collections";
import { nflHub, mlbHub } from "./fixtures";

describe("collection readers see the supplied card facts", () => {
  test("ordinary game and question keep their canonical member destinations", () => {
    const hub = parseCollection(nflHub(), "nfl-2026-week-4");
    const scheduled = renderToStaticMarkup(<CollectionMemberCard member={hub.members[0]} />);
    expect(scheduled).toContain('href="/events/7"');
    expect(scheduled).toContain("60%");
    expect(scheduled).toContain("40%");
    const prop = renderToStaticMarkup(<CollectionMemberCard member={hub.related["event:7"][0]} />);
    expect(prop).toContain('href="/futures/70"');
    expect(prop).toContain("Josh Allen");
    expect(prop).toContain("65%");
  });
  test("settled question says Won while missing price never becomes zero", () => {
    const hub = parseCollection(mlbHub(), "mlb-2026-postseason");
    const settled = renderToStaticMarkup(<CollectionMemberCard member={hub.members[1]} />);
    expect(settled).toContain('href="/futures/81"');
    expect(settled).toContain("Dodgers");
    expect(settled).toContain("Won");
    expect(settled).not.toContain("100%");
    const absent = renderToStaticMarkup(<CollectionMemberCard member={hub.members[2]} />);
    expect(absent).toContain("1 outcome without a probability yet");
    expect(absent).not.toContain("0%");
  });
  test("final without an authoritative grade remains explicitly unavailable", () => {
    const raw = mlbHub();
    delete ((raw.sections[1].members[0] as ReturnType<typeof import("./fixtures").question>).card.top_outcomes[0] as { is_winner?: boolean }).is_winner;
    const hub = parseCollection(raw, raw.slug);
    const markup = renderToStaticMarkup(<CollectionMemberCard member={hub.members[1]} />);
    expect(markup).toContain("Result unavailable");
    expect(markup).not.toContain(">Won<");
  });
});

// #10089: Polymarket's mixed game listing (totals, spreads and a team-win leg)
// under its own game repeated the game's winner with a different number.
describe("a game's related mixed listing is a link, not a second winner number", () => {
  // Market 70 (related to game 7, Bills 40% / Chiefs 60%) becomes the served
  // shape of 59911155 "Browns vs. Jets": a Polymarket `field` whose third leg
  // is the away team at a number that differs from the game card's.
  const mixedHub = (patch: Record<string, unknown> = {}) => {
    const raw = nflHub();
    const listing = raw.sections[1].members[0] as ReturnType<typeof import("./fixtures").question>;
    Object.assign(listing.card, { name: "Bills vs. Chiefs", source: "polymarket", market_type: "field", outcome_count: 3,
      top_outcomes: [{ id: 1, name: "O/U 47.5", probability: 0.55, rank: 1 }, { id: 2, name: "Spread -2.5", probability: 0.51, rank: 2 }, { id: 3, name: "Buffalo Bills", probability: 0.41, rank: 3 }] }, patch);
    return parseCollection(raw, raw.slug);
  };
  beforeEach(() => forgetAcceptedCollections());

  test("under its game it is a link to the whole listing with no percentages", () => {
    const hub = mixedHub();
    const game = hub.members.find((m) => m.key === "event:7")!;
    const listing = hub.related["event:7"][0];
    expect(isRelatedMixedListing(listing, game)).toBe(true);
    const markup = renderToStaticMarkup(<CollectionMemberCard member={listing} relatedGame={game} />);
    expect(markup).toContain('href="/futures/70"');
    expect(markup).toContain("Bills vs. Chiefs");
    expect(markup).toContain("3 markets on this game");
    expect(markup).not.toMatch(/\d%/);
  });
  test("on the hub the game keeps its one number; the listing is a plain named link (#10146, #5342)", () => {
    const hub = mixedHub();
    settleCollectionRead(hub.slug, { hub });
    const page = renderToStaticMarkup(<CollectionHub slug={hub.slug} />);
    expect(page).toMatch(/<a href="\/futures\/70" data-related-market="market:70"[^>]*><span[^>]*>Bills vs\. Chiefs<\/span>/);
    expect(page).not.toContain("data-related-listing-link");
    expect(page).toMatch(/<a href="\/events\/7" data-more-on-game="event:7"[^>]*>More on this game/);
    expect(page).not.toContain("41%");
    expect(page).toContain("40%");
  });
  test("a settled listing under its game is the same link, not a second result", () => {
    const hub = mixedHub({ status: "resolved" });
    const markup = renderToStaticMarkup(<CollectionMemberCard member={hub.related["event:7"][0]} relatedGame={hub.members.find((m) => m.key === "event:7")} />);
    expect(markup).toContain("data-related-listing-link");
    expect(markup).not.toContain("Won");
  });
  test.each([
    ["standalone (no game context)", {}, null],
    ["related to a different game", {}, "event:8"],
    ["a Kalshi field ladder under its game", { source: "kalshi" }, "event:7"],
    ["a duel under its game", { market_type: "duel" }, "event:7"],
    ["an unshaped market under its game", { market_type: null }, "event:7"],
  ])("control: %s keeps its existing card and percentages", (_name, patch, gameKey) => {
    const hub = mixedHub(patch);
    const listing = hub.related["event:7"][0];
    const game = gameKey ? hub.members.find((m) => m.key === gameKey) : undefined;
    expect(isRelatedMixedListing(listing, game)).toBe(false);
    const markup = renderToStaticMarkup(<CollectionMemberCard member={listing} relatedGame={game} />);
    expect(markup).not.toContain("data-related-listing-link");
    expect(markup).toContain("Bills vs. Chiefs");
    expect(markup).toMatch(/\d%/);
  });
});

// #10146 (Alex, build 34): a per-game "Related questions (363)" toggle dumped
// every ladder rung and player row inline. The hub now draws one quiet link to
// the game page, which applies its own display rules, so the link carries no count.
// #5342: a short served list also names each question as a plain link to its own
// page (no card, number or count); weekMarketLinks5342.test.tsx pins the bound.
describe("a game's questions are one deliberate tap away, not an inline toggle", () => {
  beforeEach(() => forgetAcceptedCollections());
  const page = () => {
    const hub = parseCollection(nflHub(), "nfl-2026-week-4");
    settleCollectionRead(hub.slug, { hub });
    return renderToStaticMarkup(<CollectionHub slug={hub.slug} />);
  };

  test("no toggle and no related question cards on the hub; the question is a plain link", () => {
    const html = page();
    expect(html).not.toContain("<details");
    expect(html).not.toContain("Related questions");
    expect(html).not.toContain('data-collection-member="market:70"');
    expect(/<ul data-related-markets="event:7".*?<\/ul>/.exec(html)?.[0]).not.toMatch(/\d%/);
    expect(html).toMatch(/<ul data-related-markets="event:7"[^>]*><li><a href="\/futures\/70" data-related-market="market:70"[^>]*><span[^>]*>Josh Allen: 2\+ passing touchdowns\?<\/span><span aria-hidden="true">›<\/span><\/a><\/li><\/ul>/);
  });
  test("the game with questions gets one link to its own game page, with no count", () => {
    const links = page().match(/<a [^>]*data-more-on-game="[^"]+"[^>]*>More on this game<span aria-hidden="true">›<\/span><\/a>/g) ?? [];
    expect(links).toHaveLength(1);
    expect(links[0]).toContain('href="/events/7"');
    expect(links[0]).toContain('data-more-on-game="event:7"');
  });
  test("control: games without questions draw no link, and questions no game claims keep their cards", () => {
    const html = page();
    for (const key of ["event:8", "event:9", "market:71", "market:72"]) expect(html).not.toContain(`data-more-on-game="${key}"`);
    for (const key of ["event:8", "event:9", "market:71", "market:72"]) expect(html).toContain(`data-collection-member="${key}"`);
  });
});
