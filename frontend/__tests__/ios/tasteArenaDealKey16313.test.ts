/**
 * #16313: the iPhone asks for every Arena pair with a key, and lets go of the key only
 * when the pair can no longer be lost. There is no Swift runtime here, so this reads the
 * source. TasteArenaDealKey16313Tests.swift runs the same rules on a Mac.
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
    const deal = between(model, "private func deal(", "private func settleDealKey(");
    expect(deal).toContain("fetchNextDuel(freePlay, keepDealKey(freePlay: freePlay))");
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
    const settled = load.indexOf("settleDealKey(for:");
    expect(open).toBeGreaterThan(load.indexOf("deal(freePlay:"));
    expect(settled).toBeGreaterThan(open);
    expect(load).not.toContain("dropDealKey");
  });

  it("keeps a wave pair's key until its answer is saved", () => {
    const settle = between(model, "private func settleDealKey(", "private func keepDealKey(");
    expect(settle).toMatch(/== "staged_wave" \{\s+keyedWaveDuelId = duel\.duelId\s+\} else \{\s+dropDealKey/);
    const answer = between(model, "try await submitTurn(payload)", "} catch {");
    expect(answer).toMatch(/if keyedWaveDuelId == targetDuelId \{\s+keyedWaveDuelId = nil\s+dropDealKey/);
  });

  it("tells the model when Done or a swipe closes the screen", () => {
    expect(between(model, "func screenClosed()", "func startFreePlay()")).toContain("nextDuelGeneration &+= 1");
    expect(view).toMatch(/Button\("Done"\) \{\s+model\.screenClosed\(\)\s+dismiss\(\)/);
    expect(view).toContain(".onDisappear { model.screenClosed() }");
  });
});
