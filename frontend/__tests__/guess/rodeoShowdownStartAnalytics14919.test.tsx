import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockTrackEvent = jest.fn();

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: (...args: unknown[]) => mockTrackEvent(...args),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({
    href,
    children,
    onClick,
    ...rest
  }: {
    href: string;
    children: React.ReactNode;
    onClick?: React.MouseEventHandler<HTMLAnchorElement>;
  }) => (
    <a href={href} onClick={onClick} {...rest}>
      {children}
    </a>
  ),
}));

import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import StartPage from "@/app/guess/start/StartPageClient";
import { KNOWN_EVENT_NAMES, sanitizeEvent } from "@/lib/analytics/sanitize";
import type { AnalyticsEventName } from "@/lib/analytics/types";
import { RODEO_BANK } from "@/lib/guess/rodeoBank";
import { pacificTodayPackId } from "@/lib/guess/storage";
import { SHOWDOWN_CARDS } from "@/lib/guess/showdown";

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

function findNode(root: DomNode, predicate: (node: DomNode) => boolean): DomNode | undefined {
  return walk(root).find(predicate);
}

function byTestId(root: DomNode, testId: string): DomNode | undefined {
  return findNode(root, (node) => node["data-testid"] === testId);
}

function byId(root: DomNode, id: string): DomNode | undefined {
  return findNode(root, (node) => node.id === id);
}

function reactPropsOf(node: DomNode): Record<string, unknown> {
  const key = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  if (!key) throw new Error("Expected __reactProps$ on rendered DOM node");
  return node[key] as Record<string, unknown>;
}

async function settle(rounds = 3): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

async function tapTestId(container: DomNode, testId: string): Promise<void> {
  const node = byTestId(container, testId);
  expect({ testId, found: node !== undefined }).toEqual({ testId, found: true });
  const props = reactPropsOf(node as DomNode);
  const onClick = props.onClick as (() => void) | undefined;
  expect({ testId, tappable: typeof onClick }).toEqual({ testId, tappable: "function" });
  await act(async () => {
    onClick?.();
  });
  await settle();
}

async function changeNodeValue(node: DomNode | undefined, value: string): Promise<void> {
  expect(node).toBeDefined();
  const props = reactPropsOf(node as DomNode);
  const onChange = props.onChange as ((event: { target: { value: string } }) => void) | undefined;
  expect(typeof onChange).toBe("function");
  await act(async () => {
    onChange?.({ target: { value } });
  });
  await settle(1);
}

function trackedOf(name: AnalyticsEventName): Array<Record<string, unknown>> {
  return mockTrackEvent.mock.calls
    .filter(([ev]) => ev === name)
    .map(([, params]) => (params ?? {}) as Record<string, unknown>);
}

function cardByPrompt(container: DomNode, cardTestId: string) {
  const panel = byTestId(container, cardTestId);
  expect(panel).toBeDefined();
  const h2 = findNode(panel as DomNode, (n) => n.tagName?.toLowerCase() === "h2");
  const prompt = h2?.textContent ?? "";
  const found = RODEO_BANK.find((c) => c.prompt === prompt);
  if (!found) throw new Error(`Card not found for prompt: ${prompt}`);
  return found;
}

describe("#14919 analytics for /guess/start, /guess/rodeo, /guess/showdown", () => {
  let host: DomNode;
  let root: Root | null = null;

  beforeEach(() => {
    mockTrackEvent.mockClear();
    localStorageShim.clear();
    host = minimalDoc.createElement("div");
    minimalDoc.body.appendChild(host);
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

  async function mount(node: React.ReactElement): Promise<void> {
    await act(async () => {
      root = createRoot(host as unknown as Element);
      root.render(node);
    });
    await settle();
  }

  it("registers all 8 guess events in the sanitizer allowlist and preserves every key", () => {
    const samples: Array<[AnalyticsEventName, Record<string, unknown>]> = [
      ["guess_start_door_tap", { door: "today", played_today: false }],
      ["guess_sign_in_gate_shown", { game: "rodeo" }],
      ["guess_sign_in_gate_tap", { game: "showdown", action: "apple" }],
      ["guess_rodeo_card_lock", { topic: "Sports", miss: 5, is_safe: true, run_length: 1 }],
      ["guess_rodeo_run_end", { run_length: 2, cards_played: 3, handicap: 12.3 }],
      ["guess_rodeo_start_over", { cards_played: 4, run_length: 1 }],
      ["guess_showdown_start", { player_count: 3 }],
      ["guess_showdown_finish", { player_count: 3, pure_luck_won: false }],
    ];
    for (const [name, params] of samples) {
      expect(KNOWN_EVENT_NAMES.has(name)).toBe(true);
      const clean = sanitizeEvent(name, params);
      expect(clean).not.toBeNull();
      expect(clean?.name).toBe(name);
      expect(clean?.params).toEqual(params);
    }
  });

  it("fires a typed event for every door on /guess/start (Ruling 819 shows Rodeo and Showdown immediately; Together after today's game)", async () => {
    await mount(<StartPage />);
    await tapTestId(host, "start-today");
    await tapTestId(host, "start-way-rodeo");
    await tapTestId(host, "start-way-showdown");
    expect(trackedOf("guess_start_door_tap")).toEqual([
      { door: "today", played_today: false },
      { door: "rodeo", played_today: false },
      { door: "showdown", played_today: false },
    ]);
    await act(async () => {
      root?.unmount();
    });
    root = null;

    // Once this device has finished today's game, played_today updates and Today's game, together appears.
    const today = pacificTodayPackId();
    localStorageShim.setItem(`bainluck_guess_v1:${today}`, JSON.stringify({ packId: today, phase: "results" }));
    await mount(<StartPage />);
    await tapTestId(host, "start-way-together");

    expect(trackedOf("guess_start_door_tap")).toEqual([
      { door: "today", played_today: false },
      { door: "rodeo", played_today: false },
      { door: "showdown", played_today: false },
      { door: "together", played_today: true },
    ]);
  });

  it("fires Rodeo lock, run-end, and start-over events without leaking anything else", async () => {
    await mount(<RodeoPage />);

    const card1 = cardByPrompt(host, "rodeo-card");
    await changeNodeValue(byTestId(host, "rodeo-slider"), String(card1.answer));
    await tapTestId(host, "rodeo-lock");

    expect(trackedOf("guess_rodeo_card_lock")).toEqual([
      { topic: card1.topic, miss: 0, is_safe: true, run_length: 1 },
    ]);
    expect(trackedOf("guess_rodeo_run_end")).toHaveLength(0);

    await tapTestId(host, "rodeo-next");

    const card2 = cardByPrompt(host, "rodeo-card");
    const farGuess = card2.answer <= 50 ? 99 : 1;
    const miss2 = Math.abs(farGuess - card2.answer);
    await changeNodeValue(byTestId(host, "rodeo-slider"), String(farGuess));
    await tapTestId(host, "rodeo-lock");

    expect(trackedOf("guess_rodeo_card_lock")).toEqual([
      { topic: card1.topic, miss: 0, is_safe: true, run_length: 1 },
      { topic: card2.topic, miss: miss2, is_safe: false, run_length: 1 },
    ]);
    expect(trackedOf("guess_rodeo_run_end")).toEqual([
      {
        run_length: 1,
        cards_played: 2,
        handicap: Math.round((miss2 / 2) * 10) / 10,
      },
    ]);

    await tapTestId(host, "rodeo-start-over");

    expect(trackedOf("guess_rodeo_start_over")).toEqual([
      { cards_played: 2, run_length: 1 },
    ]);
  });

  it("fires Showdown start/finish with player_count and pure_luck_won, never typed names", async () => {
    await mount(<ShowdownPage />);

    const typedSecretOne = "ZetaPlayer";
    const typedSecretTwo = "QuxTyped";
    await changeNodeValue(byId(host, "showdown-name-0"), typedSecretOne);
    await changeNodeValue(byId(host, "showdown-name-1"), typedSecretTwo);

    // Game 1: human wins (player 0 matches every answer -> 0.0 average miss).
    await tapTestId(host, "showdown-start");

    for (let i = 0; i < SHOWDOWN_CARDS; i += 1) {
      const card = cardByPrompt(host, "showdown-card");
      await changeNodeValue(byId(host, "showdown-slider-0"), String(card.answer));
      await changeNodeValue(byId(host, "showdown-slider-1"), String(card.answer <= 50 ? 99 : 1));
      await tapTestId(host, "showdown-show");
      await tapTestId(host, "showdown-next");
    }

    // Game 2: Pure Luck (50%) beats humans pushed to far extremes.
    await tapTestId(host, "showdown-again");

    for (let i = 0; i < SHOWDOWN_CARDS; i += 1) {
      const card = cardByPrompt(host, "showdown-card");
      const far = card.answer <= 50 ? 99 : 1;
      await changeNodeValue(byId(host, "showdown-slider-0"), String(far));
      await changeNodeValue(byId(host, "showdown-slider-1"), String(far));
      await tapTestId(host, "showdown-show");
      await tapTestId(host, "showdown-next");
    }

    expect(trackedOf("guess_showdown_start")).toEqual([
      { player_count: 2 },
      { player_count: 2 },
    ]);
    expect(trackedOf("guess_showdown_finish")).toEqual([
      { player_count: 2, pure_luck_won: false },
      { player_count: 2, pure_luck_won: true },
    ]);

    for (const [evName, rawParams] of mockTrackEvent.mock.calls) {
      const params = (rawParams ?? {}) as Record<string, unknown>;
      const clean = sanitizeEvent(evName as AnalyticsEventName, params);
      expect(clean).not.toBeNull();
      expect(clean?.params).toEqual(params);
      const serialized = JSON.stringify(params);
      expect(serialized).not.toContain(typedSecretOne);
      expect(serialized).not.toContain(typedSecretTwo);
      expect(serialized).not.toContain("Player");
    }
  }, 15_000);
});
