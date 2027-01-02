/** @jest-environment jsdom */
// One tap: your own chance, how far it is from Bain Luck's, and the way to today's cards (#15273).
// Where the game page shows it is in `inlineMakeYourCallPage15273.test.tsx`.
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot, hydrateRoot, type Root } from "react-dom/client";
import { TextEncoder as NodeTextEncoder } from "util";

import InlineMakeYourCall, { type InlineMakeYourCallProps } from "@/components/inline-call/InlineMakeYourCall";
import {
  INLINE_CALL_PLAY_HREF,
  inlineCallLines,
  loadInlineCall,
  saveInlineCall,
  type InlineCall,
} from "@/components/inline-call/inlineCall";
import { formatSingleLiveTenths } from "@/components/EventCard183A";
import { contrastRatio } from "@/components/discover/kit/kitTones";
import { formatProbability } from "@/lib/api";
import { isPaidAdLink } from "@/lib/guess/adLink";
import {
  captureDailyFunnelAttribution,
  resetDailyFunnelAttributionForTests,
} from "@/lib/guess/dailyFunnelAttribution";
import tailwindConfig from "../../tailwind.config";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

// React's server renderer needs one, and jsdom has none.
Object.assign(globalThis, { TextEncoder: globalThis.TextEncoder ?? NodeTextEncoder });
// eslint-disable-next-line @typescript-eslint/no-var-requires
const { renderToString } = require("react-dom/server") as typeof import("react-dom/server");

const SLOT = "bainluck_inline_call_v1";
const CALL: InlineCall = {
  kind: "event", id: 7701, subject: "Redwood Stags", said: 70, percent: 61, printed: "61%",
};
const PROPS: InlineMakeYourCallProps = {
  kind: "event", id: 7701, subject: "Redwood Stags", percent: 61, printed: "61%", open: true,
};

// This suite has a window, so here the server's renderer meets the browser's effect and says so.
const consoleError = console.error;
const SERVER_EFFECT_NOTE = "useLayoutEffect does nothing on the server";

let root: Root | null = null;
let host: HTMLDivElement;

function draw(props: Partial<InlineMakeYourCallProps> = {}) {
  act(() => root!.render(<InlineMakeYourCall {...PROPS} {...props} />));
}
const byId = (id: string) => host.querySelector<HTMLElement>(`[data-testid="${id}"]`);
const tap = (id: string) => act(() => byId(id)!.click());
const said = () => byId("inline-call-said")?.textContent ?? null;
const gap = () => byId("inline-call-gap")?.textContent ?? null;
const stored = () => JSON.parse(window.localStorage.getItem(SLOT) ?? "null");

beforeEach(() => {
  jest.spyOn(console, "error").mockImplementation((...args: unknown[]) => {
    if (!String(args[0]).includes(SERVER_EFFECT_NOTE)) consoleError(...args);
  });
  window.localStorage.clear();
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root?.unmount());
  host.remove();
  jest.restoreAllMocks();
});

describe("the words that compare a call with Bain Luck's number", () => {
  const lines = (over: Partial<InlineCall>, moved = false) => inlineCallLines({ ...CALL, ...over }, moved);

  it.each([
    [70, 61, "Your number is 9 points higher."],
    [30, 61, "Your number is 31 points lower."],
    [70, 67, "Your number is 3 points higher."],
    [70, 68, "Close to the same. Your number is 2 points higher."],
    [70, 69, "Close to the same. Your number is 1 point higher."],
    [70, 71, "Close to the same. Your number is 1 point lower."],
    [70, 70, "You and Bain Luck agree."],
  ])("%i%% beside %i%%", (mine, percent, second) => {
    expect(lines({ said: mine, percent, printed: `${percent}%` })).toEqual([
      `You said ${mine}%.`,
      `Bain Luck says ${percent}%.`,
      second,
    ]);
  });

  it("gives a direction and no number of points beside <1% and >99%", () => {
    expect(lines({ said: 10, percent: 0, printed: formatProbability(0.003, { rendered: 0 }) })).toEqual([
      "You said 10%.",
      "Bain Luck says <1%.",
      "Your number is higher.",
    ]);
    expect(lines({ said: 90, percent: 100, printed: formatProbability(0.997, { rendered: 100 }) })).toEqual([
      "You said 90%.",
      "Bain Luck says >99%.",
      "Your number is lower.",
    ]);
  });

  it("gives no number of points there when the whole percent is 1 or 99, as it is during play", () => {
    expect(lines({ said: 10, percent: 1, printed: formatSingleLiveTenths(0.0095)! }).slice(1)).toEqual([
      "Bain Luck says <1%.",
      "Your number is higher.",
    ]);
    expect(lines({ said: 90, percent: 99, printed: formatSingleLiveTenths(0.991)! }).slice(1)).toEqual([
      "Bain Luck says >99%.",
      "Your number is lower.",
    ]);
  });

  it("puts the comparison in the past once the page prints another number", () => {
    expect(lines({}, true)).toEqual([
      "You said 70%.",
      "Bain Luck said 61% then.",
      "Your number was 9 points higher.",
    ]);
    expect(lines({ said: 70, percent: 70, printed: "70%" }, true)[2]).toBe("You and Bain Luck agreed.");
    expect(lines({ said: 70, percent: 71, printed: "71%" }, true)[2]).toBe("Close to the same. Your number was 1 point lower.");
    expect(lines({ said: 10, percent: 0, printed: "<1%" }, true)[2]).toBe("Your number was higher.");
  });
});

describe("what this browser keeps", () => {
  it("keeps one call per page and the newest 20", () => {
    for (let id = 1; id <= 23; id += 1) saveInlineCall({ ...CALL, id });
    saveInlineCall({ ...CALL, id: 23, said: 30 });
    expect(stored()).toHaveLength(20);
    expect(loadInlineCall("event", 23, CALL.subject)?.said).toBe(30);
    expect(loadInlineCall("event", 4, CALL.subject)?.id).toBe(4);
    expect(loadInlineCall("event", 3, CALL.subject)).toBeNull();
  });

  it("does not bring a call back for another page, kind or team", () => {
    saveInlineCall(CALL);
    expect(loadInlineCall("event", 7702, CALL.subject)).toBeNull();
    expect(loadInlineCall("futures", 7701, CALL.subject)).toBeNull();
    expect(loadInlineCall("event", 7701, "Meadowlark Owls")).toBeNull();
    saveInlineCall({ ...CALL, kind: "futures", said: 10 });
    expect(loadInlineCall("event", 7701, CALL.subject)?.said).toBe(70);
  });

  it.each([
    ["a chance no button offers", { said: 71 }],
    ["a number that isn't the one printed", { percent: 40 }],
    ["a print that isn't a percent", { printed: "61% <b>" }],
    ["an open end on a whole number", { percent: 61, printed: ">99%" }],
    ["an open end beside 98%", { percent: 98, printed: ">99%" }],
    ["an open end beside 2%", { percent: 2, printed: "<1%" }],
    ["a percent over 100", { percent: 161, printed: "161%" }],
    ["another kind", { kind: "team" }],
    ["no team", { subject: "" }],
  ])("leaves out a stored call with %s", (_, over) => {
    window.localStorage.setItem(SLOT, JSON.stringify([{ ...CALL, ...over }, null, 7, CALL]));
    expect(loadInlineCall("event", 7701, CALL.subject)).toEqual(CALL);
    window.localStorage.setItem(SLOT, JSON.stringify([{ ...CALL, ...over }]));
    draw();
    expect(said()).toBeNull();
    expect(byId("inline-call-70")).not.toBeNull();
  });

  it.each([[0, "<1%"], [1, "<1%"], [99, ">99%"], [100, ">99%"], [0, "0%"], [1, "1%"], [99, "99%"], [100, "100%"]])(
    "keeps a call compared with %i%% printed as %s",
    (percent, printed) => {
      saveInlineCall({ ...CALL, percent, printed });
      expect(loadInlineCall("event", 7701, CALL.subject)).toEqual({ ...CALL, percent, printed });
    },
  );

  it.each(["{", "{}", "null", '"x"'])("reads %s as nothing kept", (text) => {
    window.localStorage.setItem(SLOT, text);
    expect(loadInlineCall("event", 7701, CALL.subject)).toBeNull();
  });

  it("still answers where storage is blocked", () => {
    jest.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    jest.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    draw();
    tap("inline-call-70");
    expect(said()).toBe("You said 70%. Bain Luck says 61%.");
  });
});

describe("the card", () => {
  it("asks with five labelled buttons, and stores and offers nothing before a tap", () => {
    draw();
    const group = host.querySelector('[role="group"]')!;
    expect(document.getElementById(group.getAttribute("aria-labelledby")!)?.textContent).toBe(
      "What chance would you give Redwood Stags to win?",
    );
    expect(Array.from(group.querySelectorAll("button"), (b) => b.textContent)).toEqual(["10%", "30%", "50%", "70%", "90%"]);
    expect(host.textContent).toContain("One tap. Then see how far you are from Bain Luck.");
    expect(byId("inline-call-play")).toBeNull();
    expect(window.localStorage).toHaveLength(0);
  });

  it("answers in a status line, offers today's cards, and asks the network for nothing", () => {
    const fetcher = jest.spyOn(globalThis, "fetch");
    draw();
    tap("inline-call-70");
    expect(byId("inline-call-said")!.closest('[role="status"]')).not.toBeNull();
    expect([said(), gap()]).toEqual(["You said 70%. Bain Luck says 61%.", "Your number is 9 points higher."]);
    expect(byId("inline-call-play")!.getAttribute("href")).toBe(INLINE_CALL_PLAY_HREF);
    expect(byId("inline-call-play")!.textContent).toContain("Play today's 5 cards");
    expect(host.textContent).toContain("Free. No account.");
    expect(stored()).toEqual([CALL]);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("never rewrites what a call was compared with, and says the older number was then", () => {
    draw();
    tap("inline-call-70");
    draw({ percent: 45, printed: "45%" });
    expect([said(), gap()]).toEqual(["You said 70%. Bain Luck said 61% then.", "Your number was 9 points higher."]);
    // Away and back: the words stay as they are.
    draw();
    expect(said()).toBe("You said 70%. Bain Luck said 61% then.");
    expect(stored()).toEqual([CALL]);
  });

  it("keeps the present tense through a number that came and went while the card was away", () => {
    draw();
    tap("inline-call-70");
    draw({ open: false, percent: 58, printed: "58%" });
    draw();
    expect(said()).toBe("You said 70%. Bain Luck says 61%.");
    // Back with another number, it is the past.
    draw({ open: false, percent: 58, printed: "58%" });
    draw({ percent: 58, printed: "58%" });
    expect(said()).toBe("You said 70%. Bain Luck said 61% then.");
  });

  it("keeps the present tense on a reload that starts with no number yet", () => {
    saveInlineCall(CALL);
    draw({ percent: null, printed: "-" });
    draw();
    expect(said()).toBe("You said 70%. Bain Luck says 61%.");
  });

  it("compares a changed call with the number of that moment", () => {
    draw();
    tap("inline-call-70");
    draw({ percent: 45, printed: "45%" });
    tap("inline-call-change");
    expect(byId("inline-call-70")!.getAttribute("aria-pressed")).toBe("true");
    tap("inline-call-30");
    expect([said(), gap()]).toEqual(["You said 30%. Bain Luck says 45%.", "Your number is 15 points lower."]);
    expect(stored()).toEqual([{ ...CALL, said: 30, percent: 45, printed: "45%" }]);
  });

  it("starts again on another game, with that game's own call and number", () => {
    saveInlineCall({ ...CALL, id: 7702, said: 30, percent: 45, printed: "45%" });
    draw();
    tap("inline-call-70");
    draw({ id: 7702, percent: 45, printed: "45%" });
    expect(said()).toBe("You said 30%. Bain Luck says 45%.");
    draw({ id: 7703 });
    expect(said()).toBeNull();
    expect(byId("inline-call-70")!.getAttribute("aria-pressed")).toBeNull();
  });

  it("moves focus to the card on a tap, back to the last pick on Change, and nowhere on a reload", () => {
    draw();
    tap("inline-call-70");
    expect(document.activeElement).toBe(byId("inline-make-your-call"));
    tap("inline-call-change");
    expect(document.activeElement).toBe(byId("inline-call-70"));
    tap("inline-call-70");

    act(() => root!.unmount());
    root = createRoot(host);
    draw();
    expect(said()).toBe("You said 70%. Bain Luck says 61%.");
    expect(document.activeElement).toBe(document.body);
  });

  it("brings the answer clear of the bars once on a tap, and moves nothing on Change or a reload", () => {
    const moves = jest.fn();
    Element.prototype.scrollIntoView = function (this: Element, how) { moves(this.getAttribute("data-testid"), how); };
    try {
      draw();
      expect(moves).not.toHaveBeenCalled();
      tap("inline-call-70");
      expect(moves.mock.calls).toEqual([["inline-make-your-call", { block: "nearest" }]]);
      // Clear of the header above, and of the tab bar and the privacy notice below.
      expect(byId("inline-make-your-call")!.className).toMatch(
        /(?:^| )scroll-mt-20 scroll-mb-\[calc\(57px\+env\(safe-area-inset-bottom\)\+var\(--consent-banner-height,0px\)\+8px\)\] /,
      );
      tap("inline-call-change");
      draw({ percent: 45, printed: "45%" });
      act(() => root!.unmount());
      root = createRoot(host);
      draw();
      expect(said()).not.toBeNull();
      expect(moves).toHaveBeenCalledTimes(1);
    } finally {
      delete (Element.prototype as Partial<Element>).scrollIntoView;
    }
  });

  it("starts from the server's picture when a call is kept, and then shows the call", () => {
    act(() => root!.unmount());
    host.innerHTML = renderToString(<InlineMakeYourCall {...PROPS} />);
    saveInlineCall(CALL);
    expect(byId("inline-call-70")).not.toBeNull();
    (console.error as jest.Mock).mockClear();
    const mismatch = jest.fn();
    act(() => {
      root = hydrateRoot(host, <InlineMakeYourCall {...PROPS} />, { onRecoverableError: mismatch });
    });
    expect(mismatch).not.toHaveBeenCalled();
    expect(console.error).not.toHaveBeenCalled();
    expect(said()).toBe("You said 70%. Bain Luck says 61%.");
  });

  it("is not there when the page has no live chance to compare with", () => {
    saveInlineCall(CALL);
    draw({ open: false });
    expect(host.innerHTML).toBe("");
    draw({ percent: null, printed: "-" });
    expect(host.innerHTML).toBe("");
  });

  it("keeps its own failure to itself", () => {
    jest.spyOn(console, "error").mockImplementation(() => undefined);
    draw({ subject: { broken: true } as unknown as string });
    expect(byId("inline-make-your-call")).toBeNull();
    expect(host.textContent).toContain("Your call couldn't be shown");
  });

  it("links straight to the cards with its own tag, and not as an ad", () => {
    const query = new URL(INLINE_CALL_PLAY_HREF, "https://example.test");
    expect(query.pathname).toBe("/guess");
    expect(query.searchParams.get("from")).toBe("start");
    expect(isPaidAdLink(query.searchParams)).toBe(false);
    resetDailyFunnelAttributionForTests();
    expect(captureDailyFunnelAttribution(query.search)).toEqual({
      utm_source: "direct", utm_medium: "none", utm_campaign: "none", utm_content: "inline_call",
    });
    resetDailyFunnelAttributionForTests();
  });

  describe("the way on from an answer", () => {
    const way = () => [byId("inline-call-play")?.textContent?.replace("→", ""), byId("inline-call-play")?.getAttribute("href")];
    const AD = "?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=ad_x";
    const played = (phase: string) =>
      window.localStorage.setItem("bainluck_guess_v1:2024-07-15", JSON.stringify({ packId: "2024-07-15", phase }));

    beforeEach(() => {
      resetDailyFunnelAttributionForTests();
      jest.useFakeTimers({ now: new Date("2024-07-15T19:00:00Z") });
    });
    afterEach(() => {
      resetDailyFunnelAttributionForTests();
      jest.useRealTimers();
    });

    it("leaves a paid ad's visit with its ad", () => {
      const ad = captureDailyFunnelAttribution(AD);
      draw();
      tap("inline-call-70");
      expect(way()).toEqual(["Play today's 5 cards", "/guess?from=start"]);
      expect(captureDailyFunnelAttribution(new URL(way()[1]!, "https://example.test").search)).toEqual(ad);
    });

    it.each(["", "?utm_source=reddit&utm_medium=social"])("keeps its own tag on a visit that is not from an ad (%s)", (from) => {
      captureDailyFunnelAttribution(from);
      draw();
      tap("inline-call-70");
      expect(way()).toEqual(["Play today's 5 cards", INLINE_CALL_PLAY_HREF]);
    });

    it("shows someone who has played today their game, on a tap and on a reload", () => {
      played("results");
      draw();
      expect(byId("inline-call-play")).toBeNull();
      tap("inline-call-70");
      expect(way()).toEqual(["See today's game", "/guess?view=today"]);
      act(() => root!.unmount());
      root = createRoot(host);
      draw();
      expect(way()).toEqual(["See today's game", "/guess?view=today"]);
    });

    it("still says Play to someone part way through today's cards", () => {
      played("play");
      draw();
      tap("inline-call-70");
      expect(way()[0]).toBe("Play today's 5 cards");
    });

    it("leaves it out, with its line, where the page has its own", () => {
      draw({ showPlay: false });
      tap("inline-call-70");
      expect([said(), gap()]).toEqual(["You said 70%. Bain Luck says 61%.", "Your number is 9 points higher."]);
      expect(byId("inline-call-change")).not.toBeNull();
      expect(host.querySelector("a")).toBeNull();
      expect(host.textContent).not.toContain("Free. No account.");
    });
  });

  it("keeps every word readable on what is behind it, asking, answered and changing", () => {
    const palette = (tailwindConfig.theme as { extend: { colors: Record<string, Record<string, string>> } }).extend.colors;
    // The nearest colour of that kind, from the element itself up to the card.
    const painted = (from: Element, kind: "text" | "bg"): string => {
      for (let el: Element | null = from; el && el !== host; el = el.parentElement) {
        for (const name of Array.from(el.classList)) {
          const [, family, shade] = name.match(new RegExp(`^${kind}-([a-z]+)-([a-z-]+)$`)) ?? [];
          const hex = family && palette[family]?.[shade];
          if (hex) return hex;
        }
      }
      throw new Error(`no ${kind} colour for ${from.outerHTML}`);
    };
    const read = () => {
      const own = Array.from(host.querySelectorAll("*")).filter((el) =>
        Array.from(el.childNodes).some((node) => node.nodeType === Node.TEXT_NODE && node.textContent?.trim()));
      own.forEach((el) => {
        const [words, behind] = [painted(el, "text"), painted(el, "bg")];
        expect([el.textContent, words, behind, contrastRatio(words, behind)! >= 4.5]).toEqual([el.textContent, words, behind, true]);
      });
      return own.map((el) => el.textContent);
    };
    draw();
    expect(read()).toHaveLength(7);
    tap("inline-call-70");
    expect(read()).toEqual(expect.arrayContaining(["Change", "Play today's 5 cards", "Free. No account."]));
    tap("inline-call-change");
    expect(byId("inline-call-70")!.getAttribute("aria-pressed")).toBe("true");
    expect(read()).toContain("70%");
  });

  it("keeps the site's colours, sizes and words", () => {
    const folder = path.join(process.cwd(), "components/inline-call");
    const source = ["InlineMakeYourCall.tsx", "inlineCall.ts"]
      .map((name) => fs.readFileSync(path.join(folder, name), "utf8"))
      .join("\n");
    expect(source).not.toMatch(
      /\b(?:bg|text|border)-(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|white|black)(?:-\d+|\b)/,
    );
    expect(source).not.toMatch(/text-\[(?:\d|1[01])px\]|bg-accent-success|Math\.round/);
    expect(source).toMatch(/grid-cols-5[^]*prefetch=\{false\}/);
    expect(source).not.toMatch(/\bfetch\(|sendBeacon|trackEvent|document\.cookie/);

    draw();
    const words = [host.textContent ?? ""];
    host.querySelectorAll("button").forEach((button) => expect(button.className).toMatch(/min-h-\[4[48]px\]/));
    tap("inline-call-70");
    words.push(host.textContent ?? "");
    host.querySelectorAll("button, a").forEach((el) => expect(el.className).toMatch(/min-h-\[4[48]px\]/));
    expect(words.join(" ")).not.toMatch(/[—–!]|\b(?:bets?|betting|odds|stakes?|wager|lock(?:ed)?|picks?|blend|price[ds]?|edge|sharp|questions?)\b/i);
  });
});
