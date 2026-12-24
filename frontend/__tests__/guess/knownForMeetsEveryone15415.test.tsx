/** @jest-environment jsdom */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import KnownForRodeo from "@/app/guess/known-for-rodeo/KnownForRodeo";
import {
  currentKnownForDeal, KNOWN_FOR_REVEAL_MS, type KnownForDeckChunk, type KnownForDeckIndex, type KnownForPerson,
} from "@/lib/guess/knownForRodeo";
import { readKnownForHistory } from "@/lib/guess/knownForRodeoStorage";

jest.mock("@/hooks", () => ({ usePageTracking: jest.fn(), useScrollDepth: jest.fn(), useEngagementTime: jest.fn() }));

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

/** Invented people and titles, two to a file. */
const NAMES = ["Mara Quill", "Ellis Vale", "Pippa Ash", "Orin Finch", "Nell Rowan", "Tamsin Rook"];
const person = (id: number): KnownForPerson => ({
  id, name: NAMES[id - 1], portrait: "", top: "movie/1",
  choices: [
    { id: "movie/1", title: "Harbor Song", year: "2004", poster: "" },
    { id: "tv/2", title: "Rain on Larch Lane", year: "2012", poster: "" },
    { id: "movie/3", title: "Paper Lighthouse", year: "2018", poster: "" },
    { id: "movie/4", title: "A Kite for Winter", year: "2021", poster: "" },
  ],
});
const files: Record<string, KnownForDeckChunk> = {
  "one.json": { people: [person(1), person(2)] },
  "two.json": { people: [person(3), person(4)] },
  "three.json": { people: [person(5), person(6)] },
};
// As the real index is written: it does not say who is in which file.
const index: KnownForDeckIndex = {
  captured: "2026-12-09", totalPeople: 6, chunkSize: 2,
  chunks: Object.keys(files).map(file => ({ file, count: 2 })),
};

let host: HTMLDivElement;
let root: Root;
let loadChunk: jest.Mock;

/** A visit: the server hands over the index and the first file only. */
async function visit() {
  if (root) await act(async () => { root.unmount(); });
  root = createRoot(host);
  await act(async () => {
    root.render(<KnownForRodeo initialIndex={index} initialChunkFile="one.json"
      initialDeck={{ captured: "2026-12-09", people: files["one.json"].people }} loadChunk={loadChunk} />);
  });
}
const shown = () => NAMES.find(name => host.querySelector("#known-for-question")?.textContent?.includes(name));
const tap = (words: string) => act(async () => {
  Array.from(host.querySelectorAll("button")).find(node => node.textContent?.startsWith(words))!.click();
});
const loaded = () => loadChunk.mock.calls.map(([file]) => file);

beforeEach(async () => {
  jest.useFakeTimers({ now: new Date("2026-06-01T12:00:00Z") });
  window.localStorage.clear();
  host = document.body.appendChild(document.createElement("div"));
  loadChunk = jest.fn(async (file: string) => files[file]);
  await visit();
});
afterEach(async () => {
  await act(async () => { root.unmount(); });
  host.remove();
  jest.useRealTimers();
});

test("short rides meet everybody in the deck before anybody comes back", async () => {
  const met = [shown()];
  for (let ride = 1; ride < NAMES.length; ride += 1) {
    await tap("Rain on Larch Lane");
    await tap("Ride again");
    met.push(shown());
  }
  expect(new Set(met).size).toBe(NAMES.length);
  expect(loaded()).toEqual(["two.json", "three.json"]);

  // Now everybody has been met: the one seen longest ago is back, and nothing is fetched again.
  await tap("Rain on Larch Lane");
  await tap("Ride again");
  expect(shown()).toBe(met[0]);
  expect(loaded()).toHaveLength(2);
});

test("a file is fetched when it is needed, not before", async () => {
  await tap("Rain on Larch Lane");
  await tap("Ride again");
  expect(loaded()).toEqual([]);
  await tap("Rain on Larch Lane");
  await tap("Ride again");
  expect(loaded()).toEqual(["two.json"]);
});

test("a player who comes back another day goes on where the deck was left", async () => {
  for (let ride = 0; ride < 3; ride += 1) {
    await tap("Rain on Larch Lane");
    await tap("Ride again");
  }
  await tap("Rain on Larch Lane");
  loadChunk.mockClear();
  await visit();
  await tap("Ride again");
  expect(["Nell Rowan", "Tamsin Rook"]).toContain(shown());
});

test("a long ride goes on with new people, and the same person never comes twice in it", async () => {
  await tap("Rain on Larch Lane");
  await tap("Ride again");
  const met = [shown()];
  for (let card = 0; card < 4; card += 1) {
    await tap("Harbor Song");
    await act(async () => { await jest.advanceTimersByTimeAsync(KNOWN_FOR_REVEAL_MS); });
    met.push(shown());
  }
  expect(new Set(met).size).toBe(5);
  const everyone = { captured: "", people: Object.values(files).flatMap(file => [...file.people]) };
  const history = readKnownForHistory(everyone, 6);
  expect(history.rides).toHaveLength(2);
  expect(currentKnownForDeal(history)?.cardNumber).toBe(5);
});

test("without a connection the game goes on with somebody met before, and new people come when it is back", async () => {
  const met = [shown()];
  await tap("Rain on Larch Lane");
  await tap("Ride again");
  met.push(shown());
  loadChunk.mockRejectedValueOnce(new Error("offline"));
  await tap("Rain on Larch Lane");
  await tap("Ride again");
  expect(shown()).toBe(met[0]);
  expect(host.textContent).not.toContain("Not saved");

  await tap("Rain on Larch Lane");
  await tap("Ride again");
  expect(["Pippa Ash", "Orin Finch"]).toContain(shown());
});
