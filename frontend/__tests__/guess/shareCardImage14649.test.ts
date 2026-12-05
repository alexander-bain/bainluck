import { renderToStaticMarkup } from "react-dom/server";

import { isCrawlerDisallowed } from "@/lib/crawlPolicy";
import { renderGuessShareCard } from "@/lib/guess/shareCardImage";
import {
  buildGuessShareImageUrl,
  buildGuessShareMetadata,
  GUESS_SHARE_IMAGE,
  pickPreviewSubjects,
} from "@/lib/guess/sharePreview";
import type { GamePack, PackCard } from "@/lib/guess/types";

function makeCard(id: string, topic: string, short: string): PackCard {
  return {
    id,
    kind: "side",
    flavor: "side",
    ours: false,
    topic,
    emoji: "🎯",
    prompt: `Prompt for ${short}`,
    short,
    context: "Context.",
    extras: ["⭐", "✨"],
    answer: 55,
  };
}

function makeTestPack(id = "2024-06-15"): GamePack {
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
    cards: [
      makeCard("1", "Odd stuff", "Brady runs for president"),
      makeCard("2", "Stars", "Hathaway wins an Oscar"),
      makeCard("3", "Sports", "McIlroy wins the Open"),
      ...Array.from({ length: 12 }, (_, i) => makeCard(`x${i}`, "Odd stuff", `Extra item here ${i}`)),
    ],
  };
}

describe("#14649 Decision 642: B /guess share picture", () => {
  it("renders plain Take 3 picture with ?% marks using exact picked half-sentences", () => {
    const pack = makeTestPack();
    const picked = pickPreviewSubjects(pack.cards);
    expect(picked?.halfSentences).toEqual([
      "Brady runs for\u2026",
      "Hathaway wins\u2026",
      "McIlroy wins\u2026",
    ]);

    const html = renderToStaticMarkup(
      renderGuessShareCard({
        halfSentences: picked?.halfSentences ?? null,
        challengeName: null,
        challengeScore: null,
      }),
    );
    expect(html).toContain("Bain Luck");
    expect(html).toContain("No betting.");
    expect(html).toContain("Guess the Chance");
    expect(html).toContain("Brady runs for\u2026");
    expect(html).toContain("Hathaway wins\u2026");
    expect(html).toContain("McIlroy wins\u2026");
    expect(html.match(/\?%/g)).toHaveLength(3);
    expect(html.replace(/<[^>]+>/g, " ")).not.toMatch(/\d+\s*%/);
  });

  it("renders challenge banner with validated name and score without leaking percent numbers", () => {
    const html = renderToStaticMarkup(
      renderGuessShareCard({
        halfSentences: ["Brady runs for\u2026", "Digger gets\u2026", "McIlroy wins\u2026"],
        challengeName: "Sam",
        challengeScore: 165,
      }),
    );
    expect(html).toContain("Sam · 165");
    expect(html).toContain("Can you beat it?");
    expect(html).not.toContain("Guess the Chance");
    expect(html.match(/\?%/g)).toHaveLength(3);
    expect(html.replace(/<[^>]+>/g, " ")).not.toMatch(/\d+\s*%/);

    const anonHtml = renderToStaticMarkup(
      renderGuessShareCard({
        halfSentences: ["Brady runs for\u2026", "Digger gets\u2026", "McIlroy wins\u2026"],
        challengeName: null,
        challengeScore: 165,
      }),
    );
    expect(anonHtml).toContain("Score 165");
    expect(anonHtml).toContain("Can you beat it?");
  });

  it("renders fallback lines cleanly when halfSentences is null", () => {
    const html = renderToStaticMarkup(
      renderGuessShareCard({
        halfSentences: null,
        challengeName: null,
        challengeScore: null,
      }),
    );
    expect(html).toContain("Guess the Chance");
    expect(html).toContain("Fifteen cards a day");
    expect(html).not.toContain("?%");
  });

  it("routes plain links to /guess/opengraph-image and challenge links to /guess/share-image identically on og and twitter", () => {
    const pack = makeTestPack();

    const plain = buildGuessShareMetadata({ pack });
    expect(plain.openGraph?.images).toEqual([
      expect.objectContaining({ url: GUESS_SHARE_IMAGE, width: 1200, height: 630 }),
    ]);
    expect(plain.twitter?.images).toEqual([GUESS_SHARE_IMAGE]);
    expect(isCrawlerDisallowed(GUESS_SHARE_IMAGE)).toBe(false);

    const challenge = buildGuessShareMetadata({
      pack,
      rawName: "Sam",
      rawScore: "145",
      rawDay: "2024-06-14",
    });
    const expectedUrl = "/guess/share-image?s=145&n=Sam&day=2024-06-14";
    expect(challenge.openGraph?.images).toEqual([
      expect.objectContaining({ url: expectedUrl, width: 1200, height: 630 }),
    ]);
    expect(challenge.twitter?.images).toEqual([expectedUrl]);
    expect(isCrawlerDisallowed(expectedUrl)).toBe(false);
    expect(
      isCrawlerDisallowed(
        buildGuessShareImageUrl({ rawDay: "2024-06-14", challenge: { name: "Sam", score: 145 } }),
      ),
    ).toBe(false);
    expect(
      renderToStaticMarkup(
        renderGuessShareCard({ halfSentences: null, challengeName: null, challengeScore: null }),
      ),
    ).toContain("Guess the Chance");

    // Out-of-bounds score (> max 150) drops back to plain image route.
    const invalidChallenge = buildGuessShareMetadata({ pack, rawName: "Sam", rawScore: "999" });
    expect(invalidChallenge.openGraph?.images).toEqual([
      expect.objectContaining({ url: GUESS_SHARE_IMAGE, width: 1200, height: 630 }),
    ]);
    expect(invalidChallenge.twitter?.images).toEqual([GUESS_SHARE_IMAGE]);
  });
});
