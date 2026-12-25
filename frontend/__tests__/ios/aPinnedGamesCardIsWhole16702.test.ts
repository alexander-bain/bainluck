/**
 * #16702: a game pinned in My Stuff is never cut to the room kept for it, and
 * that room is what its card needed last time. The room holds for the whole
 * visit (#14337), so a taller card is drawn smaller. What the reader sees is tested in
 * `BainLuckTests/APinnedGamesCardIsWhole16702Tests.swift`. Hosted checks compile
 * no Swift, so this guard pins the wiring.
 */

import { readFileSync } from "fs";
import { join } from "path";

const APP = join(__dirname, "../../..", "ios/Bain Luck/Bain Luck");
const read = (path: string) => readFileSync(join(APP, path), "utf8");

function slice(source: string, from: string, to: string): string {
  const start = source.indexOf(from);
  const end = source.indexOf(to, start + from.length);
  if (start < 0 || end < 0) throw new Error(`Could not find '${from}' then '${to}'`);
  return source.slice(start, end);
}

describe("a game pinned in My Stuff (#16702)", () => {
  const slot = read("Components/MyStuffPinnedSlotCard14337.swift");
  const page = read("Views/MyStuffView.swift");
  const card = slice(slot, "case .event(let event):", "case .market(let futures):");

  it("keeps its room for the whole visit, and a taller card is drawn smaller", () => {
    // Measured at its full size first, then scaled, then given the room.
    expect(card).toMatch(
      /\.onAppear \{ measured\(card\.size\.height\) \}\s*\.onChange\(of: card\.size\.height\) \{ _, height in measured\(height\) \}\s*\}\)\s*\.scaleEffect\(MyStuffPinnedSlotLayout14337\.gameScale\(needs: cardNeeds, room: slotHeight\)\)\s*\.frame\(maxWidth: \.infinity, minHeight: slotHeight, maxHeight: slotHeight, alignment: \.leading\)/
    );
  });

  it("remembers what its card needed", () => {
    expect(slice(slot, "private func measured(_ height: CGFloat) {", "\n    }")).toMatch(
      /cardNeeds = height\s*PinnedGameRoom16702\.keep\(height, for: pin, at: dynamicTypeSize\)/
    );
    expect(slice(slot, "private var slotHeight: CGFloat {", "\n    }")).toContain(
      "gameRooms[PinnedGameRoom16702.name(pin, dynamicTypeSize)]"
    );
  });

  it("gets a new room only when the reader isn't looking", () => {
    expect(page).toContain(".environment(\\.pinnedGameRooms16702, pinnedGameRooms16702)");
    const leaves = slice(page, "if oldTab == .myStuff && newTab != .myStuff {", "} else if");
    const background = slice(page, "case .background:", "case .active:");
    const read = "pinnedGameRooms16702 = PinnedGameRoom16702.all()";
    for (const moment of [leaves, background]) expect(moment).toContain(read);
    // Those two and the first value, at launch.
    expect(page.split(read)).toHaveLength(4);
  });
});
