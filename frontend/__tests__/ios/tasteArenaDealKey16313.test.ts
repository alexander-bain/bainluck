/**
 * #16313: the iPhone asks for every Arena pair with a key it keeps until that pair
 * is on screen, so a lost reply, a retry or a fresh launch brings the same pair.
 * There is no Swift runtime here, so this reads the two source files.
 */
import fs from "fs";
import path from "path";

const APP = path.join(__dirname, "../../../ios/Bain Luck/Bain Luck");
const model = fs.readFileSync(path.join(APP, "ViewModels/TasteArenaViewModel.swift"), "utf8");
const client = fs.readFileSync(path.join(APP, "Services/APIClient.swift"), "utf8");

const between = (source: string, start: string, end: string) => {
  const from = source.indexOf(start);
  expect(from).toBeGreaterThan(-1);
  const to = source.indexOf(end, from);
  expect(to).toBeGreaterThan(from);
  return source.slice(from, to);
};

describe("the app's Arena pair requests carry a kept key", () => {
  it("cannot ask for a pair without one", () => {
    const request = between(client, "func fetchTasteArenaNextDuel(", "func submitTasteArenaTurn(");
    expect(request).toContain("clientRequestId: String)");
    expect(request).toContain('"client_request_id": clientRequestId');
    const calls = model.match(/fetchTasteArenaNextDuel\([^)]*\)/g) ?? [];
    expect(calls).toHaveLength(2);
    for (const call of calls) expect(call).toContain("clientRequestId:");
  });

  it("drops the key only after both first reads arrive", () => {
    const first = between(model, "func loadInitial()", "func startFreePlay()");
    const kept = first.indexOf("keepDealKey(freePlay: false)");
    const arrived = first.indexOf("try await (stateTask, duelTask)");
    const dropped = first.indexOf("dropDealKey(freePlay: false)");
    expect(kept).toBeGreaterThan(-1);
    expect(arrived).toBeGreaterThan(kept);
    expect(dropped).toBeGreaterThan(arrived);
    expect(first.slice(first.indexOf("} catch {"))).not.toContain("dropDealKey");
  });

  it("keeps the key when Back overtakes the reply to Next", () => {
    const next = between(model, "func loadNextDuel(", "func goBackToPreviousDuel()");
    const guard = next.indexOf("guard nextDuelGeneration == targetNextGen else { return }");
    const dropped = next.indexOf("dropDealKey(freePlay: useFreePlay)");
    expect(guard).toBeGreaterThan(-1);
    expect(dropped).toBeGreaterThan(guard);
  });
});
