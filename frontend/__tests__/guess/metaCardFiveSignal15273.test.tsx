/** @jest-environment jsdom */
/** Ruling 924 (#15273): who Meta hears about, what it is sent, and that /privacy says so first. */
import { execSync } from "child_process";
import { readFileSync } from "fs";
import { join } from "path";

const AD = "?utm_source=meta&utm_medium=paid&utm_campaign=x&fbclid=abc";
type Calls = { fbq?: { queue: unknown[][]; disablePushState: boolean }; _fbq?: unknown };

function setup(opts: { search?: string; stored?: string; accepted?: boolean; notice?: boolean } = {}) {
  jest.resetModules();
  localStorage.clear();
  document.head.innerHTML = "";
  delete (window as unknown as Calls).fbq;
  delete (window as unknown as Calls)._fbq;
  window.history.replaceState(null, "", `/guess${opts.search ?? AD}`);
  if (opts.stored) localStorage.setItem("bainluck_consent", opts.stored);
  /* eslint-disable @typescript-eslint/no-var-requires */
  const visit = require("@/lib/metaAdVisit") as typeof import("@/lib/metaAdVisit");
  if (opts.accepted) visit.rememberMetaAccepted();
  if (opts.notice ?? true) visit.noteMetaNoticeShown();
  return require("@/lib/metaSignal") as typeof import("@/lib/metaSignal");
  /* eslint-enable @typescript-eslint/no-var-requires */
}
const scripts = () => Array.from(document.head.querySelectorAll("script")).map((s) => s.src);
const browserSays = (key: string, value: unknown) =>
  Object.defineProperty(navigator, key, { value, configurable: true });

describe("telling Meta about card 5", () => {
  afterEach(() => {
    browserSays("globalPrivacyControl", undefined);
    browserSays("doNotTrack", null);
    delete process.env.NEXT_PUBLIC_META_SIGNAL;
  });

  it("sends one event, once, with no details and no page view", () => {
    const m = setup();
    expect(m.tellMetaCardFivePlayed()).toBe(true);
    expect(m.tellMetaCardFivePlayed()).toBe(false);
    const fbq = (window as unknown as Calls).fbq!;
    expect(fbq.queue).toEqual([
      ["set", "autoConfig", false, m.META_DATASET_ID],
      ["init", m.META_DATASET_ID],
      ["trackSingle", m.META_DATASET_ID, "ViewContent"],
    ]);
    expect(fbq.disablePushState).toBe(true);
    expect(scripts()).toEqual(["https://connect.facebook.net/en_US/fbevents.js"]);
  });

  it.each([
    ["declined", { stored: "none" }],
    ["chose Analytics only", { stored: "analytics" }],
    ["accepted before the notice named Meta", { stored: "all" }],
    ["was never shown the notice", { notice: false }],
    ["came from a Reddit ad", { search: "?utm_source=reddit&utm_medium=paid" }],
    ["came from a friend's link", { search: "?utm_source=share&utm_medium=friend" }],
    ["just opened the site", { search: "" }],
    ["is one of our own test browsers", { search: `${AD}&bl_lab=audit` }],
  ])("loads and sends nothing for someone who %s", (_who, opts) => {
    expect(setup(opts).tellMetaCardFivePlayed()).toBe(false);
    expect((window as unknown as Calls).fbq).toBeUndefined();
    expect(scripts()).toEqual([]);
  });

  it.each([
    ["globalPrivacyControl", true],
    ["doNotTrack", "1"],
  ])("respects the browser's %s", (key, value) => {
    const m = setup({ stored: "all", accepted: true });
    browserSays(key, value);
    expect(m.tellMetaCardFivePlayed()).toBe(false);
    expect(scripts()).toEqual([]);
  });

  it("counts an Accept given under the new words", () => {
    expect(setup({ stored: "all", accepted: true, notice: false }).tellMetaCardFivePlayed()).toBe(true);
  });

  it("stops when the switch is off", () => {
    const m = setup();
    process.env.NEXT_PUBLIC_META_SIGNAL = "off";
    expect(m.tellMetaCardFivePlayed()).toBe(false);
    expect(scripts()).toEqual([]);
  });

  it("is on /privacy for as long as an id is set", () => {
    const m = setup();
    const page = readFileSync(join(process.cwd(), "app/privacy/page.tsx"), "utf8").replace(/\s+/g, " ");
    if (m.META_DATASET_ID) expect(page).toContain("we tell Meta when you play your fifth card");
  });

  it("is the only place Meta's code can come from", () => {
    const hits = execSync("grep -rlE 'fbevents|facebook\\.com/tr' app components hooks lib || true", {
      cwd: process.cwd(),
      encoding: "utf8",
    });
    expect(hits.trim().split("\n")).toEqual(["lib/metaSignal.ts"]);
  });
});
