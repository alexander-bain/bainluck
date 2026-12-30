import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { CollectionMemberCard } from "@/components/collections/CollectionMemberCard";
import type { CollectionMember } from "@/lib/collections";
import type { FeedFuturesData } from "@/lib/types";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({
    children,
    href,
    ...props
  }: React.AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

jest.mock("@/components/Analytics", () => ({
  __esModule: true,
  useAnalyticsContext: () => ({ track: jest.fn() }),
}));

type DomNode = {
  nodeType: number;
  tagName?: string;
  id?: string;
  textContent: string;
  childNodes: DomNode[];
  parentNode: DomNode | null;
  style: Record<string, string>;
  appendChild: (child: DomNode) => DomNode;
  removeChild: (child: DomNode) => DomNode;
  focus?: () => void;
  contains?: (target: DomNode | null) => boolean;
  [extra: string]: unknown;
};

class MockHTMLElement {
  static [Symbol.hasInstance](value: unknown): boolean {
    return Boolean(
      value &&
        typeof value === "object" &&
        (value as { nodeType?: number }).nodeType === 1,
    );
  }
}

(globalThis as Record<string, unknown>).HTMLElement = MockHTMLElement;

const doc = minimalDom.document as unknown as DomNode & {
  createElement: (tag: string) => DomNode;
  activeElement: DomNode | null;
};

const rawCreateElement = doc.createElement;
doc.createElement = (tag: string) => {
  const el = rawCreateElement(tag);
  el.focus = () => {
    doc.activeElement = el;
  };
  el.contains = (target: DomNode | null): boolean => {
    let cur = target;
    while (cur) {
      if (cur === el) return true;
      cur = cur.parentNode ?? null;
    }
    return false;
  };
  return el;
};

const bodyNode = minimalDom.body as unknown as DomNode;
bodyNode.focus = () => {
  doc.activeElement = bodyNode;
};

const win = (globalThis as unknown as { window: Record<string, unknown> }).window;
const windowListeners = new Map<string, Set<(event: unknown) => void>>();
win.addEventListener = (type: string, listener: (event: unknown) => void) => {
  let listeners = windowListeners.get(type);
  if (!listeners) {
    listeners = new Set();
    windowListeners.set(type, listeners);
  }
  listeners.add(listener);
};
win.removeEventListener = (
  type: string,
  listener: (event: unknown) => void,
) => {
  windowListeners.get(type)?.delete(listener);
};
win.dispatchEvent = (event: { type: string; [extra: string]: unknown }) => {
  windowListeners.get(event.type)?.forEach((listener) => listener(event));
  return true;
};

function walk(node: DomNode): DomNode[] {
  return [node, ...node.childNodes.flatMap((child) => walk(child))];
}

function findByAttr(
  root: DomNode,
  attr: string,
  value: unknown,
): DomNode | undefined {
  return walk(root).find((node) => node[attr] === value);
}

function classesOf(node: DomNode): string[] {
  return String(node.className ?? node.class ?? "").split(/\s+/);
}

function invokeClick(node: DomNode, eventArg?: Record<string, unknown>): void {
  const propsKey = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  const onClick = propsKey
    ? (node[propsKey] as { onClick?: (e?: unknown) => unknown }).onClick
    : undefined;
  if (!onClick) {
    throw new Error(`Missing React onClick handler on <${node.tagName ?? "?"}>`);
  }
  onClick(eventArg ?? { target: node, currentTarget: node });
}

function makeSettledMember(withSourceMark: boolean): CollectionMember {
  const data: FeedFuturesData & { settled_winner?: string } = {
    id: 109085,
    name: "Kansas Senate Winner",
    sport: "politics",
    sport_name: "Politics",
    llm_sport_category: "politics",
    source: "kalshi",
    source_count: 1,
    market_tier: 1,
    status: "resolved",
    resolution_date: null,
    outcome_count: 2,
    canonical_market_key: "us-senate-ks-2026",
    settled_winner: "Roger Marshall",
    top_outcomes: [
      { id: 1, name: "Roger Marshall", probability: null, rank: 1, movement: null },
      { id: 2, name: "Adam Hamilton", probability: null, rank: 2, movement: null },
    ],
    ...(withSourceMark
      ? {
          source_mark: {
            state: "settled" as const,
            sources: [],
            settled: {
              source: "kalshi",
              result: "Roger Marshall",
              at: "2026-11-04T05:12:00Z",
            },
          },
        }
      : {}),
  };
  return {
    key: "market:109085",
    id: 109085,
    type: "market",
    href: "/futures/109085",
    eventId: null,
    questionIds: [],
    item: {
      type: "futures",
      score: 0,
      reason: "",
      headline: null,
      data,
    },
  };
}

describe("#11920 settled collection card carries quiet info mark and source sheet", () => {
  let host: DomNode;
  let root: Root;

  beforeAll(() => {
    jest.useFakeTimers({ now: new Date("2026-12-02T12:00:00Z") });
  });

  afterAll(() => {
    jest.useRealTimers();
  });

  beforeEach(() => {
    host = doc.createElement("div");
    bodyNode.appendChild(host);
    doc.activeElement = bodyNode;
    root = createRoot(host as unknown as Element);
  });

  afterEach(() => {
    act(() => {
      root.unmount();
    });
    if (host.parentNode) {
      bodyNode.removeChild(host);
    }
    bodyNode.style.overflow = "";
    doc.activeElement = bodyNode;
    windowListeners.clear();
  });

  it("opens source sheet with focus inside, closes on Escape/Close/backdrop returning focus to trigger", () => {
    const member = makeSettledMember(true);
    act(() => {
      root.render(<CollectionMemberCard member={member} presentation="duel" />);
    });

    const trigger = findByAttr(host, "data-testid", "settled-source-mark-trigger");
    expect(trigger).toBeDefined();
    expect(trigger?.["aria-label"]).toBe("Where this result comes from");
    expect(host.textContent).toContain("Settled - Roger Marshall");
    expect(host.textContent).not.toContain("Kalshi");
    expect(host.textContent).not.toContain("Polymarket");
    expect(findByAttr(host, "role", "dialog")).toBeUndefined();

    act(() => {
      trigger?.focus?.();
      expect(doc.activeElement).toBe(trigger);
      invokeClick(trigger!);
    });

    const dialog = findByAttr(host, "role", "dialog");
    expect(dialog).toBeDefined();
    expect(dialog?.["aria-modal"]).toBe("true");
    const labelledBy = dialog?.["aria-labelledby"];
    expect(typeof labelledBy).toBe("string");
    expect(
      walk(dialog!).some((node) => node.id === labelledBy),
    ).toBe(true);
    expect(dialog?.textContent).toContain("Official result");
    expect(dialog?.textContent).toContain("Roger Marshall");
    expect(dialog?.textContent).toContain("Kalshi");
    expect(dialog?.textContent).toContain("Nov 3, 2026, 9:12 PM PT");
    expect(dialog?.textContent).not.toContain("UTC");
    expect(dialog?.contains?.(doc.activeElement)).toBe(true);
    expect(doc.activeElement?.["aria-label"]).toBe("Close");
    expect(bodyNode.style.overflow).toBe("hidden");

    const escapePreventDefault = jest.fn();
    act(() => {
      (
        win.dispatchEvent as (e: {
          type: string;
          key: string;
          preventDefault: () => void;
        }) => boolean
      )({
        type: "keydown",
        key: "Escape",
        preventDefault: escapePreventDefault,
      });
    });

    expect(escapePreventDefault).toHaveBeenCalledTimes(1);

    expect(findByAttr(host, "role", "dialog")).toBeUndefined();
    expect(doc.activeElement).toBe(trigger);
    expect(bodyNode.style.overflow).toBe("");

    act(() => {
      invokeClick(trigger!);
    });
    const reopenDialog = findByAttr(host, "role", "dialog");
    expect(reopenDialog).toBeDefined();
    const closeBtn = findByAttr(reopenDialog!, "aria-label", "Close");
    expect(closeBtn).toBeDefined();
    act(() => {
      invokeClick(closeBtn!);
    });

    expect(findByAttr(host, "role", "dialog")).toBeUndefined();
    expect(doc.activeElement).toBe(trigger);

    act(() => {
      invokeClick(trigger!);
    });
    const backdrop = findByAttr(host, "data-testid", "settled-source-mark-backdrop");
    const dialogOnBackdrop = findByAttr(host, "role", "dialog");
    expect(backdrop).toBeDefined();
    expect(dialogOnBackdrop).toBeDefined();
    act(() => {
      invokeClick(backdrop!, {
        target: dialogOnBackdrop,
        currentTarget: backdrop,
      });
    });
    expect(findByAttr(host, "role", "dialog")).toBeDefined();

    act(() => {
      invokeClick(backdrop!, {
        target: backdrop,
        currentTarget: backdrop,
      });
    });

    expect(findByAttr(host, "role", "dialog")).toBeUndefined();
    expect(doc.activeElement).toBe(trigger);
  });

  it("draws its sheet one layer above the first-visit consent banner", () => {
    act(() => {
      root.render(<CollectionMemberCard member={makeSettledMember(true)} presentation="duel" />);
    });
    act(() => {
      invokeClick(findByAttr(host, "data-testid", "settled-source-mark-trigger")!);
    });
    expect(classesOf(findByAttr(host, "data-testid", "settled-source-mark-backdrop")!)).toContain("z-[110]");
  });

  describe("an open card explains the number it leads with", () => {
    type Source = NonNullable<FeedFuturesData["source_mark"]>["sources"][number];
    const kalshi: Source = { key: "kalshi", name: "Kalshi", probability: 0.61, observed_at: "2020-01-07T14:05:00Z" };
    const polymarket: Source = { key: "polymarket", name: "Polymarket", probability: 0.57, observed_at: null };

    function makeOpenMember(sources: Source[], method?: string): CollectionMember {
      const mark = sources.length
        ? { source_mark: { state: sources.length > 1 ? ("blend" as const) : ("single" as const), sources, ...(method ? { method } : {}) } }
        : {};
      const data = {
        id: 501,
        name: "Who wins the Harbor Cup?",
        sport: null,
        sport_name: null,
        llm_sport_category: "entertainment",
        source: "kalshi",
        source_count: 1,
        market_tier: 1,
        status: "open",
        resolution_date: null,
        outcome_count: 2,
        canonical_market_key: null,
        top_outcomes: [
          { id: 1, name: "Blue Heron", probability: 0.59, rendered_percent: 59, rank: 1, movement: null, ...mark },
          { id: 2, name: "Red Kite", probability: 0.41, rendered_percent: 41, rank: 2, movement: null },
        ],
      } as FeedFuturesData;
      return {
        key: "market:501", id: 501, type: "market", href: "/futures/501", eventId: null, questionIds: [],
        item: { type: "futures", score: 0, reason: "", headline: null, data },
      };
    }

    const linesOf = (dialog: DomNode) =>
      walk(dialog).filter((node) => node["data-source-mark-line"] !== undefined).map((node) => node.textContent);

    // The ordinary collection card, and the two shapes the Midterms page draws.
    it.each([undefined, "duel", "field"])("with one source or a blend, it lists exactly those (presentation %s)", (presentation) => {
      for (const [sources, method, lines] of [
        [[kalshi], undefined, ["Blue Heron59%", "Kalshi61%As of Jan 7, 2020, 6:05 AM PT"]],
        [[kalshi, polymarket], "The average of these sources", ["Blue Heron59%The average of these sources", "Kalshi61%As of Jan 7, 2020, 6:05 AM PT", "Polymarket57%"]],
      ] as const) {
        act(() => {
          root.render(<CollectionMemberCard key={sources.length} member={makeOpenMember([...sources], method)} presentation={presentation} />);
        });
        // The card itself names no source (ruling 141).
        expect(host.textContent).not.toMatch(/Kalshi|Polymarket/);
        const trigger = findByAttr(host, "data-testid", "open-source-mark-trigger")!;
        expect(trigger["aria-label"]).toBe("Where this number comes from");
        // Beside the card's link, not inside it: a press can never follow the link.
        for (let node = trigger.parentNode; node; node = node.parentNode) {
          expect(String(node.tagName ?? "").toLowerCase()).not.toBe("a");
        }
        act(() => invokeClick(trigger));
        const dialog = findByAttr(host, "role", "dialog")!;
        expect(dialog.textContent).toContain("Where this number comes from");
        expect(dialog.textContent).toContain("Who wins the Harbor Cup?");
        expect(linesOf(dialog)).toEqual(lines);
        expect(classesOf(findByAttr(host, "data-testid", "open-source-mark-backdrop")!)).toContain("z-[110]");
        act(() => invokeClick(findByAttr(dialog, "aria-label", "Close")!));
        expect(findByAttr(host, "role", "dialog")).toBeUndefined();
      }
    });

    it.each([undefined, "duel"])("with no served source it draws no button (presentation %s)", (presentation) => {
      act(() => {
        root.render(<CollectionMemberCard member={makeOpenMember([])} presentation={presentation} />);
      });
      expect(host.textContent).toContain("Blue Heron");
      expect(findByAttr(host, "aria-label", "Where this number comes from")).toBeUndefined();
    });
  });

  it("renders no info control when server source_mark is absent (ruling 137: A)", () => {
    const member = makeSettledMember(false);
    act(() => {
      root.render(<CollectionMemberCard member={member} presentation="duel" />);
    });
    expect(
      findByAttr(host, "aria-label", "Where this result comes from"),
    ).toBeUndefined();
  });
});
