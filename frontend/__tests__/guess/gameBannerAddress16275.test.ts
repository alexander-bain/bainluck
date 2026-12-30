/**
 * #16275: Safari's app banner hands the app the address in its `app-argument`.
 * The game's pages gave none, so "Open" started the app wherever it was last,
 * without the game or the group the link named.
 */
import type { Metadata } from "next";

import { metadata as guessMetadata } from "@/app/guess/layout";
import { generateMetadata as roundMetadata } from "@/app/guess/showdown/r/[roundCode]/layout";
import { buildGuessShareMetadata } from "@/lib/guess/sharePreview";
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
