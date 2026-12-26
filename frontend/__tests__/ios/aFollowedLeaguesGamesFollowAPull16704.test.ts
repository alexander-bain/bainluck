/**
 * #16704: a pull on My Stuff reads a followed league's games as they stand now.
 * The league's own page is answered from a copy on the phone and another on the
 * server. What the reader sees is tested in
 * `BainLuckTests/AFollowedLeaguesGamesFollowAPull16704Tests.swift`. Hosted checks
 * compile no Swift, so this guard pins the wiring and the two servers' numbers.
 */

import { readFileSync } from "fs";
import { join } from "path";

const REPO = join(__dirname, "../../..");
const read = (path: string) => readFileSync(join(REPO, path), "utf8");

function number(source: string, pattern: RegExp): number {
  const found = source.match(pattern);
  if (!found) throw new Error(`Could not find ${pattern}`);
  return Number(found[1]);
}

describe("a followed league's games on My Stuff (#16704)", () => {
  const model = read("ios/Bain Luck/Bain Luck/ViewModels/MyStuffLandingViewModel295A.swift");
  const client = read("ios/Bain Luck/Bain Luck/Services/APIClient.swift");
  const leagueRoute = read("backend/app/routes/league_futures.py");
  const freshRoute = read("backend/app/routes/feed_prices.py");

  it("are read fresh when the reader asks, and the first draw doesn't wait for it", () => {
    expect(model).toMatch(
      /if userInitiated \|\| hadExistingSections \{\s*gamesReadNow = await readLeagueGamesFresh\([\s\S]*?onlyLive: !userInitiated\s*\)/
    );
    expect(model).toContain("APIClient.shared.fetchDiscoverPriceCards(eventIds: ids, marketIds: [])");
  });

  it("are asked for in batches the server takes", () => {
    const most = number(freshRoute, /^MAX_IDENTITIES = (\d+)$/m);
    expect(number(model, /stride\(from: 0, to: wanted\.count, by: (\d+)\)/)).toBeLessThanOrEqual(most);
    expect(number(model, /wanted\[start\.\.<min\(start \+ (\d+), wanted\.count\)\]/)).toBeLessThanOrEqual(most);
  });

  it("stay up for as long as the league's own answer could be the older one", () => {
    const onThePhone = number(client, /fetch\("\/api\/leagues\/\\\(sportKey\)", cacheTTL: (\d+)\)/);
    const onTheServer = number(leagueRoute, /^LEAGUE_GAMES_MIRROR_MAX_AGE = (\d+)$/m);
    const minutes = number(model, /leagueAnswerMaxAge: TimeInterval = (\d+) \* 60/);
    expect(minutes * 60).toBeGreaterThanOrEqual(onThePhone + onTheServer);
  });

  it("stay up when the league can't be read, for as long and no longer", () => {
    expect(model).toMatch(
      /if !pack\.hasItsGames, let last = lastGames\[id\] \{\s*pack\.events = last\.pack\.events\.filter \{[\s\S]*?return readAt\.timeIntervalSince\(max\(last\.readAt, ownRead\)\) < Self\.leagueAnswerMaxAge/
    );
    expect(model).toMatch(/if let kept = keptPacks\[idx\] \{ finalAcc\.mergePack\(kept\) \}/);
    expect(model).toContain("if !keptPacks.isEmpty, !(newFollowedSectionsEmpty && canSurfaceLoadError) {");
  });

  it("are shown when they were read on their own, even if no league could be", () => {
    // Before the page decides that nothing came, and keeps what it had.
    const shown = model.indexOf("completedPacks[idx]?.events = kept.events");
    expect(model).toMatch(/if kept\.events\.contains\(where: \{ gamesReadNow\.contains\(\$0\.event\.id\) \}\) \{\s*completedPacks\[idx\]\?\.events = kept\.events/);
    expect(shown).toBeLessThan(model.indexOf("let newFollowedSectionsEmpty = !finalPartition.hasFollowedContent"));
  });

  it("are remembered from the read that brought them, whatever the playoff grid did", () => {
    expect(model).toMatch(/pack\.gamesWereRead = !marketsFailed\s*pack\.marketsWereRead = !gridFailed/);
    expect(model).toContain("if pack.hasItsGames { lastGames[subjectsToHydrate[idx].id] = (pack, readAt) }");
    expect(model).toContain("if pack.hasItsMarkets { lastMarkets[subjectsToHydrate[idx].id] = (pack, readAt) }");
  });
});
