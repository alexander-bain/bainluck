/**
 * #14758 item 2 — every link /guess hands out goes through `buildOutgoingShareUrl`
 * with `surface: "game"`, while keeping `group`, `day`, `n`, `s`, `#` fragment,
 * group-board loading, challenge preview metadata/image, and all existing UI wording.
 */

import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

type DomNode = {
  tagName?: string;
  textContent: string;
  childNodes: DomNode[];
  open?: boolean;
  value?: string;
  [extra: string]: unknown;
};

const rawCreateElement = (
  minimalDom.document as unknown as {
    createElement: (tag: string) => DomNode & { focus?: () => void };
  }
).createElement;
(
  minimalDom.document as unknown as {
    createElement: (tag: string) => DomNode & { focus?: () => void };
  }
).createElement = (tag: string) => {
  const el = rawCreateElement(tag);
  if (!el.focus) el.focus = () => {};
  return el;
};

const store = new Map<string, string>();
const localStorageShim = {
  getItem: (k: string) => (store.has(k) ? store.get(k)! : null),
  setItem: (k: string, v: string) => {
    store.set(k, String(v));
  },
  removeItem: (k: string) => {
    store.delete(k);
  },
  clear: () => {
    store.clear();
  },
  key: (i: number) => Array.from(store.keys())[i] ?? null,
  get length() {
    return store.size;
  },
};

const clipboardWrite = jest.fn(async (_text?: string) => {});
const nativeShare = jest.fn(async (_data?: { url?: string; text?: string }) => {});
const replaceState = jest.fn((_state: unknown, _title: string, _path: string) => {});

const win = (globalThis as unknown as { window: Record<string, unknown> }).window ?? {};
Object.assign(win, {
  localStorage: localStorageShim,
  location: {
    origin: "https://www.bainluck.com",
    href: "https://www.bainluck.com/guess",
    pathname: "/guess",
    search: "",
    hash: "",
  },
  history: { replaceState, pushState: jest.fn() },
  scrollTo: jest.fn(),
  addEventListener: jest.fn(),
  removeEventListener: jest.fn(),
  dispatchEvent: jest.fn(),
});
(globalThis as unknown as { window: Record<string, unknown>; localStorage: unknown }).window = win;
(globalThis as unknown as { localStorage: unknown }).localStorage = localStorageShim;

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/lib/guess/winChance", () => ({
  winChances: (_pack: unknown, entries: unknown[]) =>
    entries.length === 0 ? [] : entries.map(() => 1 / entries.length),
  winChanceHistory: (_pack: unknown, entries: unknown[], upTo: number) =>
    Array.from({ length: upTo + 1 }, () =>
      entries.length === 0 ? [] : entries.map(() => 1 / entries.length),
    ),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import GuessPageClient from "@/app/guess/GuessPageClient";
import { _resetFunnelQueueForTest } from "@/lib/funnelCount";
import { emptyEntry, totalPoints } from "@/lib/guess/engine";
import { decodeGroup, encodeGroup } from "@/lib/guess/link";
import {
  buildGuessShareImageUrl,
  buildGuessShareMetadata,
  maxPackScore,
  parseChallengeParams,
} from "@/lib/guess/sharePreview";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack, PackCard } from "@/lib/guess/types";
import { buildOutgoingShareUrl } from "@/lib/share";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeSideCard(id: string, topic: string, short: string, answer: number): PackCard {
  return {
    id,
    kind: "side",
    flavor: "side",
    ours: false,
    topic,
    emoji: "🎯",
    prompt: `Question about ${short}?`,
    short,
    context: "Fictional matchup context.",
    extras: ["⭐", "✨"],
    answer,
  };
}

const FICTIONAL_PACK: GamePack = {
  id: "2025-01-15",
  code: "f15",
  asOf: "Jan 15, 2025",
  perRound: 5,
  steps: [
    { name: "Easy", how: "Pick a side" },
    { name: "Medium", how: "Pick a side" },
    { name: "Hard", how: "Slide it" },
  ],
  topics: ["Sports", "Stars", "Odd stuff"],
  cards: [
    makeSideCard("fc1", "Sports", "Riverhawks win the cup", 64),
    makeSideCard("fc2", "Stars", "Vega directs a sequel", 58),
    makeSideCard("fc3", "Odd stuff", "Harbor bridge opens early", 41),
    makeSideCard("fc4", "Sports", "Pinecrest reaches finals", 72),
    makeSideCard("fc5", "Stars", "Solis releases new album", 35),
    ...Array.from({ length: 5 }, (_, i) =>
      makeSideCard(`fm${i}`, "Stars", `Fictional medium card ${i}`, 55),
    ),
    ...Array.from({ length: 5 }, (_, i) => ({
      id: `fh${i}`,
      kind: "chance" as const,
      flavor: "straight" as const,
      ours: false,
      topic: "Odd stuff",
      emoji: "🌍",
      prompt: `Fictional hard card ${i}?`,
      short: `Hard item ${i}`,
      context: "Fictional slider context.",
      extras: ["🌐", "🔭"],
      answer: 45,
      sources: "public probabilities",
    })),
  ],
};

function walk(node: DomNode): DomNode[] {
  return [node, ...node.childNodes.flatMap((child) => walk(child))];
}

function findByTestId(container: DomNode, testId: string): DomNode | undefined {
  return walk(container).find((node) => node["data-testid"] === testId);
}

function getReactProps(node: DomNode): Record<string, unknown> {
  const key = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  return key ? (node[key] as Record<string, unknown>) : {};
}

function invokeClick(node: DomNode): void {
  const onClick = getReactProps(node).onClick as (() => unknown) | undefined;
  if (!onClick) {
    throw new Error(`Missing React onClick handler on <${node.tagName ?? "?"}>`);
  }
  onClick();
}

function invokeToggle(node: DomNode, open: boolean): void {
  node.open = open;
  const onToggle = getReactProps(node).onToggle as ((e: { currentTarget: { open: boolean } }) => unknown) | undefined;
  if (onToggle) {
    onToggle({ currentTarget: { open } });
  }
}

async function flushUi(rounds = 4): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

function setNavigatorShare(enabled: boolean): void {
  const nav = {
    clipboard: { writeText: clipboardWrite },
    ...(enabled ? { share: nativeShare } : {}),
  };
  Object.defineProperty(globalThis, "navigator", { value: nav, configurable: true });
  win.navigator = nav;
}

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

describe("#14758 item 2 — /guess outgoing links go through buildOutgoingShareUrl", () => {
  let host: DomNode;
  let root: Root | null = null;
  let requestedUrls: string[];

  beforeEach(() => {
    localStorageShim.clear();
    _resetFunnelQueueForTest();
    clipboardWrite.mockClear();
    nativeShare.mockClear();
    replaceState.mockClear();
    saveBetCheckAnswer("no");
    setNavigatorShare(true);
    requestedUrls = [];
    win.location = {
      origin: "https://www.bainluck.com",
      href: "https://www.bainluck.com/guess",
      pathname: "/guess",
      search: "",
      hash: "",
    };
    host = (minimalDom.document as unknown as { createElement: (tag: string) => DomNode }).createElement("div");
    root = createRoot(host as unknown as Element);

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);
      if (url.includes("/api/guess/today")) {
        return mockJsonResponse(200, {
          day: FICTIONAL_PACK.id,
          is_today: true,
          pack: FICTIONAL_PACK,
        });
      }
      if (url.includes("/api/guess/groups/grp77001")) {
        return mockJsonResponse(200, {
          day: FICTIONAL_PACK.id,
          edition_code: FICTIONAL_PACK.code,
          group_code: "grp77001",
          entries: [
            {
              entry_id: 1,
              nickname: "Sam",
              answers: [1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 45, 45, 45, 45, 45],
              step_times: [12, 15, 20],
              points: 110,
              step_points: [30, 30, 50],
              total_time_seconds: 47,
            },
          ],
        });
      }
      return mockJsonResponse(200, { ok: true });
    }) as unknown as typeof fetch;
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
  });

  it.each([
    { kind: "restored", savedCode: "grp77001" },
    { kind: "new", savedCode: null },
  ])("puts an attributed link in the address bar for a $kind group", async ({ savedCode }) => {
    const jordan = emptyEntry(FICTIONAL_PACK, "Jordan", "here");
    jordan.guesses = [1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 45, 45, 45, 45, 45];
    const origin = "https://preview.example";
    const hash = `#${encodeGroup(FICTIONAL_PACK, [jordan])}`;
    win.location = { origin, href: `${origin}/guess${hash}`, pathname: "/guess", search: "", hash };
    saveGame({
      packId: FICTIONAL_PACK.id,
      groupCode: savedCode,
      joinedGroups: savedCode ? [savedCode] : [],
      phase: "results",
      index: 14,
      turn: 0,
      here: [jordan],
      link: [],
    });

    await act(async () => {
      root?.render(<ChanceGame pack={FICTIONAL_PACK} />);
    });
    await flushUi();

    expect(replaceState).toHaveBeenCalledTimes(1);
    const address = new URL(replaceState.mock.calls[0][2], origin);
    expect(address.origin).toBe(origin);
    expect(address.pathname).toBe("/guess");
    expect(address.hash).toBe(hash);
    expect(address.searchParams.has("day")).toBe(false);
    expect(Object.fromEntries(address.searchParams)).toMatchObject({
      group: savedCode ?? expect.stringMatching(/^\w{10}$/),
      utm_source: "share",
      utm_medium: "web",
      utm_campaign: "game",
      content_type: "game",
      item_id: FICTIONAL_PACK.id,
    });
  });

  it("tags group links from Send to a friend and Copy link with surface game while preserving group/day and unchanged labels", async () => {
    await act(async () => {
      root?.render(<ChanceGame pack={FICTIONAL_PACK} initialGroupCode="grp77001" />);
    });
    await flushUi();

    const homeSend = findByTestId(host, "home-send-game")!;
    await act(async () => {
      invokeToggle(homeSend, true);
    });
    await flushUi();

    const shareBtn = findByTestId(homeSend, "home-send-game-panel-share")!;
    const copyBtn = findByTestId(homeSend, "home-send-game-panel-copy")!;
    expect(shareBtn.textContent).toBe("Send to a friend");
    expect(copyBtn.textContent).toBe("Copy link");

    await act(async () => {
      invokeClick(shareBtn);
    });
    await flushUi();

    const sharedUrl = new URL(nativeShare.mock.calls[0]?.[0]?.url ?? "");
    expect(sharedUrl.pathname).toBe("/guess");
    expect(sharedUrl.searchParams.get("utm_source")).toBe("share");
    expect(sharedUrl.searchParams.get("utm_medium")).toBe("web");
    expect(sharedUrl.searchParams.get("utm_campaign")).toBe("game");
    expect(sharedUrl.searchParams.get("content_type")).toBe("game");
    expect(sharedUrl.searchParams.get("item_id")).toBe("2025-01-15");
    expect(sharedUrl.searchParams.get("group")).toBe("grp77001");
    expect(sharedUrl.searchParams.get("day")).toBe("2025-01-15");

    await act(async () => {
      invokeClick(copyBtn);
    });
    await flushUi();

    expect(copyBtn.textContent).toBe("Link copied");
    expect(clipboardWrite).toHaveBeenCalledWith(sharedUrl.toString());
  });

  it("tags results challenge links (n, s, group, day on daily; #g= hash on fallback/round) via buildOutgoingShareUrl", async () => {
    const jordan = emptyEntry(FICTIONAL_PACK, "Jordan", "here");
    jordan.guesses = [1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 45, 45, 45, 45, 45];
    const expectedScore = totalPoints(FICTIONAL_PACK, jordan);

    saveGame({
      packId: FICTIONAL_PACK.id,
      groupCode: null,
      joinedGroups: [],
      phase: "results",
      index: 14,
      turn: 0,
      here: [jordan],
      link: [],
    });

    await act(async () => {
      root?.render(<ChanceGame pack={FICTIONAL_PACK} />);
    });
    await flushUi();

    const all15Btn = findByTestId(host, "share-mode-all15");
    if (all15Btn) {
      await act(async () => {
        invokeClick(all15Btn);
      });
      await flushUi();
    }
    const resultsShareBtn = findByTestId(host, "share-panel-share")!;
    await act(async () => {
      invokeClick(resultsShareBtn);
    });
    await flushUi();

    const dailyChallengeUrl = new URL(nativeShare.mock.calls[0]?.[0]?.url ?? "");
    expect(dailyChallengeUrl.searchParams.get("utm_source")).toBe("share");
    expect(dailyChallengeUrl.searchParams.get("utm_medium")).toBe("web");
    expect(dailyChallengeUrl.searchParams.get("utm_campaign")).toBe("game");
    expect(dailyChallengeUrl.searchParams.get("content_type")).toBe("game");
    expect(dailyChallengeUrl.searchParams.get("item_id")).toBe("2025-01-15");
    expect(dailyChallengeUrl.searchParams.get("group")).toBeTruthy();
    expect(dailyChallengeUrl.searchParams.get("day")).toBe("2025-01-15");
    expect(dailyChallengeUrl.searchParams.get("n")).toBe("Jordan");
    expect(dailyChallengeUrl.searchParams.get("s")).toBe(String(expectedScore));

    // Home link with earlier friend answers in #g= hash preserves the hash and decodes the same players.
    nativeShare.mockClear();
    await act(async () => {
      root?.unmount();
    });
    localStorageShim.clear();
    saveBetCheckAnswer("no");
    const hashFriend = `#${encodeGroup(FICTIONAL_PACK, [jordan])}`;
    win.location = {
      origin: "https://www.bainluck.com",
      href: `https://www.bainluck.com/guess${hashFriend}`,
      pathname: "/guess",
      search: "",
      hash: hashFriend,
    };
    host = (minimalDom.document as unknown as { createElement: (tag: string) => DomNode }).createElement("div");
    root = createRoot(host as unknown as Element);

    await act(async () => {
      root?.render(<ChanceGame pack={FICTIONAL_PACK} />);
    });
    await flushUi();

    const homeSend = findByTestId(host, "home-send-game")!;
    await act(async () => {
      invokeToggle(homeSend, true);
    });
    await flushUi();

    await act(async () => {
      invokeClick(findByTestId(homeSend, "home-send-game-panel-share")!);
    });
    await flushUi();

    const homeHashedUrl = new URL(nativeShare.mock.calls[0]?.[0]?.url ?? "");
    expect(homeHashedUrl.searchParams.get("utm_source")).toBe("share");
    expect(homeHashedUrl.searchParams.get("utm_medium")).toBe("web");
    expect(homeHashedUrl.searchParams.get("utm_campaign")).toBe("game");
    expect(homeHashedUrl.searchParams.get("content_type")).toBe("game");
    expect(homeHashedUrl.searchParams.get("item_id")).toBe("2025-01-15");
    expect(homeHashedUrl.hash.startsWith("#g=")).toBe(true);

    const decoded = decodeGroup(FICTIONAL_PACK, homeHashedUrl.hash);
    expect(decoded.ok).toBe(true);
    if (decoded.ok) {
      expect(decoded.players[0]?.name).toBe("Jordan");
      expect(decoded.players[0]?.guesses).toEqual(jordan.guesses);
    }

    // Desktop text box embeds the tagged URL inside shareMessage.
    await act(async () => {
      root?.unmount();
    });
    setNavigatorShare(false);
    host = (minimalDom.document as unknown as { createElement: (tag: string) => DomNode }).createElement("div");
    root = createRoot(host as unknown as Element);

    await act(async () => {
      root?.render(<ChanceGame pack={FICTIONAL_PACK} />);
    });
    await flushUi();

    const desktopHomeSend = findByTestId(host, "home-send-game")!;
    await act(async () => {
      invokeToggle(desktopHomeSend, true);
    });
    await flushUi();

    const textarea = findByTestId(host, "home-send-game-panel-text")!;
    expect(String(textarea.value)).toContain(homeHashedUrl.toString());
  });

  it("opens the exact same group board and challenge from an old-style link and a new buildOutgoingShareUrl link", async () => {
    const friend = emptyEntry(FICTIONAL_PACK, "Jordan", "here");
    friend.guesses[0] = 1;
    const encodedHash = `#${encodeGroup(FICTIONAL_PACK, [friend])}`;

    const oldUrl = new URL(
      `https://www.bainluck.com/guess?group=grp77001&day=2025-01-15&n=Jordan&s=120${encodedHash}`,
    );
    const newUrl = new URL(
      buildOutgoingShareUrl({
        path: "/guess",
        surface: "game",
        contentType: "game",
        itemId: FICTIONAL_PACK.id,
        params: {
          group: "grp77001",
          day: FICTIONAL_PACK.id,
          n: "Jordan",
          s: "120",
        },
        hash: encodedHash,
      }),
    );

    expect(newUrl.searchParams.get("utm_campaign")).toBe("game");
    expect(decodeGroup(FICTIONAL_PACK, newUrl.hash)).toEqual(
      decodeGroup(FICTIONAL_PACK, oldUrl.hash),
    );

    const openLink = async (link: URL) => {
      requestedUrls = [];
      win.location = {
        origin: link.origin,
        href: link.toString(),
        pathname: link.pathname,
        search: link.search,
        hash: link.hash,
      };
      const container = (minimalDom.document as unknown as { createElement: (tag: string) => DomNode }).createElement(
        "div",
      );
      const mountedRoot = createRoot(container as unknown as Element);
      await act(async () => {
        mountedRoot.render(<GuessPageClient />);
      });
      await flushUi(6);
      const todayCalls = requestedUrls
        .filter((u) => u.includes("/api/guess/today"))
        .map((u) => {
          const parsed = new URL(u, "https://www.bainluck.com");
          return `${parsed.pathname}${parsed.search}`;
        });
      const groupCalls = requestedUrls
        .filter((u) => u.includes("/api/guess/groups/"))
        .map((u) => {
          const parsed = new URL(u, "https://www.bainluck.com");
          return `${parsed.pathname}${parsed.search}`;
        });
      const earlierText = findByTestId(container, "earlier-players")?.textContent ?? "";
      const startBoardToggle = findByTestId(container, "start-board-toggle");
      if (startBoardToggle) {
        await act(async () => {
          invokeClick(startBoardToggle);
        });
        await flushUi();
      }
      const text = container.textContent;
      await act(async () => {
        mountedRoot.unmount();
      });
      return { todayCalls, groupCalls, earlierText, text };
    };

    const fromOld = await openLink(oldUrl);
    const fromNew = await openLink(newUrl);

    expect(fromOld.todayCalls).toEqual(["/api/guess/today?day=2025-01-15"]);
    expect(fromNew.todayCalls).toEqual(fromOld.todayCalls);
    expect(fromOld.groupCalls).toEqual(["/api/guess/groups/grp77001?day=2025-01-15"]);
    expect(fromNew.groupCalls).toEqual(fromOld.groupCalls);
    expect(fromNew.earlierText).toBe(fromOld.earlierText);
    expect(fromNew.text).toContain("Sam");
    expect(fromNew.text).toBe(fromOld.text);
  });

  it("keeps preview metadata and share-image URL identical between old and new challenge links", () => {
    const oldUrl = new URL("https://www.bainluck.com/guess?group=grp77001&day=2025-01-15&n=Jordan&s=155");
    const newUrl = new URL(
      buildOutgoingShareUrl({
        path: "/guess",
        surface: "game",
        contentType: "game",
        itemId: "2025-01-15",
        params: {
          group: "grp77001",
          day: "2025-01-15",
          n: "Jordan",
          s: "155",
        },
      }),
    );

    const readPreview = (link: URL) => {
      const n = link.searchParams.get("n") ?? undefined;
      const s = link.searchParams.get("s") ?? undefined;
      const day = link.searchParams.get("day") ?? undefined;
      const challenge = parseChallengeParams(n, s, maxPackScore(FICTIONAL_PACK));
      return {
        challenge,
        imageUrl: buildGuessShareImageUrl({ challenge, rawDay: day }),
        metadata: buildGuessShareMetadata({
          pack: FICTIONAL_PACK,
          rawName: n,
          rawScore: s,
          rawDay: day,
        }),
      };
    };

    const oldPreview = readPreview(oldUrl);
    const newPreview = readPreview(newUrl);

    expect(newPreview.challenge).toEqual({ name: "Jordan", score: 155 });
    expect(newPreview).toEqual(oldPreview);
    expect(newPreview.imageUrl).toContain("/guess/share-image?");
    expect(newPreview.imageUrl).toContain("n=Jordan");
    expect(newPreview.imageUrl).toContain("s=155");
    expect(newPreview.imageUrl).toContain("day=2025-01-15");
  });
});
