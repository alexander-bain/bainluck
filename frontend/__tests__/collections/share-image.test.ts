jest.mock("next/og", () => ({ ImageResponse: jest.fn((element, size) => ({ element, size })) }));
jest.mock("@/lib/collections", () => ({ ...jest.requireActual("@/lib/collections"), fetchCollection: jest.fn() }));

import { ImageResponse } from "next/og";
import Image from "@/app/collections/[slug]/opengraph-image";
import ContainerImage from "@/app/containers/[slug]/opengraph-image";
import { fetchCollection, parseCollection } from "@/lib/collections";
import { accentFor } from "@/components/og/UnfurlCard";
import { UNFURL_CACHE_MOVING } from "@/lib/unfurlImageCache";
import { event, nflHub, mlbHub, question } from "./fixtures";

const read = jest.mocked(fetchCollection);
const response = jest.mocked(ImageResponse);
async function imageProps(slug: string) {
  await Image({ params: Promise.resolve({ slug }) });
  return (response.mock.calls[response.mock.calls.length - 1][0] as { props: Record<string, unknown> }).props;
}

describe("collection share image names its public edition without inventing a probability", () => {
  beforeEach(() => { read.mockReset(); response.mockClear(); });
  test("NFL and MLB use their supplied collection name, edition and sport", async () => {
    for (const [fixture, category] of [[nflHub(), "football"], [mlbHub(), "baseball"]] as const) {
      const hub = parseCollection(fixture, fixture.slug);
      read.mockResolvedValue(hub);
      expect(await imageProps(fixture.slug)).toMatchObject({ title: hub.title, subtitle: hub.edition, rows: [], accent: accentFor(category), verdict: hub.note ?? "Explore games, results and related markets." });
    }
    expect(response.mock.calls[0][1]).toEqual({ width: 1200, height: 630, headers: { "cache-control": UNFURL_CACHE_MOVING } });
  });
  test("withdrawal drops the old name, edition and member facts", async () => {
    const raw = nflHub();
    read.mockResolvedValue(parseCollection({ ...raw, state: "withdrawn" }, raw.slug));
    expect(await imageProps(raw.slug)).toMatchObject({ title: "Collection", subtitle: null, rows: [], verdict: "This collection is no longer available." });
  });
  test("transient failure stays unavailable without asserting absence or a fake result", async () => {
    read.mockRejectedValue(new Error("503"));
    expect(await imageProps("nfl-2026-week-4")).toMatchObject({ title: "Collection", rows: [], verdict: "This collection is temporarily unavailable." });
  });
});

// #13103: the picture is the set. It outlives its numbers, so they are drawn
// only with the time they were read.
describe("the picture of a shared set shows its first three rows and their date", () => {
  type Member = ReturnType<typeof event> | ReturnType<typeof question>;
  const readAt = (member: Member, at: string | null): Member => {
    const card = member.card;
    if ("current_odds" in card) Object.assign(card.current_odds, { captured_at: at });
    else Object.assign(card, { prices_updated_at: at });
    return member;
  };
  const market = (id: number, name: string, outcomes: Array<[string, number]>, status = "open") => {
    const member = question(id, null, status, "baseball_mlb");
    member.card.name = name;
    member.card.top_outcomes = outcomes.map(([label, probability], i) => ({ id: id * 10 + i, name: label, probability, rank: i + 1, movement: 0 }));
    member.card.outcome_count = outcomes.length;
    return member;
  };
  const marketsOnly = (members: Member[]) => ({
    ...mlbHub(), sections: [{ class: "title", count: members.length, members }], member_count: members.length, withheld: [], withheld_count: 0,
  });
  const drawn = async (raw: { slug: string }) => {
    read.mockResolvedValue(parseCollection(raw, raw.slug));
    const props = await imageProps(raw.slug);
    await ContainerImage({ params: Promise.resolve({ slug: raw.slug }) });
    const twin = (response.mock.calls[response.mock.calls.length - 1][0] as { props: Record<string, unknown> }).props;
    expect(twin).toEqual(props);
    return props;
  };

  beforeEach(() => {
    // Two hours before the fixture's kickoff.
    jest.useFakeTimers({ now: new Date("2026-10-04T18:00:00Z") });
    read.mockReset(); response.mockClear();
  });
  afterEach(() => jest.useRealTimers());

  test("an NFL week: open games in the set's own order, the favorite and its chance, and the oldest reading", async () => {
    const raw = nflHub();
    const members = raw.sections[0].members;
    readAt(members[0], "2026-10-04T13:05:00Z");
    readAt(members[1], "2026-10-04T13:20:00Z");
    // A finished game is passed over, however fresh its last number is.
    readAt(members[2], "2026-10-04T17:00:00Z");
    Object.assign(members[1].card, { home_team: "Harbor City Gulls", away_team: "Lakeside Owls", commence_time: "2026-10-04T17:00:00Z", current_odds: { home_probability: 0.38, away_probability: 0.62, captured_at: "2026-10-04T13:20:00Z" } });
    readAt(raw.sections[1].members[0], "2026-10-04T14:00:00Z");
    expect(await drawn(raw)).toMatchObject({
      verdict: null,
      note: "As of Oct 4, 6:05 AM PT",
      rows: [
        { name: "Kansas City Chiefs", probability: "60%", fraction: 0.6, sublabel: "Buffalo Bills at Kansas City Chiefs" },
        { name: "Lakeside Owls", probability: "62%", fraction: 0.62, sublabel: "Lakeside Owls at Harbor City Gulls" },
        { name: "Yes", probability: "65%", sublabel: "Josh Allen: 2+ passing touchdowns?" },
      ],
    });
  });

  test("a set of markets: the leader over the market's name, three at most", async () => {
    const props = await drawn(marketsOnly([
      readAt(market(1, "Harbor Lights Prize", [["Silver Finch", 0.31], ["Paper Moon", 0.44]]), "2026-10-04T16:00:00Z"),
      readAt(market(2, "Will the Harbor Bridge open by Friday?", [["No", 0.73], ["Yes", 0.27]]), "2026-10-04T15:00:00Z"),
      readAt(market(3, "Lakeside Cup winner", [["Blue Heron", 0.995], ["Red Kite", 0.005]]), "2026-10-04T16:30:00Z"),
      readAt(market(4, "Fourth in line", [["Never drawn", 0.5]]), "2026-10-04T10:00:00Z"),
    ]));
    expect(props).toMatchObject({ verdict: null, note: "As of Oct 4, 8:00 AM PT" });
    expect((props.rows as Array<Record<string, unknown>>).map((row) => [row.name, row.probability, row.sublabel])).toEqual([
      ["Paper Moon", "44%", "Harbor Lights Prize"],
      // The number answers the market's own name, as on every card, so "No" never leads.
      ["Yes", "27%", "Will the Harbor Bridge open by Friday?"],
      [expect.stringContaining("Blue Heron"), expect.stringMatching(/99/), "Lakeside Cup winner"],
    ]);
  });

  test("a member with no reading time, no chance or a result is passed over", async () => {
    const settled = readAt(market(3, "Settled one", [["Won already", 1]], "resolved"), "2026-10-04T16:00:00Z");
    const called = readAt(market(5, "Called one", [["Red Kite", 0.98]]), "2026-10-04T16:00:00Z");
    Object.assign(called.card, { settled_winner: "Red Kite" });
    const unpriced = market(4, "No price yet", [["Nobody", 0.5]]);
    Object.assign(unpriced.card.top_outcomes[0], { probability: null });
    readAt(unpriced, "2026-10-04T16:00:00Z");
    const props = await drawn(marketsOnly([
      readAt(market(1, "Undated", [["Blue Heron", 0.6]]), null),
      settled, called, unpriced,
      readAt(market(2, "Dated", [["Paper Moon", 0.4]]), "2026-10-04T16:00:00Z"),
    ]));
    expect((props.rows as Array<{ sublabel: string }>).map((row) => row.sublabel)).toEqual(["Dated"]);
    expect(props.note).toBe("As of Oct 4, 9:00 AM PT");
  });

  test("no usable member: no rows, no date, and a sentence that carries no undated chance", async () => {
    const props = await drawn(marketsOnly([market(1, "Undated", [["Blue Heron", 0.6]]), market(2, "Undated too", [["Red Kite", 0.7]])]));
    expect(props).toMatchObject({ rows: [], note: null, verdict: "MLB 2026 Postseason. 2 markets, each one clear percentage." });
    expect(await drawn(nflHub())).toMatchObject({ rows: [], note: null, verdict: "Explore games, results and related markets." });
  });

  test("a withdrawn or unreadable set shows no rows, even when its members are dated", async () => {
    const raw = nflHub();
    raw.sections[0].members.forEach((member) => readAt(member, "2026-10-04T13:05:00Z"));
    expect(await drawn({ ...raw, state: "withdrawn" } as typeof raw)).toMatchObject({ rows: [], note: null, verdict: "This collection is no longer available." });
    read.mockRejectedValue(new Error("503"));
    expect(await imageProps(raw.slug)).toMatchObject({ rows: [], note: null, verdict: "This collection is temporarily unavailable." });
  });
});
