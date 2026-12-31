/**
 * #16275: Safari's app banner hands the app the address in its `app-argument`.
 * The game's pages gave none, so "Open" started the app wherever it was last,
 * without the game or the group the link named.
 */
import type { Metadata } from "next";

import { metadata as guessMetadata } from "@/app/guess/layout";
import { generateMetadata as roundMetadata } from "@/app/guess/showdown/r/[roundCode]/layout";
import { openerShareUrl } from "@/lib/guess/adOpener";
import { GUESS_PACK } from "@/lib/guess/pack";
import { scoreBackUrl } from "@/lib/guess/scoreBack";
import { buildGuessShareMetadata } from "@/lib/guess/sharePreview";
import type { GamePack, VersusCard } from "@/lib/guess/types";
import { getSiteUrl } from "@/lib/siteUrl";

/** The address the banner opens, read off the tag the way Safari splits it. */
function bannerAddress(meta: Metadata): string | null {
  const parts = String(meta.other?.["apple-itunes-app"] ?? "").split(", ");
  expect(parts[0]).toMatch(/^app-id=\d+$/);
  const given = parts.filter((part) => part.startsWith("app-argument="));
  expect(given.length).toBeLessThanOrEqual(1);
  return given[0]?.slice("app-argument=".length) ?? null;
}

const site = getSiteUrl();

describe("#16275 the banner opens the game the page is about", () => {
  it("names the day's game on /guess", () => {
    expect(bannerAddress(guessMetadata)).toBe(`${site}/guess`);
  });

  it("keeps a link's group and day, and never the sender's name or score", () => {
    const meta = buildGuessShareMetadata({
      pack: null,
      rawGroup: "madeupgroup1",
      rawDay: "2020-01-02",
      rawName: "Mara",
      rawC: "invite",
      rawUtmSource: "share",
    });
    // The name does reach the page's own address, so its absence below is a choice.
    expect(meta.alternates?.canonical).toContain("n=Mara");
    expect(bannerAddress(meta)).toBe(`${site}/guess?group=madeupgroup1&day=2020-01-02`);
  });

  describe("a link that holds what a friend sent", () => {
    const pack: GamePack = { ...GUESS_PACK, id: "2020-01-02" };
    const openerCard = GUESS_PACK.cards.find((card) => card.kind === "versus") as VersusCard;
    const opened = (link: Record<string, string>, opener: VersusCard | null = null) =>
      bannerAddress(
        buildGuessShareMetadata({
          pack,
          openerCard: opener,
          rawName: "Mara",
          rawC: link.c,
          rawDay: link.day,
          rawAsk: link.ask,
          rawCard: link.card,
          rawOpener: link.opener,
          rawFive: link.five,
          rawGroup: link.group,
        }),
      );
    const holds = (address: string | null) => Object.fromEntries(new URL(address ?? "").searchParams);
    const sent = (url: string) => {
      const { c, day, five, opener, ask } = Object.fromEntries(new URL(url).searchParams);
      return Object.fromEntries(Object.entries({ c, day, five, opener, ask }).filter(([, value]) => value !== undefined));
    };

    it("keeps the card and their pick, an ad's question, or their five-card score", () => {
      const card = { c: "invite", day: pack.id, ask: "1", card: "2" };
      expect(holds(opened(card))).toEqual(card);
      const question = sent(openerShareUrl("boston", 1, "ask_rival"));
      expect(holds(opened(question, openerCard))).toEqual(question);
      for (let five = 0; five <= 5; five += 1) {
        const score = sent(scoreBackUrl(pack, five));
        expect(score.five).toBe(String(five));
        expect(holds(opened(score))).toEqual(score);
      }
    });

    it("keeps none of it when it does not pass its own checks", () => {
      for (const broken of [{ ask: "9" }, { five: "6" }, { five: "4", ask: "9" }]) {
        expect(holds(opened({ c: "invite", day: pack.id, ...broken } as Record<string, string>))).toEqual({ day: pack.id });
      }
      expect(holds(opened({ c: "invite", day: pack.id, five: "4", group: "madeupgroup1" }))).toEqual({
        day: pack.id,
        group: "madeupgroup1",
      });
    });
  });

  it("opens the plain game when the group code or the day is not a real one", () => {
    for (const rawGroup of ["bad!code", "short", "two, parts", ""]) {
      const meta = buildGuessShareMetadata({ pack: null, rawGroup, rawDay: "soon", rawName: "Mara" });
      expect({ rawGroup, opens: bannerAddress(meta) }).toEqual({ rawGroup, opens: `${site}/guess` });
    }
  });

  it.each([
    ["/guess/start", () => import("@/app/guess/start/layout")],
    ["/guess/rodeo", () => import("@/app/guess/rodeo/layout")],
    ["/guess/showdown", () => import("@/app/guess/showdown/layout")],
    ["/guess/known-for-rodeo", () => import("@/app/guess/known-for-rodeo/page")],
  ])("names %s itself, not the day's game it would inherit", async (route, load) => {
    expect(bannerAddress((await load()).metadata)).toBe(`${site}${route}`);
  });

  it("names the round a Showdown link is for, and Showdown when the code cannot be a round", () => {
    const opens = (roundCode: string) => bannerAddress(roundMetadata({ params: { roundCode } }));
    expect(opens("madeUp_Round-1")).toBe(`${site}/guess/showdown/r/madeUp_Round-1`);
    expect(opens("bad!code")).toBe(`${site}/guess/showdown`);
    expect(opens("a,%20b")).toBe(`${site}/guess/showdown`);
  });
});
