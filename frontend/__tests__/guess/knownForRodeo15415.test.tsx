/** @jest-environment jsdom */
import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import KnownForRodeo from "@/app/guess/known-for-rodeo/KnownForRodeo";
import KnownForRodeoEntrance from "@/app/guess/start/KnownForRodeoEntrance";
import {
  advanceKnownForRide,
  answerKnownForCard,
  currentKnownForDeal,
  KNOWN_FOR_REVEAL_MS,
  knownForStats,
  startKnownForRide,
  type KnownForDeck,
  type KnownForHistory,
} from "@/lib/guess/knownForRodeo";
import { readKnownForHistory, saveKnownForChange } from "@/lib/guess/knownForRodeoStorage";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const AT = "2026-12-10T03:00:00.000Z";
const first = () => 0;
const people = [
  "Mara Quill", "Ellis Vale", "Pippa Ash", "Orin Finch",
  "Nell Rowan", "Tamsin Rook", "Ivo Wren", "Lark Moss",
];
const deck: KnownForDeck = {
  captured: AT,
  people: people.map((name, index) => ({
    id: index + 1,
    name,
    portrait: "",
    top: "movie/1",
    choices: [
      { id: "movie/1", title: "Harbor Song", year: "2004", poster: "" },
      { id: "tv/2", title: "Rain on Larch Lane", year: "2012", poster: "" },
      { id: "movie/3", title: "Paper Lighthouse", year: "2018", poster: "" },
      { id: "movie/4", title: "A Kite for Winter", year: "2021", poster: "" },
    ],
  })),
};

function finishRide(history: KnownForHistory, points: number) {
  let next = startKnownForRide(history, deck, AT, first);
  for (let index = 0; index < points; index++) {
    const deal = currentKnownForDeal(next)!;
    next = answerKnownForCard(next, deal, deal.card.answerId, deck.people.length, AT);
    next = advanceKnownForRide(next, deal, deck, AT, first);
  }
  return answerKnownForCard(next, currentKnownForDeal(next)!, "tv/2", deck.people.length, AT);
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

async function reloadGame() {
  await act(async () => { root.unmount(); });
  root = createRoot(host);
  await show(<KnownForRodeo deck={deck} />);
}

function button(title: string) {
  const found = Array.from(host.querySelectorAll("button")).find(node => node.textContent?.startsWith(title));
  if (!found) throw new Error("Missing button: " + title);
  return found;
}

test("the Play menu opens after a pull from its top and has a named keyboard link", async () => {
  await show(<KnownForRodeoEntrance><p>More ways to play</p></KnownForRodeoEntrance>);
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

test("a ride resumes in poster order, reveals a correct pick, and saves a double-tapped miss once", async () => {
  jest.useFakeTimers({ now: new Date(AT) });
  jest.spyOn(Math, "random").mockImplementation(first);
  await show(<KnownForRodeo deck={deck} />);
  const question = () => host.querySelector("#known-for-question");
  expect(question()?.textContent).toBe("Which of these is Mara Quill best known for?");
  expect(question()?.querySelector("em")?.textContent).toBe("known");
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
  expect(result?.textContent).toContain("Best 1 · Handicap —");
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

  await show(<KnownForRodeo deck={deck} />);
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

test("unseen people come first, then returning people get unused alternatives when available", () => {
  const smallDeck = {
    ...deck,
    people: deck.people.slice(0, 3).map(person => ({
      ...person,
      choices: [...person.choices, { id: "movie/5", title: "Moon over the Orchard", year: "2022", poster: "" }],
    })),
  };
  let history: KnownForHistory = { rides: [] };
  for (let i = 0; i < 3; i++) {
    history = startKnownForRide(history, smallDeck, AT, first);
    const deal = currentKnownForDeal(history)!;
    expect(deal.card.personId).toBe(smallDeck.people[i].id);
    const miss = deal.card.choiceIds.find(id => id !== deal.card.answerId)!;
    history = answerKnownForCard(history, deal, miss, smallDeck.people.length, AT);
  }
  const next = currentKnownForDeal(startKnownForRide(history, smallDeck, AT, first))!.card;
  expect(next.personId).toBe(history.rides[0].cards[0].personId);
  expect(next.choiceIds.some(id => !history.rides[0].cards[0].choiceIds.includes(id))).toBe(true);
});

test("a changed top title cannot replace the answer that was pinned when the card was dealt", async () => {
  await saveKnownForChange(deck, history => startKnownForRide(history, deck, AT, first));
  const refreshedDeck = {
    ...deck,
    people: deck.people.map(person => ({ ...person, top: "tv/2" })),
  };
  await show(<KnownForRodeo deck={refreshedDeck} />);
  await act(async () => { button("Harbor Song").click(); });
  expect(host.textContent).toContain("Correct! 1 in a row.");
  expect(readKnownForHistory(refreshedDeck).rides[0].cards[0].answer).toEqual({
    pickedId: "movie/1", answerId: "movie/1", at: expect.any(String),
  });
});
