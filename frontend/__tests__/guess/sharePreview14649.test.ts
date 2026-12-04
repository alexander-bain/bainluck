import { generateMetadata } from "@/app/guess/page";
import {
  buildGuessShareMetadata,
  cutToHalfSentence,
  DEFAULT_GUESS_TITLE,
  fetchPackForMetadata,
  GUESS_SHARE_ALT,
  GUESS_SHARE_IMAGE,
  maxPackScore,
  parseChallengeParams,
  pickPreviewSubjects,
  PLAIN_GUESS_DESCRIPTION,
} from "@/lib/guess/sharePreview";
import type { GamePack, PackCard } from "@/lib/guess/types";

function makeSideCard(
  id: string,
  topic: string,
  short: string,
): PackCard {
  return {
    id,
    kind: "side",
    flavor: "side",
    ours: false,
    topic,
    emoji: "🎯",
    prompt: `Prompt for ${short}`,
    short,
    context: "Plain context sentence.",
    extras: ["⭐", "✨"],
    answer: 62,
  };
}

function makePack(cards: PackCard[], id = "2024-06-15"): GamePack {
  return {
    id,
    code: "d1",
    asOf: "Jun 15, 2024",
    perRound: 5,
    steps: [
      { name: "Easy", how: "Tap" },
      { name: "Medium", how: "Tap" },
      { name: "Hard", how: "Slide" },
    ],
    topics: ["Odd stuff", "Stars", "Sports"],
    cards,
  };
}

// 15 cards -> 10 side cards (max 10 each = 100) + 5 chance cards (max 20 each = 100) -> max 200
function makeStandard15Pack(): GamePack {
  const cards: PackCard[] = [
    makeSideCard("c1", "Odd stuff", "Brady runs for president"),
    makeSideCard("c2", "Sports", "McIlroy wins the Open"),
    makeSideCard("c3", "Stars", "Hathaway wins an Oscar"),
    makeSideCard("c4", "Odd stuff", "No magnitude 8 earthquake"),
    makeSideCard("c5", "Sports", "Oilers win Stanley Cup"),
    ...Array.from({ length: 5 }, (_, i) => makeSideCard(`s${i}`, "Stars", `Star pick one ${i}`)),
    ...Array.from({ length: 5 }, (_, i) => ({
      id: `ch${i}`,
      kind: "chance" as const,
      flavor: "straight" as const,
      ours: false,
      topic: "Odd stuff",
      emoji: "🌍",
      prompt: `Chance prompt ${i}`,
      short: `Chance item ${i}`,
      context: "Context.",
      extras: ["🌐", "🔭"],
      answer: 45,
      sources: "public probabilities",
    })),
  ];
  return makePack(cards);
}

describe("#14649 /guess dynamic share words (639: A + 641: C)", () => {
  const origFetch = global.fetch;

  afterEach(() => {
    global.fetch = origFetch;
    jest.restoreAllMocks();
  });

  test("cutToHalfSentence applies 641: C word cut, preposition rule, article rule, and <3 word guard", () => {
    expect(cutToHalfSentence("Brady runs for president")).toBe("Brady runs for\u2026");
    expect(cutToHalfSentence("Hathaway wins an Oscar")).toBe("Hathaway wins\u2026");
    expect(cutToHalfSentence("McIlroy wins the Open")).toBe("McIlroy wins\u2026");
    expect(cutToHalfSentence("Chiefs win in January")).toBe("Chiefs win in\u2026");
    expect(cutToHalfSentence("Will a team win")).toBe("Will\u2026");
    expect(cutToHalfSentence("Bloomberg IPO")).toBeNull();
    expect(cutToHalfSentence("Yes")).toBeNull();
  });

  test("pickPreviewSubjects removes 24-char limit, prefers cuttable shorts per topic, and enforces max 1 sports topic", () => {
    const pack = makePack([
      makeSideCard("c1", "Odd stuff", "Bloomberg IPO"), // <3 words, skipped in favor of c4
      makeSideCard("c2", "Sports", "Longer sports headline than twenty four characters"),
      makeSideCard("c3", "Golf", "Rory wins Open"),
      makeSideCard("c4", "Odd stuff", "Brady runs for president"),
      makeSideCard("c5", "Stars", "Hathaway wins an Oscar"),
    ]);
    const picked = pickPreviewSubjects(pack.cards);
    expect(picked).toEqual({
      subjects: [
        "Brady runs for president",
        "Longer sports headline than twenty four characters",
        "Hathaway wins an Oscar",
      ],
      halfSentences: [
        "Brady runs for\u2026",
        "Longer sports\u2026",
        "Hathaway wins\u2026",
      ],
      remaining: 2,
    });
  });

  test("row 1: plain link or invalid/missing score prints three half-sentences + Guess the chance.", () => {
    const pack = makePack([
      makeSideCard("c1", "Odd stuff", "Brady runs for president"),
      makeSideCard("c2", "Stars", "Hathaway wins an Oscar"),
      makeSideCard("c3", "Sports", "McIlroy wins the Open"),
      ...Array.from({ length: 12 }, (_, i) => makeSideCard(`x${i}`, "Odd stuff", `Extra card item ${i}`)),
    ]);
    for (const rawScore of [undefined, "", "-1", "16.5", "999", "abc"]) {
      const meta = buildGuessShareMetadata({ pack, rawName: "Sam", rawScore });
      expect(meta.openGraph?.title).toBe(
        "Brady runs for\u2026 Hathaway wins\u2026 McIlroy wins\u2026 Guess the chance.",
      );
      expect(meta.twitter?.title).toBe(meta.openGraph?.title);
      expect(meta.openGraph?.description).toBe(PLAIN_GUESS_DESCRIPTION);
      expect(meta.twitter?.description).toBe(PLAIN_GUESS_DESCRIPTION);
    }
  });

  test("row 2: valid n and valid s prints challenger score title and Today description", () => {
    const pack = makeStandard15Pack();
    const meta = buildGuessShareMetadata({ pack, rawName: "  Sam  ", rawScore: "165" });
    expect(meta.openGraph?.title).toBe("Sam scored 165. Can you beat it?");
    expect(meta.twitter?.title).toBe("Sam scored 165. Can you beat it?");
    expect(meta.openGraph?.description).toBe(
      "Today: Brady runs for president, McIlroy wins the Open, Hathaway wins an Oscar and 12 more. Guess the Chance on Bain Luck. No betting.",
    );
    expect(meta.twitter?.description).toBe(meta.openGraph?.description);
    expect(meta.openGraph?.images).toEqual([
      { url: GUESS_SHARE_IMAGE, width: 1200, height: 630, alt: GUESS_SHARE_ALT },
    ]);
    expect(meta.twitter?.images).toEqual([GUESS_SHARE_IMAGE]);
  });

  test("row 3: valid s with missing or control-only n uses Can you beat {s} today?", () => {
    const pack = makeStandard15Pack();
    for (const rawName of [undefined, "", "   ", "\x00\x1f"]) {
      const meta = buildGuessShareMetadata({ pack, rawName, rawScore: "165" });
      expect(meta.openGraph?.title).toBe("Can you beat 165 today?");
      expect(meta.twitter?.title).toBe("Can you beat 165 today?");
      expect(meta.openGraph?.description).toBe(
        "Today: Brady runs for president, McIlroy wins the Open, Hathaway wins an Oscar and 12 more. Guess the Chance on Bain Luck. No betting.",
      );
    }
  });

  test("row 4: failed or timed-out pack read falls back cleanly with zero errors", async () => {
    global.fetch = jest.fn().mockRejectedValue(new Error("timeout")) as unknown as typeof fetch;
    const pack = await fetchPackForMetadata("2024-06-14");
    expect(pack).toBeNull();

    const meta = await generateMetadata({
      searchParams: Promise.resolve({ n: "Sam", s: "165", day: "2024-06-14" }),
    });
    expect(meta.openGraph?.title).toBe(DEFAULT_GUESS_TITLE);
    expect(meta.twitter?.title).toBe(DEFAULT_GUESS_TITLE);
    expect(meta.openGraph?.description).toBe(PLAIN_GUESS_DESCRIPTION);
    expect(meta.twitter?.description).toBe(PLAIN_GUESS_DESCRIPTION);
  });

  test("forwards day query param, caches for 600s, and enforces score upper bound", async () => {
    const pack = makeStandard15Pack();
    expect(maxPackScore(pack)).toBe(200);
    expect(parseChallengeParams("Sam", "200", 200)).toEqual({ name: "Sam", score: 200 });
    expect(parseChallengeParams("Sam", "201", 200)).toEqual({ name: "Sam", score: null });

    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ pack }),
    });
    global.fetch = fetchMock as unknown as typeof fetch;

    const meta = await generateMetadata({
      searchParams: Promise.resolve({ day: "2024-06-14", n: "Sam", s: "165" }),
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, opts] = fetchMock.mock.calls[0];
    expect(String(url)).toContain("/api/guess/today?day=2024-06-14");
    expect(opts.next).toEqual({ revalidate: 600 });
    expect(meta.openGraph?.title).toBe("Sam scored 165. Can you beat it?");
  });

  test("guards: never prints percentages or venue names even if pack/name tries to smuggle one", () => {
    const dirtyPack = makePack([
      makeSideCard("c1", "Odd stuff", "Bad 75% claim"),
      makeSideCard("c2", "Odd stuff", "EU fines TikTok soon"),
      makeSideCard("c3", "Stars", "Hathaway wins an Oscar"),
      makeSideCard("c4", "Sports", "McIlroy wins the Open"),
      makeSideCard("c5", "Tech", "Kalshi market test"),
    ]);
    const meta = buildGuessShareMetadata({
      pack: dirtyPack,
      rawName: "Sam 50%",
      rawScore: "20",
    });
    const combined = [
      meta.openGraph?.title,
      meta.twitter?.title,
      meta.openGraph?.description,
      meta.twitter?.description,
    ].join(" ");
    expect(combined).not.toMatch(/\d+\s*%/);
    expect(combined).not.toMatch(/\b(kalshi|polymarket|sportsbook|betmgm|draftkings|fanduel)\b/i);
    expect(meta.openGraph?.title).toBe("Can you beat 20 today?");
  });
});
