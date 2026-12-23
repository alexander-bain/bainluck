import fs from "fs";
import path from "path";

jest.mock("next/og", () => ({
  ImageResponse: jest.fn((element, size) => ({ element, size })),
}));

jest.mock("@/lib/collections", () => ({
  ...jest.requireActual("@/lib/collections"),
  fetchCollection: jest.fn(),
}));

import { ImageResponse } from "next/og";
import { SITE_DEFAULT_DESCRIPTION, SITE_DEFAULT_TITLE } from "@/lib/siteShareMeta";
import { metadata as sportMetadata } from "@/app/sport/layout";
import { generateMetadata as futuresMetadata } from "@/app/futures/[id]/layout";
import { generateMetadata as collectionMetadata } from "@/app/collections/[slug]/layout";
import CollectionOgImage from "@/app/collections/[slug]/opengraph-image";
import { generateMetadata as tournamentMetadata } from "@/app/tournaments/[slug]/layout";
import { fetchCollection, parseCollection } from "@/lib/collections";
import { buildTournamentShareCopy } from "@/lib/tournamentShareMeta";
import {
  ABOVE_NINETY_NINE_PERCENT,
  BELOW_ONE_PERCENT,
  formatProbabilityPercent,
} from "@/lib/probabilityDisplay";
import { nflHub } from "../collections/fixtures";

const mockedFetchCollection = jest.mocked(fetchCollection);
const mockedImageResponse = jest.mocked(ImageResponse);

function mockJsonFetch(body: unknown) {
  global.fetch = jest.fn().mockResolvedValue({
    ok: true,
    status: 200,
    json: async () => body,
  }) as unknown as typeof fetch;
}

function assertAllowedVoice(text: string) {
  expect(text).not.toMatch(/\b(kalshi|polymarket)\b/i);
  const scrubbed = text
    .replace(/Probability, not betting\./g, "")
    .replace(/No betting\./g, "");
  expect(scrubbed).not.toMatch(/\bbet(?:ting|s)?\b/i);
}

describe("#14649 share previews", () => {
  afterEach(() => {
    jest.restoreAllMocks();
    mockedFetchCollection.mockReset();
    mockedImageResponse.mockClear();
  });

  test("rows 1-2: open yes-or-no futures preview leads with X% chance and guards <1% / >99%", async () => {
    mockJsonFetch({
      id: 30779445,
      name: "Victor Wembanyama to win MVP and DPOY this season",
      status: "open",
      market_type: "claim",
      outcomes: [{ name: "Yes", probability: 0.67 }],
    });

    const meta = await futuresMetadata({ params: Promise.resolve({ id: "30779445" }) });
    const expectedTitle = "67% chance: Victor Wembanyama to win MVP and DPOY this season | Bain Luck";
    const expectedDesc = "67% chance. See the chance over time on Bain Luck.";

    expect(meta.title).toBe("67% chance: Victor Wembanyama to win MVP and DPOY this season");
    expect(meta.openGraph?.title).toBe(expectedTitle);
    expect(meta.twitter?.title).toBe(expectedTitle);
    expect(meta.description).toBe(expectedDesc);
    expect(meta.openGraph?.description).toBe(expectedDesc);
    expect(meta.twitter?.description).toBe(expectedDesc);
    assertAllowedVoice(`${expectedTitle} ${expectedDesc}`);

    // Open yes-or-no near-zero prints <1%
    mockJsonFetch({
      id: 30779446,
      name: "Underdog claim",
      status: "open",
      market_type: "claim",
      outcomes: [
        { name: "Yes", probability: 0.002 },
        { name: "No", probability: 0.998 },
      ],
    });
    const lowMeta = await futuresMetadata({ params: Promise.resolve({ id: "30779446" }) });
    expect(lowMeta.openGraph?.title).toBe(`${BELOW_ONE_PERCENT} chance: Underdog claim | Bain Luck`);
    expect(lowMeta.twitter?.description).toBe(`${BELOW_ONE_PERCENT} chance. See the chance over time on Bain Luck.`);

    // Open yes-or-no near-certain (0.998 and exact 1) both print >99%, never 100%
    for (const highProb of [0.998, 1]) {
      mockJsonFetch({
        id: 30779447,
        name: "Near certain claim",
        status: "open",
        market_type: "claim",
        outcomes: [{ name: "Yes", probability: highProb }],
      });
      const highMeta = await futuresMetadata({ params: Promise.resolve({ id: "30779447" }) });
      expect(highMeta.openGraph?.title).toBe(
        `${ABOVE_NINETY_NINE_PERCENT} chance: Near certain claim | Bain Luck`,
      );
      expect(highMeta.twitter?.description).toBe(
        `${ABOVE_NINETY_NINE_PERCENT} chance. See the chance over time on Bain Luck.`,
      );
      expect(`${highMeta.openGraph?.title} ${highMeta.description}`).not.toContain("100%");
    }
  });

  test("row 3: open multi-outcome futures preview uses See the chance of each, unpriced leader prints no percent, settled keeps won copy", async () => {
    mockJsonFetch({
      id: 66031970,
      name: "NBA MVP 2026-27",
      status: "open",
      outcomes: [
        { name: "Nikola Jokic", probability: 0.42 },
        { name: "Shai Gilgeous-Alexander", probability: 0.31 },
        { name: "Luka Doncic", probability: 0.12 },
      ],
    });

    const meta = await futuresMetadata({ params: Promise.resolve({ id: "66031970" }) });
    const expectedDesc =
      "Nikola Jokic 42%, Shai Gilgeous-Alexander 31%, Luka Doncic 12%. See the chance of each on Bain Luck.";
    expect(meta.description).toBe(expectedDesc);
    expect(meta.openGraph?.description).toBe(expectedDesc);
    expect(meta.twitter?.description).toBe(expectedDesc);
    assertAllowedVoice(expectedDesc);

    // Open board whose leader has no probability takes no-leader branch and prints no %
    for (const emptyProb of [null, 0] as const) {
      mockJsonFetch({
        id: 66031972,
        name: "Next Oscar host?",
        status: "open",
        outcomes: [
          { name: "Option A", probability: emptyProb },
          { name: "Option B", probability: emptyProb },
        ],
      });
      const noLeader = await futuresMetadata({ params: Promise.resolve({ id: "66031972" }) });
      expect(noLeader.title).toBe("Next Oscar host?");
      expect(noLeader.openGraph?.title).toBe("Next Oscar host? | Bain Luck");
      expect(`${noLeader.openGraph?.title} ${noLeader.description}`).not.toMatch(/\d%/);
    }

    // Settled keeps existing winner copy
    mockJsonFetch({
      id: 66031971,
      name: "NBA Champion 2026",
      status: "resolved",
      outcomes: [
        { name: "Boston Celtics", probability: 1, is_winner: true },
        { name: "Denver Nuggets", probability: 0, is_winner: false },
      ],
    });
    const settled = await futuresMetadata({ params: Promise.resolve({ id: "66031971" }) });
    expect(settled.description).toBe(
      "Boston Celtics won (NBA Champion 2026). See the full probability board on Bain Luck.",
    );
  });

  test("row 4: market-only collection (/collections/oscars-2027) leads with top market and drops middle dot; game sets unchanged", async () => {
    const rawOscars = {
      state: "published",
      slug: "oscars-2027",
      revision: 12,
      edition: { kind: "theme_edition", subject: "oscars", edition: 2027 },
      container: { id: 9, name: "Oscars 2027", slug: "oscars-2027" },
      counts: { shown_count: 421, inventory_complete: true },
      page: { next_cursor: null },
      children: [],
      sections: [
        {
          class: "title",
          count: 1,
          members: [
            {
              type: "market",
              id: 5869747,
              event_id: null,
              destination: {
                kind: "market",
                id: 5869747,
                web: "/futures/5869747",
                api: "/api/futures/5869747",
              },
              card: {
                id: 5869747,
                name: "Oscar Winner: Best Director",
                sport: "entertainment",
                status: "open",
                top_outcomes: [
                  { id: 1, name: "Christopher Nolan", probability: 0.585 },
                  { id: 2, name: "Nathan Fielder", probability: 0.245 },
                ],
              },
            },
          ],
        },
      ],
      member_count: 1,
      withheld: [],
      withheld_count: 0,
    };

    const parsed = parseCollection(rawOscars, "oscars-2027");
    const expectedPct = formatProbabilityPercent(0.585);
    const expected = `Oscars 2027. Christopher Nolan ${expectedPct} for Oscar Winner: Best Director. 421 markets, each one clear percentage.`;

    mockedFetchCollection.mockResolvedValue(parsed);
    const meta = await collectionMetadata({ params: { slug: "oscars-2027" } });
    expect(meta.description).toBe(expected);
    expect(meta.openGraph?.description).toBe(expected);
    expect(meta.twitter?.description).toBe(expected);

    // #13103: the picture prints a chance only beside the time it was read. This market
    // has no reading time, so the picture's sentence leaves the chance out.
    await CollectionOgImage({ params: Promise.resolve({ slug: "oscars-2027" }) });
    type PictureProps = { verdict?: string | null; note?: string | null; rows: unknown[] };
    const ogProps = (mockedImageResponse.mock.calls[0][0] as { props: PictureProps }).props;
    expect(ogProps.verdict).toBe("Oscars 2027. 421 markets, each one clear percentage.");
    expect(ogProps.rows).toEqual([]);
    assertAllowedVoice(expected);

    // With a reading time, the same leader, chance and market are the picture's row, with the date.
    const [titleSection] = rawOscars.sections;
    const [director] = titleSection.members;
    const readOscars = {
      ...rawOscars,
      sections: [
        {
          ...titleSection,
          members: [{ ...director, card: { ...director.card, prices_updated_at: "2020-10-04T13:05:00Z" } }],
        },
      ],
    };
    mockedFetchCollection.mockResolvedValue(parseCollection(readOscars, "oscars-2027"));
    await CollectionOgImage({ params: Promise.resolve({ slug: "oscars-2027" }) });
    const datedProps = (mockedImageResponse.mock.calls[1][0] as { props: PictureProps }).props;
    expect(datedProps.rows).toEqual([
      expect.objectContaining({
        name: "Christopher Nolan",
        probability: expectedPct,
        sublabel: "Oscar Winner: Best Director",
      }),
    ]);
    expect(datedProps.note).toMatch(/^As of [A-Z][a-z]{2} 4, 6:05 AM PT$/);
    expect(datedProps.verdict).toBeNull();

    // Collection holding only settled markets omits leader sentence and never prints >99%
    const settledOscars = parseCollection(
      {
        ...rawOscars,
        counts: { shown_count: 2, inventory_complete: true },
        sections: [
          {
            class: "title",
            count: 2,
            members: [
              {
                type: "market",
                id: 5869747,
                event_id: null,
                destination: {
                  kind: "market",
                  id: 5869747,
                  web: "/futures/5869747",
                  api: "/api/futures/5869747",
                },
                card: {
                  id: 5869747,
                  name: "Oscar Winner: Best Picture",
                  sport: "entertainment",
                  status: "resolved",
                  top_outcomes: [{ id: 1, name: "Anora", probability: 1 }],
                },
              },
              {
                type: "market",
                id: 5869748,
                event_id: null,
                destination: {
                  kind: "market",
                  id: 5869748,
                  web: "/futures/5869748",
                  api: "/api/futures/5869748",
                },
                card: {
                  id: 5869748,
                  name: "Oscar Winner: Best Director",
                  sport: "entertainment",
                  status: "resolved",
                  top_outcomes: [{ id: 2, name: "Sean Baker", probability: 1 }],
                },
              },
            ],
          },
        ],
        member_count: 2,
      },
      "oscars-2027",
    );
    mockedFetchCollection.mockResolvedValue(settledOscars);
    const settledColMeta = await collectionMetadata({ params: { slug: "oscars-2027" } });
    expect(settledColMeta.description).toBe("Oscars 2027. 2 markets, each one clear percentage.");
    expect(settledColMeta.description).not.toContain(">99%");
    expect(settledColMeta.description).not.toContain("Anora");

    // Collection holding games keeps existing sentence
    mockedFetchCollection.mockResolvedValue(parseCollection(nflHub(), "nfl-2026-week-4"));
    const nflMeta = await collectionMetadata({ params: { slug: "nfl-2026-week-4" } });
    expect(nflMeta.description).toContain("Explore games, results and related markets.");
  });

  test("rows 5-6: home root defaults match Call 138 tagline and pitch", () => {
    const expectedTitle = "Bain Luck — Probability, not betting.";
    const expectedDescription =
      "Bain Luck shows you what's likely to happen next, in one clear percentage. Follow how it changes live, discover what's worth watching, or try guessing it yourself. No betting.";

    expect(SITE_DEFAULT_TITLE).toBe(expectedTitle);
    expect(SITE_DEFAULT_DESCRIPTION).toBe(expectedDescription);
    assertAllowedVoice(`${SITE_DEFAULT_TITLE} ${SITE_DEFAULT_DESCRIPTION}`);

    const layoutSource = fs.readFileSync(
      path.resolve(__dirname, "../../app/layout.tsx"),
      "utf8",
    );
    expect(layoutSource).toContain("SITE_DEFAULT_TITLE");
    expect(layoutSource).toContain("SITE_DEFAULT_DESCRIPTION");
    expect(layoutSource).toContain("default: SITE_DEFAULT_TITLE");
    expect(layoutSource).toContain("description: SITE_DEFAULT_DESCRIPTION");
    expect(layoutSource).toContain("title: SITE_DEFAULT_TITLE");
    expect(layoutSource).toContain('applicationCategory: "ReferenceApplication"');
    expect(layoutSource).not.toContain("FinanceApplication");
    expect(layoutSource).not.toContain('"Kalshi"');
    expect(layoutSource).not.toContain('"Polymarket"');
    expect(layoutSource).not.toContain("Bain Luck — Prediction Market Discovery");
    expect(layoutSource).not.toContain("translates betting");
  });

  test("row 7: /sport layout descriptions name every major sport without betting copy", () => {
    const expected =
      "Win probabilities across every major sport, each as one clear percentage: golf, basketball, football, hockey, baseball, soccer, tennis and MMA.";

    expect(sportMetadata.description).toBe(expected);
    expect(sportMetadata.openGraph?.description).toBe(expected);
    expect(sportMetadata.twitter?.description).toBe(expected);
    assertAllowedVoice(expected);
  });

  test("row 8 (decided tournament): settled /tournaments/us-open names champions won and never offers a chance of winning", async () => {
    const settledUsOpen = {
      title: "US Open 2026",
      subtitle: "Flushing Meadows",
      boards: [
        {
          label: "Men's Singles",
          rows: [
            { display_name: "Alexander Zverev", state: "won", probability: null },
            { display_name: "Ben Shelton", state: "eliminated", probability: null },
          ],
        },
        {
          label: "Women's Singles",
          rows: [
            { display_name: "Elena Rybakina", state: "won", probability: null },
            { display_name: "Aryna Sabalenka", state: "eliminated", probability: null },
          ],
        },
      ],
    };

    const copy = buildTournamentShareCopy(settledUsOpen);
    expect(copy.title).toBe("US Open 2026");
    expect(copy.description).toBe(
      "US Open 2026: Alexander Zverev and Elena Rybakina won.",
    );
    expect(copy.description).not.toContain("chance of winning");

    mockJsonFetch(settledUsOpen);
    const meta = await tournamentMetadata({ params: Promise.resolve({ slug: "us-open" }) });
    expect(meta.openGraph?.title).toBe("US Open 2026 | Bain Luck");
    expect(meta.twitter?.title).toBe("US Open 2026 | Bain Luck");
    expect(meta.description).toBe("US Open 2026: Alexander Zverev and Elena Rybakina won.");
    expect(meta.openGraph?.description).toBe("US Open 2026: Alexander Zverev and Elena Rybakina won.");
    expect(meta.twitter?.description).toBe("US Open 2026: Alexander Zverev and Elena Rybakina won.");
    assertAllowedVoice(meta.description ?? "");
  });
});
