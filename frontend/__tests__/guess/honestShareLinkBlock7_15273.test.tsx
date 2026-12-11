/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import GuessPage from "@/app/guess/GuessPageClient";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { decodeGroup, encodeGroup, shareMessage } from "@/lib/guess/link";
import { packForHash } from "@/lib/guess/packs";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const INVENTED_PACK: GamePack = {
  ...GUESS_PACK,
  id: "2024-11-15",
  code: "t701",
  cards: GUESS_PACK.cards.map((card, i) => ({
    ...card,
    id: `c701-${i + 1}`,
    prompt: `Invented forecast ${i + 1} for Metro Cup?`,
    short: `Metro ${i + 1}`,
  })),
};

async function flushUi(ms = 40) {
  await act(async () => {
    await new Promise((r) => setTimeout(r, ms));
  });
}

describe("#15273 Block 7 — share links keep the game's promises", () => {
  const origFetch = globalThis.fetch;
  const origShare = (navigator as { share?: unknown }).share;
  const origClipboard = (navigator as { clipboard?: unknown }).clipboard;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    jest.restoreAllMocks();
    Object.defineProperty(navigator, "share", { configurable: true, value: origShare });
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: origClipboard });
    window.history.replaceState(null, "", "/");
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
    globalThis.fetch = origFetch;
  });

  it("keeps an unnamed guest’s fallback edition in the outgoing link", async () => {
    saveBetCheckAnswer("no");
    await act(async () => root?.render(<ChanceGame pack={GUESS_PACK} isLegacyPack autoStartFromDoor />));
    await flushUi(10);
    await act(async () => host.querySelector<HTMLButtonElement>('[data-testid="card"] button')!.click());
    await act(async () => host.querySelector<HTMLButtonElement>('[data-testid="lock-button"]')!.click());
    const box = host.querySelector('[data-testid="reveal-send-game"]')!;
    const message = box.querySelector("textarea")!.value;
    const link = new URL(message.split("\n").pop()!);
    expect(packForHash(link.hash)?.id).toBe(GUESS_PACK.id);
    expect(decodeGroup(GUESS_PACK, link.hash)).toEqual({ ok: true, players: [] });
    expect(box.textContent).not.toContain("see your answers");
  });

  it("capitalizes Pure Luck in all shareMessage branches and preserves #g= decoding", () => {
    expect(shareMessage([{ name: "Maya", points: 140 }], 120, "https://bainluck.com/guess?day=2024-11-15")).toContain(
      "That beats Pure Luck by 20.",
    );
    expect(shareMessage([{ name: "Maya", points: 100 }], 125, "https://bainluck.com/guess?day=2024-11-15")).toContain(
      "Pure Luck beat me by 25.",
    );
    expect(shareMessage([{ name: "Maya", points: 110 }], 110, "https://bainluck.com/guess?day=2024-11-15")).toContain(
      "I tied Pure Luck.",
    );

    const devon = { ...emptyEntry(INVENTED_PACK, "Devon", "here"), guesses: INVENTED_PACK.cards.map((c) => fullGuess(c)) };
    const decoded = decodeGroup(INVENTED_PACK, encodeGroup(INVENTED_PACK, [devon]));
    expect(decoded.ok).toBe(true);
    if (decoded.ok) {
      expect(decoded.players[0].name).toBe("Devon");
      expect(decoded.players[0].guesses).toEqual(devon.guesses);
    }
  });

  it("pins day on unnamed partial in-game links without promising answers, and handles share/copy/blocked/cancel", async () => {
    saveBetCheckAnswer("no");
    const shareMock = jest.fn().mockRejectedValueOnce(new Error("AbortError")).mockResolvedValueOnce(undefined);
    const writeTextMock = jest.fn().mockRejectedValueOnce(new Error("Blocked")).mockResolvedValueOnce(undefined);
    Object.defineProperty(navigator, "share", { configurable: true, value: shareMock });
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: writeTextMock },
    });
    globalThis.fetch = jest.fn(async () => ({ ok: true, status: 200, json: async () => ({ ok: true }) })) as unknown as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={INVENTED_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi(30);

    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flushUi(20);
    await act(async () => {
      (host.querySelector('[data-testid="card"] button') as HTMLButtonElement).click();
    });
    await flushUi(10);
    await act(async () => {
      (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
    });
    await flushUi(20);

    const sendBox = host.querySelector('[data-testid="reveal-send-game"]') as HTMLDetailsElement;
    expect(sendBox).not.toBeNull();
    // Unnamed partial game drops `#g=` / `group=`, so it must NOT claim answers are included.
    expect(sendBox.textContent).toContain("They play the same cards.");
    expect(sendBox.textContent).not.toContain("see your answers");

    // Cancelled share leaves "Sent." absent; second share includes day=2024-11-15 and shows "Sent.".
    const shareBtn = host.querySelector('[data-testid="reveal-send-game-panel-share"]') as HTMLButtonElement;
    await act(async () => {
      shareBtn.click();
    });
    await flushUi(20);
    expect(host.querySelector('[data-testid="reveal-send-game-panel-sent"]')).toBeNull();

    await act(async () => {
      shareBtn.click();
    });
    await flushUi(20);
    const sharedUrl = (shareMock.mock.calls[1]?.[0] as { url?: string })?.url ?? "";
    expect(sharedUrl).toContain("day=2024-11-15");
    expect(host.querySelector('[data-testid="reveal-send-game-panel-sent"]')?.textContent).toBe("Sent.");

    // Blocked clipboard shows error without marking copied; working clipboard marks "Link copied".
    const copyBtn = host.querySelector('[data-testid="reveal-send-game-panel-copy"]') as HTMLButtonElement;
    await act(async () => {
      copyBtn.click();
    });
    await flushUi(20);
    expect(sendBox.textContent).toContain("Copying is blocked here.");
    expect(copyBtn.textContent).toBe("Copy link");

    await act(async () => {
      copyBtn.click();
    });
    await flushUi(20);
    expect(copyBtn.textContent).toBe("Link copied");
  });

  it("drops the false fun-vote travel claim on finished group URLs and opens dated group links on a different day", async () => {
    const devon = { ...emptyEntry(INVENTED_PACK, "Devon", "here"), guesses: INVENTED_PACK.cards.map((c) => fullGuess(c)) };
    saveGame({
      packId: INVENTED_PACK.id,
      phase: "results",
      index: INVENTED_PACK.cards.length - 1,
      turn: 0,
      here: [devon],
      link: [],
      groupCode: "grp7",
    });

    const fetchedUrls: string[] = [];
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      fetchedUrls.push(url);
      if (url.includes("/api/guess/today?day=2024-11-15")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ day: "2024-11-15", is_today: false, pack: INVENTED_PACK }),
        } as unknown as Response;
      }
      if (url.includes("/entries")) {
        return {
          ok: true,
          status: 201,
          json: async () => ({
            day: INVENTED_PACK.id,
            edition_code: INVENTED_PACK.code,
            group_code: "grp7",
            entry_id: 701,
            entry_key: "k701",
            entries: [
              {
                entry_id: 701,
                nickname: "Devon",
                points: 200,
                answers: devon.guesses,
                step_times: [10, 10, 10],
              },
            ],
          }),
        } as unknown as Response;
      }
      return { ok: true, status: 200, json: async () => ({ entries: [] }) } as unknown as Response;
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={INVENTED_PACK} initialGroupCode="grp7" isLegacyPack={false} isToday={false} />);
    });
    await flushUi(50);

    const funVote = host.querySelector('[data-testid="fun-vote"]');
    expect(funVote?.textContent).not.toContain("Your pick travels with the link you send.");

    // Opening the dated group link on another date requests that exact dated pack.
    window.history.replaceState(null, "", "/guess?c=invite&group=grp7&day=2024-11-15");
    await act(async () => {
      root?.render(<GuessPage />);
    });
    await flushUi(50);
    expect(fetchedUrls.some((u) => u.includes("/api/guess/today?day=2024-11-15"))).toBe(true);
  });

  it("promises answer comparison on Home and mid-game group-invite forwards only when the link or board carries the player's own picks (#14822)", async () => {
    saveBetCheckAnswer("no");
    const mayaGuesses = INVENTED_PACK.cards.map((c) => fullGuess(c));
    window.history.replaceState(null, "", "/guess?c=invite&group=grp702&n=Maya");
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/guess/groups/grp702/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            group_code: "grp702",
            day: INVENTED_PACK.id,
            edition_code: INVENTED_PACK.code,
            entries: [
              {
                entry_id: 801,
                nickname: "Maya",
                answers: mayaGuesses,
                step_times: [10, 10, 10],
              },
            ],
          }),
        } as unknown as Response;
      }
      return { ok: true, status: 200, json: async () => ({ ok: true }) } as unknown as Response;
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={INVENTED_PACK} initialGroupCode="grp702" isLegacyPack={false} isToday={true} />);
    });
    await flushUi(50);

    // Home before adding a name: neither link nor board has this player's picks yet.
    const homeSend = host.querySelector('[data-testid="home-send-game"]')!;
    expect(homeSend.textContent).toContain("They play the same cards.");
    expect(homeSend.textContent).not.toContain("see your answers");
    const homeNotes = host.querySelector('[data-testid="home-notes"]')!;
    expect(homeNotes.textContent).toContain("After you finish you can send a link.");
    expect(homeNotes.textContent).not.toContain("After any step you can send a link.");

    // Start unnamed and answer Card 1 -> Reveal share box still must NOT claim answers are carried even though ?group= & Maya's #g= exist.
    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flushUi(20);
    await act(async () => {
      (host.querySelector('[data-testid="card"] button') as HTMLButtonElement).click();
    });
    await flushUi(10);
    await act(async () => {
      (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
    });
    await flushUi(20);

    const revealSendUnnamed = host.querySelector('[data-testid="reveal-send-game"]')!;
    expect(revealSendUnnamed.textContent).toContain("They play the same cards.");
    expect(revealSendUnnamed.textContent).not.toContain("see your answers");

    // Named player on the same group invite sees the mid-game answer promise only after picking Card 1.
    localStorage.clear();
    saveBetCheckAnswer("no");
    await act(async () => {
      root?.render(<ChanceGame key="named-group-invite" pack={INVENTED_PACK} initialGroupCode="grp702" isLegacyPack={false} isToday={true} />);
    });
    await flushUi(50);

    const nameInput = host.querySelector('[data-testid="name-input"]') as HTMLInputElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
      setter.call(nameInput, "Devon");
      nameInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      (host.querySelector('[data-testid="add-name-button"]') as HTMLButtonElement).click();
    });
    await flushUi(20);
    expect(host.querySelector('[data-testid="home-notes"]')?.textContent).toContain("After any step you can send a link.");

    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flushUi(20);
    await act(async () => {
      (host.querySelector('[data-testid="card"] button') as HTMLButtonElement).click();
    });
    await flushUi(10);
    await act(async () => {
      (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
    });
    await flushUi(20);
    expect(host.querySelector('[data-testid="reveal-send-game"]')?.textContent).toContain(
      "They play the same cards and see your answers if you have played any so far.",
    );
  });
});
