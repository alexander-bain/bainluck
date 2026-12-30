/** @jest-environment jsdom */
/**
 * Ruling 924 (#15273): a visitor from our Facebook or Instagram ads is told, on
 * the notice itself, that we tell Meta they played. Nobody else's notice changes.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import ConsentBanner from "@/components/Analytics/ConsentBanner";
import {
  isMetaAdVisit,
  metaNoticeWasShown,
  metaWasAccepted,
  resetMetaAdVisitForTests,
} from "@/lib/metaAdVisit";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const mockSetConsent = jest.fn();
jest.mock("@/components/Analytics/AnalyticsProvider", () => ({
  useAnalyticsContext: () => ({ showConsentBanner: true, setConsent: mockSetConsent, dismissBanner: jest.fn() }),
}));

describe("the privacy notice names Meta to Meta ad visitors", () => {
  let host: HTMLDivElement;
  let root: Root;

  const open = async (search: string) => {
    window.history.replaceState(null, "", `/guess${search}`);
    await act(async () => root.render(<ConsentBanner />));
  };
  const press = async (label: string) => {
    const button = Array.from(host.querySelectorAll("button")).find((b) => b.textContent?.trim() === label);
    await act(async () => button?.click());
  };

  beforeEach(() => {
    localStorage.clear();
    mockSetConsent.mockReset();
    resetMetaAdVisitForTests();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });
  afterEach(async () => {
    await act(async () => root.unmount());
    host.remove();
  });

  it("says so before any tap, to an ad visitor", async () => {
    await open("?utm_source=meta&utm_medium=paid&utm_campaign=x");
    expect(host.querySelector("h3")?.textContent).toContain("We tell Meta you played");
    expect(host.textContent).toContain("we also tell Meta when you play your fifth card, unless you press Decline");
    expect(metaNoticeWasShown()).toBe(true);
  });

  it("keeps the usual notice for everyone else", async () => {
    await open("");
    expect(host.querySelector("h3")?.textContent).toContain("Privacy");
    expect(host.textContent).not.toContain("Meta");
    expect(metaNoticeWasShown()).toBe(false);
  });

  it("explains the ads part in Details and no longer says it is unused", async () => {
    await open("");
    await press("Details");
    expect(host.textContent).toContain("we tell Meta when you play your fifth card");
    expect(host.textContent).not.toContain("Not currently used");
    expect(host.textContent).not.toContain("don't currently use marketing cookies");
  });

  it("remembers an Accept under these words, and not a Decline", async () => {
    await open("?utm_source=meta&utm_medium=paid");
    await press("Decline");
    expect(metaWasAccepted()).toBe(false);
    await press("Accept");
    expect(metaWasAccepted()).toBe(true);
    expect(mockSetConsent).toHaveBeenLastCalledWith("all");
  });

  it("does not take an ordinary Accept as a yes to telling Meta", async () => {
    await open("");
    await press("Accept");
    expect(mockSetConsent).toHaveBeenLastCalledWith("all");
    expect(metaWasAccepted()).toBe(false);
  });

  it("takes an Accept with Details open, where Meta is named", async () => {
    await open("");
    await press("Details");
    await press("Accept");
    expect(metaWasAccepted()).toBe(true);
  });

  it("explains how to stop it with a button that every screen size shows", async () => {
    await open("?utm_source=meta&utm_medium=paid");
    await press("Details");
    const panel = host.querySelector('[data-testid="consent-details-panel"]')?.textContent ?? "";
    expect(panel).toContain("Press Decline before then");
    expect(panel).not.toContain("Analytics only");
  });

  it("counts only paid links from Facebook or Instagram", () => {
    expect(isMetaAdVisit("?utm_source=meta&utm_medium=paid_social")).toBe(true);
    expect(isMetaAdVisit("?utm_source=instagram&utm_medium=paid")).toBe(true);
    expect(isMetaAdVisit("?utm_source=reddit&utm_medium=paid")).toBe(false);
    expect(isMetaAdVisit("?utm_source=meta")).toBe(false);
    expect(isMetaAdVisit("?utm_source=share&utm_medium=friend")).toBe(false);
    expect(isMetaAdVisit("")).toBe(false);
  });
});
