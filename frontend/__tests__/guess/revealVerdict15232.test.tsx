import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import type { GamePack } from "@/lib/guess/types";

type DomNode = {
  tagName?: string;
  textContent: string;
  childNodes: DomNode[];
  [extra: string]: unknown;
};

const win = (globalThis as unknown as { window: Record<string, unknown> }).window ?? {};
const doc = minimalDom.document as unknown as {
  createElement: (tag: string) => DomNode;
};

const localStore = new Map<string, string>();
const localStorageShim = {
  getItem: (k: string) => localStore.get(k) ?? null,
  setItem: (k: string, v: string) => {
    localStore.set(k, v);
  },
  removeItem: (k: string) => {
    localStore.delete(k);
  },
  clear: () => {
    localStore.clear();
  },
  key: (i: number) => Array.from(localStore.keys())[i] ?? null,
  get length() {
    return localStore.size;
  },
};
Object.assign(win, {
  localStorage: localStorageShim,
  location: { href: "https://bainluck.com/guess", pathname: "/guess", search: "", hash: "" },
  history: { replaceState: jest.fn(), pushState: jest.fn() },
  scrollTo: jest.fn(),
  addEventListener: jest.fn(),
  removeEventListener: jest.fn(),
  dispatchEvent: jest.fn(),
});
(globalThis as unknown as { window: Record<string, unknown>; localStorage: unknown }).window = win;
(globalThis as unknown as { localStorage: unknown }).localStorage = localStorageShim;

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
}));

jest.mock("@/hooks", () => ({
  __esModule: true,
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
}));

jest.mock("@/lib/funnelCount", () => ({
  __esModule: true,
  recordFunnelStep: () => undefined,
  checkAndRecordFunnelReturn: () => undefined,
  recordReminderPlayed: () => false,
}));

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => ({
    user: null,
    isAuthenticated: false,
    isLoading: false,
    isAuthAvailable: false,
    authError: null,
    signInWithGoogle: jest.fn(),
    signInWithApple: jest.fn(),
  }),
}));

import ChanceGame from "@/app/guess/ChanceGame";

const SAMPLE_PACK: GamePack = {
  id: "daily-15232-test",
  code: "t2",
  asOf: "Afternoon edition",
  perRound: 2,
  steps: [{ name: "Warm-up", how: "Call 249 test set." }],
  topics: ["Hockey"],
  cards: [
    {
      id: "c-row-harbor",
      kind: "versus",
      flavor: "versus",
      ours: true,
      topic: "Hockey",
      emoji: "🏒",
      prompt: "Which team is more likely to win the 2027 cup?",
      short: "2027 cup favorite",
      context: "The Harbor Gulls enter 2027 with the stronger core.",
      options: [
        { label: "Harbor Gulls win the 2027 cup", short: "Gulls", emoji: "🕊️", percent: 62 },
        { label: "Bay Foxes win the 2027 cup", short: "Foxes", emoji: "🦊", percent: 38 },
      ],
    },
    {
      id: "c-slider-harbor",
      kind: "chance",
      flavor: "straight",
      ours: false,
      topic: "Hockey",
      emoji: "🏒",
      prompt: "Chance the Harbor Gulls win the 2027 cup",
      short: "Harbor Gulls 2027 cup",
      context: "The Harbor Gulls enter 2027 with the stronger core.",
      extras: [],
      answer: 62,
      roastHigh: "Too high.",
      roastLow: "Too low.",
    },
  ],
};

function walk(node: DomNode): DomNode[] {
  return [node, ...node.childNodes.flatMap((child) => walk(child))];
}

function getProps(node: DomNode): Record<string, unknown> {
  const key = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  return key ? ((node[key] as Record<string, unknown>) ?? {}) : {};
}

function findByTestId(root: DomNode, testId: string): DomNode | undefined {
  return walk(root).find((node) => getProps(node)["data-testid"] === testId);
}

function invokeClick(node: DomNode): void {
  const onClick = getProps(node).onClick as (() => unknown) | undefined;
  if (!onClick) throw new Error("Expected onClick handler");
  onClick();
}

function srOnlyText(node: DomNode): string | undefined {
  return walk(node).find((child) => String(getProps(child).className ?? "") === "sr-only")?.textContent;
}

describe("#15232 Call 249 reveal verdict first", () => {
  let container: DomNode | null = null;
  let root: Root | null = null;

  beforeEach(() => {
    localStore.clear();
    win.location = { href: "https://bainluck.com/guess", pathname: "/guess", search: "", hash: "" };
    container = doc.createElement("div");
    root = createRoot(container as unknown as Element);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root!.unmount();
      });
    }
    container = null;
    root = null;
  });

  async function renderAndEnterFirstCard(pack: GamePack = SAMPLE_PACK) {
    await act(async () => {
      root!.render(<ChanceGame pack={pack} />);
    });
    const startBtn = findByTestId(container!, "start-button");
    if (startBtn) {
      await act(async () => {
        invokeClick(startBtn);
      });
    }
    const betNo = findByTestId(container!, "bet-check-no");
    if (betNo) {
      await act(async () => {
        invokeClick(betNo);
      });
    }
  }

  it("shows green check verdict first on right row result, marks right row and You chip, and omits Your pick sentence", async () => {
    await renderAndEnterFirstCard();

    await act(async () => {
      invokeClick(findByTestId(container!, "tap-0")!);
    });
    await act(async () => {
      invokeClick(findByTestId(container!, "lock-button")!);
    });

    const reveal = findByTestId(container!, "reveal")!;
    expect(reveal).toBeDefined();
    expect(reveal.textContent).not.toMatch(/Your pick/i);

    const verdict = findByTestId(reveal, "reveal-verdict")!;
    expect(getProps(verdict)["data-outcome"]).toBe("right");
    expect(String(getProps(verdict).className ?? "")).toContain("text-2xl");

    // Verdict bar is the first child inside reveal, ahead of the prompt heading.
    expect(getProps(reveal.childNodes[0])["data-testid"]).toBe("reveal-verdict");

    const mark = findByTestId(verdict, "verdict-mark")!;
    expect(String(getProps(mark).className ?? "")).toContain("rounded-full");
    expect(String(getProps(mark).className ?? "")).toContain("bg-accent-brand");

    const pts = findByTestId(verdict, "reveal-verdict-points")!;
    expect(pts.textContent).toBe("+10");
    expect(String(getProps(pts).className ?? "")).toContain("text-kit-accent");

    const choices = findByTestId(reveal, "choices")!;
    const rightRow = choices.childNodes.find((n) => getProps(n)["data-right"] === "yes")!;
    expect(String(getProps(rightRow).className ?? "")).toContain("border-text-primary");
    expect(String(getProps(findByTestId(rightRow, "right-row-mark")!).className ?? "")).toContain("bg-accent-brand");
    expect(rightRow.textContent).toContain("You");
  });

  it("shows red cross verdict in ordinary ink on missed row result and tapped row keeps You chip", async () => {
    await renderAndEnterFirstCard();

    await act(async () => {
      invokeClick(findByTestId(container!, "tap-1")!);
    });
    await act(async () => {
      invokeClick(findByTestId(container!, "lock-button")!);
    });

    const reveal = findByTestId(container!, "reveal")!;
    expect(reveal.textContent).not.toMatch(/Your pick/i);

    const verdict = findByTestId(reveal, "reveal-verdict")!;
    expect(getProps(verdict)["data-outcome"]).toBe("wrong");
    const mark = findByTestId(verdict, "verdict-mark")!;
    expect(String(getProps(mark).className ?? "")).toContain("bg-accent-danger");

    const pts = findByTestId(verdict, "reveal-verdict-points")!;
    expect(pts.textContent).toBe("+0");
    expect(String(getProps(pts).className ?? "")).toContain("text-text-primary");

    const choices = findByTestId(reveal, "choices")!;
    const tappedRow = choices.childNodes[1];
    expect(tappedRow.textContent).toContain("You");
    expect(findByTestId(tappedRow, "right-row-mark")).toBeUndefined();
  });

  it("shows green check on right slider result and red cross on missed slider result", async () => {
    await renderAndEnterFirstCard();

    // Advance card 1 (row) to reach card 2 (slider).
    await act(async () => {
      invokeClick(findByTestId(container!, "tap-0")!);
    });
    await act(async () => {
      invokeClick(findByTestId(container!, "lock-button")!);
    });
    await act(async () => {
      invokeClick(findByTestId(container!, "next-button")!);
    });

    // Set slider to 62 (exact answer => right).
    const slider = findByTestId(container!, "guess-number-slider")!;
    const onChange = getProps(slider).onChange as (e: { target: { value: string } }) => void;
    await act(async () => {
      onChange({ target: { value: "62" } });
    });
    await act(async () => {
      invokeClick(findByTestId(container!, "lock-button")!);
    });

    const rightReveal = findByTestId(container!, "reveal")!;
    const rightVerdict = findByTestId(rightReveal, "reveal-verdict")!;
    expect(getProps(rightVerdict)["data-outcome"]).toBe("right");
    expect(String(getProps(findByTestId(rightVerdict, "verdict-mark")!).className ?? "")).toContain("bg-accent-brand");
    expect(findByTestId(rightVerdict, "reveal-verdict-miss")).toBeUndefined();
    expect(rightVerdict.textContent).not.toContain("Dead on");
    expect(String(getProps(findByTestId(rightVerdict, "reveal-verdict-points")!).className ?? "")).toContain("text-kit-accent");
    expect(srOnlyText(rightVerdict)).toBe("Right, +20 points");

    // Slider wrong-points-away case (guess 58 vs answer 62 => 4 points away, +16, right outcome).
    localStore.clear();
    await act(async () => {
      root!.unmount();
    });
    container = doc.createElement("div");
    root = createRoot(container as unknown as Element);
    await renderAndEnterFirstCard();

    await act(async () => {
      invokeClick(findByTestId(container!, "tap-0")!);
    });
    await act(async () => {
      invokeClick(findByTestId(container!, "lock-button")!);
    });
    await act(async () => {
      invokeClick(findByTestId(container!, "next-button")!);
    });

    const sliderAway = findByTestId(container!, "guess-number-slider")!;
    const onChangeAway = getProps(sliderAway).onChange as (e: { target: { value: string } }) => void;
    await act(async () => {
      onChangeAway({ target: { value: "58" } });
    });
    await act(async () => {
      invokeClick(findByTestId(container!, "lock-button")!);
    });
    const awayReveal = findByTestId(container!, "reveal")!;
    const awayVerdict = findByTestId(awayReveal, "reveal-verdict")!;
    expect(findByTestId(awayVerdict, "reveal-verdict-miss")?.textContent).toBe("4 points away.");
    expect(findByTestId(awayVerdict, "reveal-verdict-points")?.textContent).toBe("+16");
    expect(String(getProps(findByTestId(awayVerdict, "reveal-verdict-miss")!).className ?? "")).toContain("text-kit-accent");
    expect(srOnlyText(awayVerdict)).toBe("Right, 4 points away. +16 points");

    // Re-render fresh game for slider wrong case (guess 10 vs answer 62 => 52 points away, 0 pts => wrong).
    localStore.clear();
    await act(async () => {
      root!.unmount();
    });
    container = doc.createElement("div");
    root = createRoot(container as unknown as Element);
    await renderAndEnterFirstCard();

    await act(async () => {
      invokeClick(findByTestId(container!, "tap-0")!);
    });
    await act(async () => {
      invokeClick(findByTestId(container!, "lock-button")!);
    });
    await act(async () => {
      invokeClick(findByTestId(container!, "next-button")!);
    });

    const slider2 = findByTestId(container!, "guess-number-slider")!;
    const onChange2 = getProps(slider2).onChange as (e: { target: { value: string } }) => void;
    await act(async () => {
      onChange2({ target: { value: "10" } });
    });
    await act(async () => {
      invokeClick(findByTestId(container!, "lock-button")!);
    });

    const wrongReveal = findByTestId(container!, "reveal")!;
    const wrongVerdict = findByTestId(wrongReveal, "reveal-verdict")!;
    expect(getProps(wrongVerdict)["data-outcome"]).toBe("wrong");
    expect(String(getProps(findByTestId(wrongVerdict, "verdict-mark")!).className ?? "")).toContain("bg-accent-danger");
    expect(findByTestId(wrongVerdict, "reveal-verdict-miss")?.textContent).toBe("52 points away.");
    expect(String(getProps(findByTestId(wrongVerdict, "reveal-verdict-miss")!).className ?? "")).toContain("text-text-primary");
    expect(String(getProps(findByTestId(wrongVerdict, "reveal-verdict-points")!).className ?? "")).toContain("text-text-primary");
    expect(srOnlyText(wrongVerdict)).toBe("Missed, 52 points away. +0 points");
  });

  it("shows '1 point away.' on chance cards and omits 'points away' on count (step > 1) and duo cards", async () => {
    const SLIDER_KINDS_PACK: GamePack = {
      id: "daily-15232-kinds-test",
      code: "t3",
      asOf: "Afternoon edition",
      perRound: 3,
      steps: [{ name: "Step 1", how: "Check numeric kinds." }],
      topics: ["Hockey"],
      cards: [
        {
          id: "c-chance-1pt",
          kind: "chance",
          flavor: "straight",
          ours: false,
          topic: "Hockey",
          emoji: "🏒",
          prompt: "Chance Harbor Gulls win",
          short: "Harbor Gulls win",
          context: "Context.",
          extras: [],
          answer: 62,
        },
        {
          id: "c-count-step5",
          kind: "count",
          flavor: "count",
          ours: true,
          topic: "Hockey",
          emoji: "🏒",
          prompt: "How many teams clear 50%?",
          short: "Teams over 50%",
          context: "Context.",
          answer: 6,
          max: 12,
          step: 5,
          noun: "teams",
        },
        {
          id: "c-duo-avg",
          kind: "duo",
          flavor: "duo",
          ours: true,
          topic: "Hockey",
          emoji: "🏒",
          prompt: "Both playoff chances?",
          short: "Both chances",
          context: "Context.",
          parts: [
            { label: "Harbor Gulls", short: "Gulls", emoji: "🕊️", answer: 60 },
            { label: "Bay Foxes", short: "Foxes", emoji: "🦊", answer: 40 },
          ],
          roastFar: "Far off.",
        },
      ],
    };

    await renderAndEnterFirstCard(SLIDER_KINDS_PACK);
    const chanceSlider = findByTestId(container!, "guess-number-slider")!;
    await act(async () => {
      (getProps(chanceSlider).onChange as (e: { target: { value: string } }) => void)({ target: { value: "61" } });
    });
    await act(async () => {
      invokeClick(findByTestId(container!, "lock-button")!);
    });
    const chanceVerdict = findByTestId(findByTestId(container!, "reveal")!, "reveal-verdict")!;
    expect(findByTestId(chanceVerdict, "reveal-verdict-miss")?.textContent).toBe("1 point away.");
    expect(findByTestId(chanceVerdict, "reveal-verdict-points")?.textContent).toBe("+19");
    expect(srOnlyText(chanceVerdict)).toBe("Right, 1 point away. +19 points");

    await act(async () => {
      invokeClick(findByTestId(container!, "next-button")!);
    });
    const countSlider = findByTestId(container!, "guess-number-slider")!;
    await act(async () => {
      (getProps(countSlider).onChange as (e: { target: { value: string } }) => void)({ target: { value: "3" } });
    });
    await act(async () => {
      invokeClick(findByTestId(container!, "lock-button")!);
    });
    const countVerdict = findByTestId(findByTestId(container!, "reveal")!, "reveal-verdict")!;
    expect(findByTestId(countVerdict, "reveal-verdict-miss")).toBeUndefined();
    expect(findByTestId(countVerdict, "reveal-verdict-points")?.textContent).toBe("+5");

    await act(async () => {
      invokeClick(findByTestId(container!, "next-button")!);
    });
    await act(async () => {
      (getProps(findByTestId(container!, "guess-number-1-slider")!).onChange as (e: { target: { value: string } }) => void)({ target: { value: "60" } });
    });
    await act(async () => {
      (getProps(findByTestId(container!, "guess-number-2-slider")!).onChange as (e: { target: { value: string } }) => void)({ target: { value: "30" } });
    });
    await act(async () => {
      invokeClick(findByTestId(container!, "lock-button")!);
    });
    const duoVerdict = findByTestId(findByTestId(container!, "reveal")!, "reveal-verdict")!;
    expect(findByTestId(duoVerdict, "reveal-verdict-miss")).toBeUndefined();
    expect(findByTestId(duoVerdict, "reveal-verdict-points")?.textContent).toBe("+15");
  });
});
