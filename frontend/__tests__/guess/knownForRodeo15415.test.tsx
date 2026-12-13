/** @jest-environment jsdom */
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import KnownForRodeo from "@/app/guess/known-for-rodeo/KnownForRodeo";
import StartPageClient from "@/app/guess/start/StartPageClient";
import {
  advanceKnownForRide,
  answerKnownForCard,
  currentKnownForDeal,
  KNOWN_FOR_REVEAL_MS,
  knownForImageUrl,
  knownForStats,
  startKnownForRide,
  type KnownForDeck,
  type KnownForDeckChunk,
  type KnownForDeckIndex,
  type KnownForHistory,
  type KnownForPerson,
} from "@/lib/guess/knownForRodeo";
import { hasKnownForDeck, loadInitialKnownForDeck } from "@/lib/guess/knownForRodeoDeck";
import { readKnownForHistory, saveKnownForChange } from "@/lib/guess/knownForRodeoStorage";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, prefetch: _prefetch, ...rest }: { href: string; children: React.ReactNode; prefetch?: boolean }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const AT = "2026-12-10T03:00:00.000Z";
const first = () => 0;

function makePerson(id: number, name: string, withImages = false): KnownForPerson {
  return {
    id,
    name,
    portrait: withImages ? `/portrait-${id}.jpg` : "",
    top: "movie/1",
    choices: [
      { id: "movie/1", title: "Harbor Song", year: "2004", poster: withImages ? `/poster-${id}-1.jpg` : "" },
      { id: "tv/2", title: "Rain on Larch Lane", year: "2012", poster: withImages ? `/poster-${id}-2.jpg` : "" },
      { id: "movie/3", title: "Paper Lighthouse", year: "2018", poster: withImages ? `/poster-${id}-3.jpg` : "" },
      { id: "movie/4", title: "A Kite for Winter", year: "2021", poster: withImages ? `/poster-${id}-4.jpg` : "" },
    ],
  };
}

const people = [
  "Mara Quill", "Ellis Vale", "Pippa Ash", "Orin Finch",
  "Nell Rowan", "Tamsin Rook", "Ivo Wren", "Lark Moss",
];
const deck: KnownForDeck = {
  captured: AT,
  people: people.map((name, index) => makePerson(index + 1, name, false)),
};

function finishRide(history: KnownForHistory, points: number, activeDeck: KnownForDeck = deck) {
  let next = startKnownForRide(history, activeDeck, AT, first);
  for (let index = 0; index < points; index++) {
    const deal = currentKnownForDeal(next)!;
    next = answerKnownForCard(next, deal, deal.card.answerId, activeDeck.people.length, AT);
    next = advanceKnownForRide(next, deal, activeDeck, AT, first);
  }
  return answerKnownForCard(next, currentKnownForDeal(next)!, "tv/2", activeDeck.people.length, AT);
}

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  window.localStorage.clear();
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => { root.unmount(); });
  host.remove();
  jest.useRealTimers();
  jest.restoreAllMocks();
});

async function show(ui: ReactNode) {
  await act(async () => { root.render(ui); });
}

async function reloadGame(activeDeck: KnownForDeck = deck) {
  await act(async () => { root.unmount(); });
  root = createRoot(host);
  await show(<KnownForRodeo initialDeck={activeDeck} />);
}

function button(title: string) {
  const found = Array.from(host.querySelectorAll("button")).find(node => node.textContent?.startsWith(title));
  if (!found) throw new Error("Missing button: " + title);
  return found;
}

test("with no deck file present, the Play entrance is absent from the start page", async () => {
  const emptyDir = fs.mkdtempSync(path.join(os.tmpdir(), "known-for-empty-"));
  try {
    expect(hasKnownForDeck(emptyDir)).toBe(false);
    expect(loadInitialKnownForDeck(emptyDir)).toBeNull();
  } finally {
    fs.rmSync(emptyDir, { recursive: true, force: true });
  }

  await show(<StartPageClient />);
  expect(host.querySelector("[data-known-for-menu]")).toBeNull();
  expect(host.querySelector("[data-known-for-entry]")).toBeNull();
});

test("when a deck is present, the Play menu opens on downward pull and has a focusable link", async () => {
  await show(<StartPageClient knownForAvailable />);
  const link = host.querySelector<HTMLAnchorElement>("[data-known-for-entry]")!;
  expect(link.textContent).toBe("Play Known For Rodeo");
  expect(link.getAttribute("href")).toBe("/guess/known-for-rodeo");
  const menu = host.querySelector<HTMLElement>("[data-known-for-menu]")!;
  const open = jest.fn((event: Event) => event.preventDefault());
  link.addEventListener("click", open);

  function fire(type: string, clientX: number, clientY: number) {
    const event = Object.assign(new Event(type, { bubbles: true, cancelable: true }), {
      touches: [{ identifier: 1, clientX, clientY }],
    });
    menu.dispatchEvent(event);
    return event.defaultPrevented;
  }
  function pull(clientX: number, clientY: number) {
    fire("touchstart", 60, 60);
    const handled = fire("touchmove", clientX, clientY);
    fire("touchend", clientX, clientY);
    return handled;
  }

  menu.scrollTop = 100;
  expect(pull(60, 170)).toBe(false);
  menu.scrollTop = 0;
  expect(pull(170, 62)).toBe(false);
  expect(pull(60, 24)).toBe(false);
  expect(pull(60, 85)).toBe(true);
  expect(open).not.toHaveBeenCalled();
  expect(pull(62, 155)).toBe(true);
  expect(open).toHaveBeenCalledTimes(1);
});

test("TMDB URLs ask for w185 portraits and w342 posters sized for 390px and keep text when images are missing", async () => {
  expect(knownForImageUrl("/portrait.jpg", "portrait")).toBe("https://image.tmdb.org/t/p/w185/portrait.jpg");
  expect(knownForImageUrl("/poster.jpg", "poster")).toBe("https://image.tmdb.org/t/p/w342/poster.jpg");
  expect(knownForImageUrl("https://image.tmdb.org/t/p/original/poster.jpg", "poster")).toBe("https://image.tmdb.org/t/p/w342/poster.jpg");
  expect(knownForImageUrl("https://image.tmdb.org/t/p/w500/face.jpg", "portrait")).toBe("https://image.tmdb.org/t/p/w185/face.jpg");
  expect(knownForImageUrl("/known-for-rodeo/frame-001.avif", "poster")).toBeNull();
  expect(knownForImageUrl("https://example.com/poster.jpg", "poster")).toBeNull();

  const imagedDeck: KnownForDeck = {
    captured: AT,
    people: [makePerson(1, "Mara Quill", true)],
  };
  await show(<KnownForRodeo initialDeck={imagedDeck} />);
  const srcs = Array.from(host.querySelectorAll("img"))
    .map(img => img.getAttribute("src"))
    .filter((src): src is string => Boolean(src));
  expect(srcs).toContain("https://image.tmdb.org/t/p/w185/portrait-1.jpg");
  expect(srcs).toContain("https://image.tmdb.org/t/p/w342/poster-1-1.jpg");

  await act(async () => { root.unmount(); });
  root = createRoot(host);
  window.localStorage.clear();
  await show(<KnownForRodeo initialDeck={{ captured: AT, people: [makePerson(2, "Ellis Vale", false)] }} />);
  expect(host.querySelector("#known-for-question")?.textContent).toContain("Ellis Vale");
  expect(host.textContent).toContain("Harbor Song");
  expect(host.textContent).toContain("2004 · Film");
  expect(Array.from(host.querySelectorAll("img")).map(img => img.getAttribute("src"))).not.toEqual(
    expect.arrayContaining([expect.stringContaining("image.tmdb.org")]),
  );
});

test("loads index and chunk 1 only at start, then lazily fetches later chunks one at a time", async () => {
  const chunkDir = fs.mkdtempSync(path.join(os.tmpdir(), "known-for-chunks-"));
  const chunk1: KnownForDeckChunk = { people: [makePerson(1, "Mara Quill")] };
  const chunk2: KnownForDeckChunk = { people: [makePerson(2, "Ellis Vale")] };
  const chunk3: KnownForDeckChunk = { people: [makePerson(3, "Pippa Ash")] };
  const index: KnownForDeckIndex = {
    captured: AT,
    totalPeople: 3,
    chunkSize: 1,
    chunks: [
      { file: "chunk-001.json", count: 1, personIds: [1] },
      { file: "chunk-002.json", count: 1, personIds: [2] },
      { file: "chunk-003.json", count: 1, personIds: [3] },
    ],
  };

  try {
    fs.writeFileSync(path.join(chunkDir, "index.json"), JSON.stringify(index));
    fs.writeFileSync(path.join(chunkDir, "chunk-001.json"), JSON.stringify(chunk1));
    fs.writeFileSync(path.join(chunkDir, "chunk-002.json"), JSON.stringify(chunk2));
    fs.writeFileSync(path.join(chunkDir, "chunk-003.json"), JSON.stringify(chunk3));

    const loaded = loadInitialKnownForDeck(chunkDir)!;
    expect(loaded).not.toBeNull();
    expect(loaded.initialChunkFile).toBe("chunk-001.json");
    expect(loaded.initialDeck.people.map(p => p.name)).toEqual(["Mara Quill"]);

    jest.useFakeTimers({ now: new Date(AT) });
    jest.spyOn(Math, "random").mockImplementation(first);
    const loadChunk = jest.fn(async (file: string) => (file === "chunk-002.json" ? chunk2 : chunk3));

    await show(
      <KnownForRodeo
        initialIndex={loaded.index}
        initialChunkFile={loaded.initialChunkFile}
        initialDeck={loaded.initialDeck}
        loadChunk={loadChunk}
      />,
    );

    expect(loadChunk).not.toHaveBeenCalled();
    expect(host.querySelector("#known-for-question")?.textContent).toContain("Mara Quill");

    await act(async () => { button("Harbor Song").click(); });
    await act(async () => { jest.advanceTimersByTime(KNOWN_FOR_REVEAL_MS); });

    expect(loadChunk).toHaveBeenCalledTimes(1);
    expect(loadChunk).toHaveBeenCalledWith("chunk-002.json");
    expect(host.querySelector("#known-for-question")?.textContent).toContain("Ellis Vale");
  } finally {
    fs.rmSync(chunkDir, { recursive: true, force: true });
  }
});

test("a ride resumes in poster order, reveals a correct pick, and shows Best N without a dash before handicap", async () => {
  jest.useFakeTimers({ now: new Date(AT) });
  jest.spyOn(Math, "random").mockImplementation(first);
  await show(<KnownForRodeo initialDeck={deck} />);
  const question = () => host.querySelector("#known-for-question");
  expect(question()?.textContent).toBe("Which of these is Mara Quill best known for?");
  expect(question()?.querySelector("em")?.textContent).toBe("known");
  expect(host.querySelector("header")?.textContent).toContain("Best 0");
  expect(host.querySelector("header")?.textContent).not.toContain("Handicap");
  expect(host.querySelector("header")?.textContent).not.toMatch(/[—–]/);

  const posterLabels = () => Array.from(host.querySelectorAll("button"), node => node.textContent);
  const order = posterLabels();
  expect(order).toHaveLength(4);
  expect(button("Rain on Larch Lane").textContent).toContain("2012 · TV series");

  await reloadGame();
  expect(question()?.textContent).toContain("Mara Quill");
  expect(posterLabels()).toEqual(order);
  await act(async () => { button("Harbor Song").click(); });
  expect(host.textContent).toContain("Correct! 1 in a row.");
  expect(button("Harbor Song").dataset.result).toBe("answer");
  await act(async () => { jest.advanceTimersByTime(KNOWN_FOR_REVEAL_MS / 2); });
  expect(question()?.textContent).toContain("Mara Quill");

  await reloadGame();
  expect(host.textContent).toContain("Correct! 1 in a row.");
  await act(async () => { jest.advanceTimersByTime(KNOWN_FOR_REVEAL_MS / 2); });
  expect(question()?.textContent).toContain("Ellis Vale");

  const wrong = button("Rain on Larch Lane");
  const attemptedAt = new Date().toISOString();
  await act(async () => {
    wrong.click();
    wrong.click();
  });
  const result = host.querySelector('[aria-label="Ride result"]');
  expect(result?.textContent).toContain("1 correct");
  expect(result?.textContent).toContain("Best 1");
  expect(result?.textContent).not.toContain("Handicap");
  expect(result?.textContent).not.toMatch(/[—–]/);
  expect(button("Harbor Song").textContent).toContain("Answer");
  expect(button("Rain on Larch Lane").textContent).toContain("Your pick");
  const history = readKnownForHistory(deck);
  expect(knownForStats(history)).toEqual({ finished: 1, best: 1, handicap: null });
  expect(history.rides[0].cards[1].answer).toEqual({ pickedId: "tv/2", answerId: "movie/1", at: attemptedAt });

  await reloadGame();
  expect(readKnownForHistory(deck)).toEqual(history);
  await act(async () => { button("Ride again").click(); });
  expect(question()?.textContent).toContain("Pippa Ash");
  expect(readKnownForHistory(deck).rides).toHaveLength(2);
});

test("five finished rides including zero give the ruled handicap and show the best beside it", async () => {
  let history: KnownForHistory = { rides: [] };
  for (const score of [0, 1, 1, 3]) history = finishRide(history, score);
  expect(knownForStats(history)).toEqual({ finished: 4, best: 3, handicap: null });
  await saveKnownForChange(deck, () => finishRide(history, 6));

  await show(<KnownForRodeo initialDeck={deck} />);
  const result = host.querySelector('[aria-label="Ride result"]');
  expect(result?.textContent).toContain("6 correct");
  expect(result?.textContent).toContain("Best 6 · Handicap 3");
  expect(host.querySelector("header")?.textContent).toContain("Best 6 · Handicap 3");
  const rules = host.querySelector("details");
  expect(rules?.textContent).toContain("Line up all your rides from shortest to longest. Your handicap is the one four-fifths of the way up, so only your best ride in five beats it. You get one after five rides.");
  const attribution = "This product uses the TMDB API but is not endorsed or certified by TMDB.";
  for (const place of [rules, host.querySelector("footer")]) {
    expect(place?.textContent).toContain(attribution);
    expect(place?.querySelector("img")?.getAttribute("src")).toBe("/tmdb-blue-short.svg");
  }
});

test("guard: an existing card's answer and four choices never change when the deck grows", async () => {
  jest.spyOn(Math, "random").mockImplementation(first);
  const initialHistory = startKnownForRide({ rides: [] }, deck, AT, first);
  await saveKnownForChange(deck, () => initialHistory);
  const pinnedCard = currentKnownForDeal(initialHistory)!.card;

  const grownDeck: KnownForDeck = {
    captured: AT,
    people: [
      ...deck.people.map(person => ({
        ...person,
        top: "tv/2",
        choices: [
          ...person.choices,
          { id: "movie/5", title: "Moon over the Orchard", year: "2022", poster: "/poster-5.jpg" },
        ],
      })),
      makePerson(99, "Bramwell Cove", true),
    ],
  };

  await show(<KnownForRodeo initialDeck={grownDeck} />);
  const shownButtons = Array.from(host.querySelectorAll("button.choice, [aria-labelledby='known-for-question'] button"));
  expect(shownButtons).toHaveLength(4);
  expect(shownButtons.map(b => b.querySelector("strong")?.textContent)).not.toContain("Moon over the Orchard");

  await act(async () => { button("Harbor Song").click(); });
  expect(host.textContent).toContain("Correct! 1 in a row.");
  const savedCard = readKnownForHistory(grownDeck, grownDeck.people.length).rides[0].cards[0];
  expect(savedCard.personId).toBe(pinnedCard.personId);
  expect(savedCard.choiceIds).toEqual(pinnedCard.choiceIds);
  expect(savedCard.answerId).toBe(pinnedCard.answerId);
});

test("guard: no poster or portrait file is stored under frontend/public", () => {
  const publicDir = path.join(__dirname, "..", "..", "public");
  expect(fs.existsSync(path.join(publicDir, "known-for-rodeo"))).toBe(false);

  const collected: string[] = [];
  function walk(dir: string) {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) walk(full);
      else collected.push(path.relative(publicDir, full));
    }
  }
  walk(publicDir);

  const imageExts = /\.(avif|webp|png|jpe?g)$/i;
  const suspicious = collected.filter(rel =>
    (imageExts.test(rel) && /poster|portrait|known[-_]for|headshot/i.test(rel)) ||
    /^known[-_]for/i.test(rel),
  );
  expect(suspicious).toEqual([]);
});
