/** @jest-environment jsdom */
// The "Get the app" line under an ad visitor's five-card score (#15273). Every tag here is made up.
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { appStoreLinkOpens, FiveCardAppLink } from "@/app/guess/FiveCardAppLink";
import { APP_STORE_CAMPAIGNS, appStoreCampaignUrl } from "@/lib/brandCopy";
import { captureDailyFunnelAttribution, resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148";
const IN_FACEBOOK = `${IPHONE} [FBAN/FBIOS;FBAV/500.0.0.0;FBDV/iPhone15,2;FBSV/18.5]`;
const IN_INSTAGRAM = `${IPHONE} Instagram 400.0.0.0 (iPhone15,2; iOS 18_5; en_US)`;
const ANDROID_IN_FACEBOOK =
  "Mozilla/5.0 (Linux; Android 15; Pixel 9; wv) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36 [FB_IAB/FB4A;FBAV/500.0.0.0;]";
const ROUND = "2025-11-18";

describe("#15273: the way back tomorrow under the five-card score", () => {
  const realFetch = globalThis.fetch;
  const realObserver = globalThis.IntersectionObserver;
  let host: HTMLDivElement;
  let root: Root | null = null;
  let agent: jest.SpyInstance;

  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
  const steps = () => jest.mocked(globalThis.fetch).mock.calls.map(([, init]) => JSON.parse(String(init?.body)));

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
    globalThis.fetch = jest.fn(async () => ({ ok: true, status: 202 }) as Response) as typeof fetch;
    host = document.body.appendChild(document.createElement("div"));
  });

  afterEach(async () => {
    await act(async () => root?.unmount());
    root = null;
    host.remove();
    agent.mockRestore();
    globalThis.fetch = realFetch;
    globalThis.IntersectionObserver = realObserver;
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

  it("counts it as seen only once it is on the screen", async () => {
    let onChange: IntersectionObserverCallback = () => {};
    const disconnect = jest.fn();
    globalThis.IntersectionObserver = jest.fn((callback: IntersectionObserverCallback) => {
      onChange = callback;
      return { observe: jest.fn(), disconnect };
    }) as unknown as typeof IntersectionObserver;
    const report = (isIntersecting: boolean) =>
      act(async () => onChange([{ isIntersecting } as IntersectionObserverEntry], {} as IntersectionObserver));

    await show(IPHONE);
    await report(false);
    expect(steps()).toEqual([]);
    await report(true);
    expect(steps().map((event) => event.step)).toEqual(["five_card_app_seen"]);
    expect(disconnect).toHaveBeenCalled();
  });

  it("counts nothing on an earlier day's cards", async () => {
    await show(IPHONE, false);
    await tap();
    expect(steps()).toEqual([]);
  });
});
