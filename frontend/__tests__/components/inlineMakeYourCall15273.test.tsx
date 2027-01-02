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
import { formatProbability } from "@/lib/api";
import { isPaidAdLink } from "@/lib/guess/adLink";
import {
  captureDailyFunnelAttribution,
  resetDailyFunnelAttributionForTests,
} from "@/lib/guess/dailyFunnelAttribution";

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
    [70, 61, "You're 9 points higher on Redwood Stags."],
    [30, 61, "You're 31 points lower on Redwood Stags."],
    [70, 67, "You're 3 points higher on Redwood Stags."],
    [70, 68, "Close to the same. You're 2 points higher on Redwood Stags."],
    [70, 69, "Close to the same. You're 1 point higher on Redwood Stags."],
    [70, 71, "Close to the same. You're 1 point lower on Redwood Stags."],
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
      "You're higher on Redwood Stags.",
    ]);
    expect(lines({ said: 90, percent: 100, printed: formatProbability(0.997, { rendered: 100 }) })).toEqual([
      "You said 90%.",
      "Bain Luck says >99%.",
      "You're lower on Redwood Stags.",
    ]);
  });

  it("puts the comparison in the past once the page prints another number", () => {
    expect(lines({}, true)).toEqual([
      "You said 70%.",
      "Bain Luck said 61% then.",
      "You were 9 points higher on Redwood Stags.",
    ]);
    expect(lines({ said: 70, percent: 70, printed: "70%" }, true)[2]).toBe("You and Bain Luck agreed.");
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
      "What chance would you give Redwood Stags?",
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
    expect([said(), gap()]).toEqual(["You said 70%. Bain Luck says 61%.", "You're 9 points higher on Redwood Stags."]);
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
    expect([said(), gap()]).toEqual(["You said 70%. Bain Luck said 61% then.", "You were 9 points higher on Redwood Stags."]);
    // Away and back: the words stay as they are.
    draw();
    expect(said()).toBe("You said 70%. Bain Luck said 61% then.");
    expect(stored()).toEqual([CALL]);
  });

  it("compares a changed call with the number of that moment", () => {
    draw();
    tap("inline-call-70");
    draw({ percent: 45, printed: "45%" });
    tap("inline-call-change");
    expect(byId("inline-call-70")!.getAttribute("aria-pressed")).toBe("true");
    tap("inline-call-30");
    expect([said(), gap()]).toEqual(["You said 30%. Bain Luck says 45%.", "You're 15 points lower on Redwood Stags."]);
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
