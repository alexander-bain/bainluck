/**
 * #16313: the iPhone asks for every Arena pair with a stored key, and only a live pair on
 * the open screen lets go of it. There is no Swift runtime here, so this reads the source.
 * TasteArenaDealKey16313Tests.swift runs the same rules on a Mac.
 */
import fs from "fs";
import path from "path";

const APP = path.join(__dirname, "../../../ios/Bain Luck/Bain Luck");
const read = (file: string) => fs.readFileSync(path.join(APP, file), "utf8");
const model = read("ViewModels/TasteArenaViewModel.swift");
const view = read("Views/TasteArenaView.swift");
const client = read("Services/APIClient.swift");

const between = (source: string, start: string, end: string) => {
  const from = source.indexOf(start);
  expect(from).toBeGreaterThan(-1);
  const to = source.indexOf(end, from);
  expect(to).toBeGreaterThan(from);
  return source.slice(from, to);
};

describe("the app's Arena pairs are never lost", () => {
  it("asks for no pair without a kept key", () => {
    const request = between(client, "func fetchTasteArenaNextDuel(", "func submitTasteArenaTurn(");
    expect(request).toContain("clientRequestId: String)");
    expect(request).toContain('"client_request_id": clientRequestId');
    const deal = between(model, "private func deal(", "private func keepDealKey(");
    expect(deal).toContain("let key = keepDealKey(in: slot)");
    expect(deal).toContain("fetchNextDuel(freePlay, key)");
    // One place asks, and the first load and Next both go through it.
    expect(model.match(/\bfetchNextDuel\(/g)).toHaveLength(1);
    expect(model.match(/await deal\(|= deal\(/g)).toHaveLength(2);
  });

  it.each([
    ["the first load", "func loadInitial()", "func screenClosed()"],
    ["Next", "func loadNextDuel(", "func goBackToPreviousDuel()"],
  ])("lets go of a key after %s only while the screen is open", (_what, start, end) => {
    const load = between(model, start, end);
    const open = load.indexOf("guard nextDuelGeneration == targetNextGen else { return }");
    const settled = load.indexOf("settleDealKey(of: dealt)");
    expect(open).toBeGreaterThan(load.indexOf("deal(freePlay:"));
    expect(settled).toBeGreaterThan(open);
  });

  it("clears a key in one place, and only the open screen's own live pair", () => {
    const settle = between(model, "private func settleDealKey(", "private func readStoredPayoutKeys(");
    expect(settle).toContain(
      'guard dealt.duel.deck?.mode == "live_pool", stored[dealt.slot] == dealt.key else { return }',
    );
    // One write makes a key, and the other one clears it.
    expect(model.match(/set\(stored, forKey: Self\.pendingDealDefaultsKey\)/g)).toHaveLength(2);
    // A saved answer is not among them: a newer screen may be using the key by then.
    expect(between(model, "func submitVerdict(", "func loadOwnerOverview()")).not.toMatch(/DealKey/);
  });

  it("counts a pair when its save is confirmed, once, and names no number it does not know", () => {
    const save = between(model, "func submitVerdict(", "func loadOwnerOverview()");
    expect(save).toContain("let isFirstSave = turnResult == nil");
    const confirmed = save.indexOf("guard submitGeneration == targetGen, activeDuelId == targetDuelId");
    expect(save.indexOf("deck: duel.deck?.afterSavingAPair()")).toBeGreaterThan(confirmed);
    expect(save.match(/afterSavingAPair\(\)/g)).toHaveLength(1);
    const after = between(read("Models/TasteArenaModels.swift"), "func afterSavingAPair()", "struct TasteArenaNextDuelResponse");
    for (const unknown of ["remainingCards", "unpairedCards", "offeredUnansweredCards"]) {
      expect(after).toContain(`${unknown}: nil`);
    }
  });

  it("tells the model when Done or a swipe closes the screen", () => {
    expect(between(model, "func screenClosed()", "func startFreePlay()")).toContain("nextDuelGeneration &+= 1");
    expect(view).toMatch(/Button\("Done"\) \{\s+model\.screenClosed\(\)\s+dismiss\(\)/);
    expect(view).toContain(".onDisappear { model.screenClosed() }");
  });
});
