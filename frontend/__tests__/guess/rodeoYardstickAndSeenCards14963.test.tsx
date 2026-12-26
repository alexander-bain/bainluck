// /guess/rodeo and /guess/showdown — A YARDSTICK FOR THE HANDICAP (#14963) AND
// NO CARD TWICE ACROSS THE TWO GAMES (#14964).
//
// Two first-time sessions on Sun Dec 6 found both:
//   • A player with a handicap of 16.7 said they could not tell whether that
//     was good. The Rodeo set it beside nothing. The other two games set a
//     player beside Pure Luck; now the Rodeo does too, on the same cards.
//   • Showdown dealt a card the Rodeo had dealt the same person minutes
//     earlier. Showdown kept its seen cards only while its page was open and
//     never read the Rodeo's plays.
//
// The pages are mounted for real, because both faults lived between a page and
// what the device remembers, where no pure function could show them.

import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import {
  handicap,
  HANDICAP_CARDS,
  luckGuessFor,
  luckHandicap,
  oneDecimal,
  resumeRodeo,
  type RodeoPlay,
  yardstickLine,
} from "@/lib/guess/rodeo";
import { RODEO_BANK } from "@/lib/guess/rodeoBank";
import { loadRodeo, loadShowdownSeen, saveRodeo, saveShowdownSeen, SHOWDOWN_KEPT_SEEN } from "@/lib/guess/rodeoStorage";
import { SHOWDOWN_CARDS } from "@/lib/guess/showdown";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

type DomNode = {
  tagName?: string;
  textContent: string;
  childNodes: DomNode[];
  parentNode?: { removeChild?: (node: DomNode) => void } | null;
  [extra: string]: unknown;
};

type MinimalDocument = {
  createElement: (tag: string) => DomNode;
  body: { appendChild: (node: DomNode) => void };
};

const minimalDoc = minimalDom.document as unknown as MinimalDocument;

const store = new Map<string, string>();
const localStorageShim = {
  getItem: (k: string) => (store.has(k) ? (store.get(k) as string) : null),
  setItem: (k: string, v: string) => {
    store.set(k, String(v));
  },
  removeItem: (k: string) => {
    store.delete(k);
  },
  clear: () => {
    store.clear();
  },
};

const win = (globalThis as unknown as { window?: Record<string, unknown> }).window ?? {};
Object.assign(win, { localStorage: localStorageShim, scrollTo: jest.fn() });
(globalThis as unknown as { window: Record<string, unknown> }).window = win;
(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function walk(node: DomNode): DomNode[] {
  return [node, ...node.childNodes.flatMap((child) => walk(child))];
}

function byTestId(container: DomNode, testId: string): DomNode | undefined {
  return walk(container).find((node) => node["data-testid"] === testId);
}

async function settle(rounds = 3): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

async function tap(container: DomNode, testId: string): Promise<void> {
  const node = byTestId(container, testId);
  expect({ testId, found: node !== undefined }).toEqual({ testId, found: true });
  const propsKey = Object.keys(node as DomNode).find((k) => k.startsWith("__reactProps$"));
  const onClick = propsKey ? ((node as DomNode)[propsKey] as { onClick?: () => void }).onClick : undefined;
  expect({ testId, tappable: typeof onClick }).toEqual({ testId, tappable: "function" });
  await act(async () => {
    onClick?.();
  });
  await settle();
}

function play(answer: number, guess: number, cardId = `card-${answer}-${guess}`): RodeoPlay {
  return { cardId, topic: "Sports", answer, guess };
}

describe("the yardstick: Pure Luck's miss on the same cards (#14963)", () => {
  it("there is nothing to say before the first card", () => {
    expect(luckHandicap([])).toBeNull();
    expect(yardstickLine([])).toBeNull();
  });

  it("Pure Luck's miss is read from its own pick on the same cards the handicap reads", () => {
    const plays = [play(20, 30), play(90, 70), play(50, 45)];
    const luck = plays.map((p) => Math.abs(luckGuessFor(p.cardId) - p.answer));
    // Mine: 10, 20, 5.
    expect(handicap(plays)).toBeCloseTo(35 / 3, 10);
    expect(luckHandicap(plays)).toBeCloseTo((luck[0] + luck[1] + luck[2]) / 3, 10);
  });

  it("only the last cards the handicap reads are counted, for both numbers", () => {
    const old = Array.from({ length: 7 }, (_, i) => play(99, 1, `old-${i}`));
    const recent = Array.from({ length: HANDICAP_CARDS }, (_, i) => {
      const pick = luckGuessFor(`recent-${i}`);
      const answer = pick > 50 ? pick - 10 : pick + 10;
      return play(answer, answer, `recent-${i}`);
    });
    expect(handicap([...old, ...recent])).toBe(0);
    expect(luckHandicap([...old, ...recent])).toBe(10);
  });

  // Both sides of a card, given how far off each player should be on it.
  function cardMissedBy(cardId: string, luckMiss: number, myMiss: number): RodeoPlay {
    const pick = luckGuessFor(cardId);
    const answer = pick > 50 ? pick - luckMiss : pick + luckMiss;
    return play(answer, answer > 50 ? answer - myMiss : answer + myMiss, cardId);
  }

  it("one card: says 'the same card', with no 'on average'", () => {
    expect(yardstickLine([cardMissedBy("made-up-a", 30, 10)])).toBe(
      "Pure Luck, picking at random, missed the same card by 30.0. You are ahead by 20.0.",
    );
  });

  it("many cards, ahead: the gap is the difference of the two numbers as printed", () => {
    // 30, 40, 0 against 10, 20, 5: 23.333 against 11.667 prints 23.3 and 11.7.
    expect(
      yardstickLine([cardMissedBy("made-up-a", 30, 10), cardMissedBy("made-up-b", 40, 20), cardMissedBy("made-up-c", 0, 5)]),
    ).toBe("Pure Luck, picking at random, missed the same cards by 23.3 on average. You are ahead by 11.6.");
  });

  it("behind: said as plainly as ahead", () => {
    expect(yardstickLine([cardMissedBy("made-up-a", 5, 35), cardMissedBy("made-up-b", 5, 45)])).toBe(
      "Pure Luck, picking at random, missed the same cards by 5.0 on average. You are behind by 35.0.",
    );
  });

  it("level: when the two print the same number, the words say level and never 'ahead by 0.0'", () => {
    const line = yardstickLine([cardMissedBy("made-up-a", 10, 10), cardMissedBy("made-up-b", 20, 20)]);
    expect(line).toBe("Pure Luck, picking at random, missed the same cards by 15.0 on average. You are level.");
    expect(line).not.toMatch(/by 0\.0/);
  });

  it("the sentence never carries a word the game does not use", () => {
    const line = yardstickLine([play(20, 30), play(90, 70)]) ?? "";
    expect(line).not.toMatch(/\bbet|odds|price|—|null|NaN/i);
  });
});

describe("the Rodeo page prints the yardstick once there is a card behind it", () => {
  let host: DomNode;
  let root: Root | null = null;

  beforeEach(async () => {
    localStorageShim.clear();
    host = minimalDoc.createElement("div");
    minimalDoc.body.appendChild(host);
    await act(async () => {
      root = createRoot(host as unknown as Element);
      root.render(<RodeoPage />);
    });
    await settle();
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.parentNode?.removeChild?.(host);
  });

  it("no card played: no yardstick, and nothing unreadable in its place", () => {
    expect(byTestId(host, "rodeo-yardstick")).toBeUndefined();
    expect(host.textContent).not.toMatch(/null|undefined|NaN/);
  });

  it("one card locked: the handicap card names Pure Luck's miss on that card and who is ahead", async () => {
    await tap(host, "rodeo-lock");
    const line = byTestId(host, "rodeo-yardstick")?.textContent ?? "";
    expect(line).toMatch(/^Pure Luck, picking at random, missed the same card by \d+\.\d\. You are (ahead by \d+\.\d|behind by \d+\.\d|level)\.$/);
    const [locked] = loadRodeo().plays;
    expect(line).toContain(`missed the same card by ${oneDecimal(Math.abs(luckGuessFor(locked.cardId) - locked.answer))}.`);
  });

  it("starting over takes the yardstick away with the handicap", async () => {
    await tap(host, "rodeo-lock");
    await tap(host, "rodeo-start-over");
    expect(byTestId(host, "rodeo-yardstick")).toBeUndefined();
  });
});

describe("a card played in one game is not dealt by the other while new ones remain (#14964)", () => {
  const ids = RODEO_BANK.map((c) => c.id);

  it("the bank is large enough for the test to mean something", () => {
    expect(ids.length).toBeGreaterThanOrEqual(3 * SHOWDOWN_CARDS);
  });

  it("the Rodeo's order puts cards Showdown has dealt behind the ones nobody has seen here", () => {
    const bank = ["a", "b", "c", "d", "e", "f"];
    const resumed = resumeRodeo([{ cardId: "a", topic: "Sports", answer: 50, guess: 50 }], 0, bank, () => 0.42, ["b", "c"]);
    const firstThree = resumed.order.slice(0, 3).map((i) => bank[i]);
    expect([...firstThree].sort()).toEqual(["d", "e", "f"]);
    expect(resumed.order.slice(3).map((i) => bank[i]).sort()).toEqual(["a", "b", "c"]);
  });

  it("what Showdown has dealt is kept on the device, ids only, and bad data is read as nothing", () => {
    localStorageShim.clear();
    expect(loadShowdownSeen()).toEqual([]);
    saveShowdownSeen(["x", "y"]);
    expect(loadShowdownSeen()).toEqual(["x", "y"]);
    store.set("bainluck:guess:showdown-seen:v1", "{not json");
    expect(loadShowdownSeen()).toEqual([]);
    store.set("bainluck:guess:showdown-seen:v1", JSON.stringify(["ok", 7, null, { id: "no" }]));
    expect(loadShowdownSeen()).toEqual(["ok"]);
    saveShowdownSeen(Array.from({ length: SHOWDOWN_KEPT_SEEN + 5 }, (_, i) => `id-${i}`));
    expect(loadShowdownSeen()).toHaveLength(SHOWDOWN_KEPT_SEEN);
    expect(loadShowdownSeen()[0]).toBe("id-5");
  });

  describe("Showdown after the Rodeo", () => {
    let host: DomNode;
    let root: Root | null = null;
    const playedInRodeo = ids.slice(0, ids.length - 2 * SHOWDOWN_CARDS);

    beforeEach(async () => {
      localStorageShim.clear();
      saveRodeo({
        plays: playedInRodeo.map((cardId) => {
          const card = RODEO_BANK.find((c) => c.id === cardId)!;
          return { cardId, topic: card.topic, answer: card.answer, guess: 50 };
        }),
        best: 3,
      });
      host = minimalDoc.createElement("div");
      minimalDoc.body.appendChild(host);
      await act(async () => {
        root = createRoot(host as unknown as Element);
        root.render(<ShowdownPage />);
      });
      await settle();
    });

    afterEach(async () => {
      if (root) {
        await act(async () => {
          root?.unmount();
        });
        root = null;
      }
      host.parentNode?.removeChild?.(host);
    });

    it("counts a Showdown card as seen when it reaches the screen", async () => {
      await tap(host, "showdown-start");
      const shown: string[] = [];
      for (let i = 0; i < SHOWDOWN_CARDS; i += 1) {
        const text = byTestId(host, "showdown-card")!.textContent;
        const current = RODEO_BANK.find((card) => text.includes(card.prompt))!;
        shown.push(current.id);
        expect(playedInRodeo).not.toContain(current.id);
        expect(loadShowdownSeen().filter((id) => !playedInRodeo.includes(id))).toEqual(shown);
        await tap(host, "showdown-show");
        await tap(host, "showdown-next");
      }
      expect(new Set(shown).size).toBe(SHOWDOWN_CARDS);
    });
  });

  describe("the Rodeo after Showdown", () => {
    let host: DomNode;
    let root: Root | null = null;
    const leftUnseen = ids.slice(-3);

    beforeEach(async () => {
      localStorageShim.clear();
      saveShowdownSeen(ids.slice(0, ids.length - 3));
      host = minimalDoc.createElement("div");
      minimalDoc.body.appendChild(host);
      await act(async () => {
        root = createRoot(host as unknown as Element);
        root.render(<RodeoPage />);
      });
      await settle();
    });

    afterEach(async () => {
      if (root) {
        await act(async () => {
          root?.unmount();
        });
        root = null;
      }
      host.parentNode?.removeChild?.(host);
    });

    it("the first card is one of the three Showdown has not dealt on this device", () => {
      const shown = byTestId(host, "rodeo-card")?.textContent ?? "";
      const unseenPrompts = RODEO_BANK.filter((c) => leftUnseen.includes(c.id)).map((c) => c.prompt);
      expect(unseenPrompts.some((prompt) => shown.includes(prompt))).toBe(true);
    });
  });
});
