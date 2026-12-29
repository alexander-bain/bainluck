/** @jest-environment jsdom */
// The "Get the app" line under an ad visitor's five-card score, and "Remind me tomorrow" where the app
// is not offered (#15273). Every tag here is made up.
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { appStoreLinkOpens, FiveCardAppLink } from "@/app/guess/FiveCardAppLink";
import { FiveCardRemindMe } from "@/app/guess/FiveCardRemindMe";
import { APP_STORE_CAMPAIGNS, appStoreCampaignUrl } from "@/lib/brandCopy";
import {
  captureDailyFunnelAttribution,
  recordDailyFunnelStep,
  resetDailyFunnelAttributionForTests,
} from "@/lib/guess/dailyFunnelAttribution";
import { remindHref } from "@/lib/guess/remindTomorrow";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148";
const IN_FACEBOOK = `${IPHONE} [FBAN/FBIOS;FBAV/500.0.0.0;FBDV/iPhone15,2;FBSV/18.5]`;
const IN_INSTAGRAM = `${IPHONE} Instagram 400.0.0.0 (iPhone15,2; iOS 18_5; en_US)`;
const ANDROID_IN_FACEBOOK =
  "Mozilla/5.0 (Linux; Android 15; Pixel 9; wv) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36 [FB_IAB/FB4A;FBAV/500.0.0.0;]";
const ROUND = "2025-11-18";

describe("#15273: the way back tomorrow under the five-card score", () => {
  const realFetch = globalThis.fetch;
  const realRect = Element.prototype.getBoundingClientRect;
  const realHeight = window.innerHeight;
  let host: HTMLDivElement;
  let root: Root | null = null;
  let agent: jest.SpyInstance;
  /** Where things are on the screen, by bar or test id. Anything not listed has no size. */
  let layout: Record<string, [number, number]>;

  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
  const steps = () => jest.mocked(globalThis.fetch).mock.calls.map(([, init]) => JSON.parse(String(init?.body)));

  const seen = () => steps().filter((event) => event.step === "five_card_app_seen").length;

  /** A 375 by 553 phone: the privacy banner from 446, the tab bar from 496. */
  function shortPhone(): { banner: HTMLElement } {
    Object.defineProperty(window, "innerHeight", { configurable: true, value: 553 });
    const bar = (tag: string, name: string) => {
      const el = document.body.appendChild(document.createElement(tag));
      el.setAttribute("data-bar", name);
      el.style.position = "fixed";
      return el;
    };
    bar("nav", "tabs").setAttribute("aria-label", "Mobile navigation");
    const banner = bar("div", "banner");
    banner.setAttribute("data-testid", "consent-banner");
    layout = { ...layout, tabs: [496, 553], banner: [446, 496] };
    return { banner };
  }

  const linkAt = (top: number) => {
    layout = { ...layout, "five-card-app-link": [top, top + 44] };
  };
  const scroll = () => act(async () => void window.dispatchEvent(new Event("scroll")));
  /** What the banner writes on the root element, as in `ConsentBanner.tsx`. */
  const bannerHeight = (height: string) =>
    act(async () => document.documentElement.style.setProperty("--consent-banner-height", height));

  async function show(userAgent: string, isToday = true): Promise<void> {
    agent.mockReturnValue(userAgent);
    root = createRoot(host);
    await act(async () => root?.render(<FiveCardAppLink roundKey={ROUND} isToday={isToday} />));
  }

  async function tap(): Promise<void> {
    const link = find("five-card-app-link");
    if (!link) throw new Error("Nothing to tap");
    link.addEventListener("click", (event) => event.preventDefault());
    await act(async () => link.click());
  }

  beforeEach(() => {
    agent = jest.spyOn(window.navigator, "userAgent", "get");
    resetDailyFunnelAttributionForTests();
    captureDailyFunnelAttribution("?utm_source=meta&utm_medium=paid&utm_campaign=made_up&utm_content=ad_a", 390);
    // The score screen counts itself as the player reaches it, before this line is drawn.
    globalThis.fetch = jest.fn(async () => ({ ok: true, status: 202 }) as Response) as typeof fetch;
    recordDailyFunnelStep("five_card_result", { roundKey: ROUND });
    jest.mocked(globalThis.fetch).mockClear();
    layout = {};
    Element.prototype.getBoundingClientRect = function (this: Element) {
      const name = this.getAttribute("data-bar") ?? this.getAttribute("data-testid") ?? "";
      const [top, bottom] = layout[name] ?? [0, 0];
      const width = bottom > top ? 300 : 0;
      return { top, bottom, left: 0, right: width, width, height: bottom - top, x: 0, y: top, toJSON: () => ({}) } as DOMRect;
    };
    host = document.body.appendChild(document.createElement("div"));
  });

  afterEach(async () => {
    await act(async () => root?.unmount());
    root = null;
    host.remove();
    agent.mockRestore();
    globalThis.fetch = realFetch;
    Element.prototype.getBoundingClientRect = realRect;
    Object.defineProperty(window, "innerHeight", { configurable: true, value: realHeight });
    document.querySelectorAll("[data-bar]").forEach((bar) => bar.remove());
    document.documentElement.removeAttribute("style");
    resetDailyFunnelAttributionForTests();
  });

  it("shows only where the App Store link opens", () => {
    expect(appStoreLinkOpens({ userAgent: IPHONE })).toBe(true);
    expect(appStoreLinkOpens({ userAgent: IN_FACEBOOK })).toBe(true);
    expect(appStoreLinkOpens({ userAgent: IN_INSTAGRAM })).toBe(false);
    expect(appStoreLinkOpens({ userAgent: ANDROID_IN_FACEBOOK })).toBe(false);
  });

  it("is one line with a link to the app, in the same tab, under a campaign of its own", async () => {
    await show(IN_FACEBOOK);
    expect(find("five-card-app")?.textContent).toBe("Get the app. It tells you when a new game is ready.");
    const link = find("five-card-app-link");
    expect(link?.getAttribute("href")).toBe(appStoreCampaignUrl(APP_STORE_CAMPAIGNS.fiveCardGetTheApp));
    expect(link?.getAttribute("href")).toContain("ct=web-five-card-get-the-app");
    expect(link?.getAttribute("target")).toBeNull();
    expect(host.querySelector("button")).toBeNull();
  });

  test.each([
    ["Instagram on an iPhone", IN_INSTAGRAM],
    ["an Android phone", ANDROID_IN_FACEBOOK],
  ])("draws and counts nothing in %s", async (_where, userAgent) => {
    await show(userAgent);
    expect(host.textContent).toBe("");
    expect(steps()).toEqual([]);
  });

  it("counts a tap once, on the ad's own row, and sends nothing about the browser", async () => {
    linkAt(300);
    await show(IN_FACEBOOK);
    await tap();
    await tap();
    expect(steps()).toEqual(
      ["five_card_app_seen", "five_card_app_tap"].map((step) => ({
        step,
        utm_source: "meta",
        utm_medium: "paid",
        utm_campaign: "made_up",
        utm_content: "ad_a",
        device_class: "mobile",
      })),
    );
  });

  it("is not seen while the privacy banner covers it, and counts once when the banner goes", async () => {
    const { banner } = shortPhone();
    linkAt(446);
    await show(IN_FACEBOOK);
    expect(seen()).toBe(0);
    // The banner says it is still there, at another height: still covered.
    await bannerHeight("49px");
    expect(seen()).toBe(0);

    banner.remove();
    await bannerHeight("0px");
    expect(seen()).toBe(1);
  });

  it("is not seen under the tab bar either, and counts once however often it comes back", async () => {
    shortPhone().banner.remove();
    linkAt(496);
    await show(IN_FACEBOOK);
    expect(seen()).toBe(0);
    // 43 of its 44 pixels are not all of it.
    linkAt(453);
    await scroll();
    expect(seen()).toBe(0);
    linkAt(416);
    await scroll();
    expect(seen()).toBe(1);
    for (const top of [520, 416]) {
      linkAt(top);
      await scroll();
    }
    await act(async () => root?.unmount());
    await show(IN_FACEBOOK);
    expect(seen()).toBe(1);
  });

  it("is seen straight away where it starts clear", async () => {
    shortPhone();
    linkAt(300);
    await show(IPHONE);
    expect(seen()).toBe(1);
  });

  it("stops looking once the score screen is gone", async () => {
    shortPhone();
    linkAt(446);
    await show(IN_FACEBOOK);
    await act(async () => root?.unmount());
    linkAt(300);
    await scroll();
    expect(seen()).toBe(0);
  });

  it("counts a tap on a link still partly covered as seen too, and neither again later", async () => {
    shortPhone();
    // 34 of its 44 pixels show: the words can be read and tapped.
    linkAt(412);
    await show(IN_FACEBOOK);
    expect(seen()).toBe(0);
    await tap();
    expect(steps().map((event) => event.step)).toEqual(["five_card_app_seen", "five_card_app_tap"]);
    linkAt(300);
    await scroll();
    await tap();
    expect(steps()).toHaveLength(2);
  });

  it("is not seen again on a score that a reload brought back, unless it is tapped there", async () => {
    // What a reload leaves behind: nothing counted yet in this page.
    resetDailyFunnelAttributionForTests();
    linkAt(300);
    await show(IN_FACEBOOK);
    await scroll();
    expect(seen()).toBe(0);
    await tap();
    expect(steps().map((event) => event.step)).toEqual(["five_card_app_seen", "five_card_app_tap"]);
  });

  describe("Remind me tomorrow", () => {
    // Noon Pacific on the game's own day: only the clock is set, so React still runs by itself.
    beforeEach(() => {
      jest.useFakeTimers({
        doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
        now: new Date("2025-11-18T20:00:00Z"),
      });
    });
    afterEach(() => jest.useRealTimers());

    async function showBoth(userAgent: string, isToday = true): Promise<void> {
      agent.mockReturnValue(userAgent);
      root = createRoot(host);
      await act(async () =>
        root?.render(
          <>
            <FiveCardAppLink roundKey={ROUND} isToday={isToday} />
            <FiveCardRemindMe roundKey={ROUND} isToday={isToday} />
          </>,
        ),
      );
    }
    const remindAt = (top: number) => {
      layout = { ...layout, "five-card-remind-link": [top, top + 44] };
    };
    async function tapReminder(): Promise<void> {
      const link = find("five-card-remind-link")!;
      link.addEventListener("click", (event) => event.preventDefault());
      await act(async () => link.click());
    }

    test.each([
      ["Facebook on an iPhone", IN_FACEBOOK, true, false],
      ["Safari on an iPhone", IPHONE, true, false],
      ["Instagram on an iPhone", IN_INSTAGRAM, false, true],
      ["Facebook on Android", ANDROID_IN_FACEBOOK, false, true],
      ["Windows", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36", false, false],
    ])("%s gets one of the two lines at most", async (_where, userAgent, app, remind) => {
      await showBoth(userAgent);
      expect(find("five-card-app") !== null).toBe(app);
      expect(find("five-card-remind") !== null).toBe(remind);
    });

    it("is one line with a link to a filled-in calendar, in the same tab", async () => {
      await showBoth(ANDROID_IN_FACEBOOK);
      expect(find("five-card-remind")?.textContent).toBe("Remind me tomorrow. Puts a 9 AM note in your calendar.");
      const link = find("five-card-remind-link");
      expect(link?.getAttribute("href")).toBe(remindHref("android", "2025-11-19"));
      expect(link?.getAttribute("target")).toBeNull();
      expect(host.querySelector("button")).toBeNull();
    });

    it("counts a view once it is clear of the bars, and a tap, under names of its own", async () => {
      shortPhone();
      remindAt(446);
      await showBoth(IN_INSTAGRAM);
      expect(steps()).toEqual([]);
      remindAt(366);
      await scroll();
      expect(steps().map((event) => event.step)).toEqual(["five_card_remind_seen"]);
      await tapReminder();
      await tapReminder();
      expect(steps().map((event) => event.step)).toEqual(["five_card_remind_seen", "five_card_remind_tap"]);
      expect(steps().at(-1)).toEqual({
        step: "five_card_remind_tap",
        utm_source: "meta",
        utm_medium: "paid",
        utm_campaign: "made_up",
        utm_content: "ad_a",
        device_class: "mobile",
      });
    });

    it("counts nothing on an earlier day's cards", async () => {
      remindAt(300);
      await showBoth(ANDROID_IN_FACEBOOK, false);
      await tapReminder();
      expect(steps()).toEqual([]);
    });
  });

  it("counts nothing on an earlier day's cards", async () => {
    linkAt(300);
    await show(IPHONE, false);
    await tap();
    expect(steps()).toEqual([]);
  });
});
