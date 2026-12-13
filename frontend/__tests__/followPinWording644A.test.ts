/** Decision 644: A website wording guard (#14724):
 * - Follow = team / league / person (ongoing)
 * - Pin = single game / single market (bookmark)
 * - "Save" is not used for Pin or Follow
 * - Golf has no dead local "+ Follow" / "Following" control
 */
import { readFileSync } from "fs";
import { join } from "path";

describe("Decision 644: A — website Follow vs Pin wording guard (#14724)", () => {
  const root = process.cwd();

  it("EventCard183A pin control uses Pin/Unpin and never Save game / Remove from saved", () => {
    const src = readFileSync(join(root, "components/EventCard183A.tsx"), "utf8");
    expect(src).toContain('"Pin game"');
    expect(src).toContain('"Unpin game"');
    expect(src).not.toContain('"Save game"');
    expect(src).not.toContain('"Remove from saved"');
  });

  it("My Stuff distinguishes pinning a game/market from following teams without calling followed teams saved", () => {
    const src = readFileSync(join(root, "app/my-stuff/page.tsx"), "utf8");
    expect(src).toContain("Pin a game or a market and it lands here.");
    expect(src).toContain("This page shows the teams you follow.");
    expect(src).not.toContain("Follow a team or a market and it lands here.");
    expect(src).not.toContain("This page follows the teams you have saved.");
  });

  it("Golf page removes the dead local-only + Follow tour toggle", () => {
    const src = readFileSync(join(root, "app/categories/golf/page.tsx"), "utf8");
    expect(src).not.toContain("bainluck_golf_followed_tours");
    expect(src).not.toContain("+ Follow");
    expect(src).not.toContain("isFollowing");
  });

  it("PinButton uses Pin / Pinned / Unpin terminology", () => {
    const src = readFileSync(join(root, "components/PinButton.tsx"), "utf8");
    expect(src).toContain("Unpin");
    expect(src).toContain("Pinned");
    expect(src).not.toContain("Save game");
  });
});
