/** @jest-environment jsdom */

import React, { act } from "react";
import { createRoot, Root } from "react-dom/client";
import type { PoliticsData } from "@/lib/api";

jest.mock("swr", () => ({
  __esModule: true,
  default: () => ({ data: payload, error: undefined }),
}));
jest.mock("@/hooks", () => ({
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
}));

import PoliticsPage from "@/app/politics/page";

let payload: PoliticsData;
let root: Root;
let host: HTMLDivElement;

// #11949: a phone opens on the redesign, and the map is in both designs.
const DESIGNS = [["older page", false], ["phone redesign", true]] as const;

function renderPage(phone: boolean) {
  window.matchMedia = (() => ({ matches: phone })) as unknown as typeof window.matchMedia;
  act(() => root.render(<PoliticsPage />));
  expect(host.querySelector('[data-testid="politics-atlas-view"]') !== null).toBe(phone);
}

function stateButton(label: string): HTMLButtonElement {
  const button = Array.from(host.querySelectorAll("button")).find((b) => b.getAttribute("aria-label") === label);
  if (!button) throw new Error(`Missing state button ${label}`);
  return button;
}

beforeEach(() => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  payload = {
    total_markets: 1,
    updated_at: "2026-11-02T18:00:00+00:00",
    themes: {
      presidential: {
        count: 0, headline_q: null, candidates: [], has_dual_source: false,
        kalshi_market_id: null, poly_market_id: null, side_markets: [],
      },
      congressional: {
        count: 1, markets: [], chamber_control: { senate: null, house: null },
        senate_map: { AK: 97.4 },
      },
      gubernatorial: { count: 0, markets: [] },
      policy: { count: 0, markets: [] },
      scotus: { count: 0, markets: [] },
      international: { count: 0, markets: [] },
      other: { count: 0, markets: [] },
    },
    cross_source: [], by_source: { kalshi: 1, polymarket: 0 },
  };
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

test.each(DESIGNS)("%s: one-state copy and a touch selection reveal the state's served probability", (_design, phone) => {
  renderPage(phone);
  expect(host.textContent).toContain("1 state with Senate race data · Select a state for detail");
  expect(host.textContent).not.toContain("Hover for detail");
  act(() => stateButton("AK, 97% Democratic probability").click());
  expect(host.textContent).toContain("AK — Dem prob 97%");
  expect(stateButton("ME, no race data").disabled).toBe(true);
});

test.each(DESIGNS)("%s: keyboard focus reveals detail and multiple states use plural copy", (_design, phone) => {
  payload.themes.congressional!.senate_map = { AK: 97.4, ME: 62, NH: 99.6 };
  renderPage(phone);
  act(() => stateButton("ME, 62% Democratic probability").focus());
  expect(host.textContent).toContain("ME — Dem prob 62%");
  expect(host.textContent).toContain("3 states with Senate race data · Select a state for detail");
  stateButton("NH, >99% Democratic probability"); // a near-certain race is not a certain one
});

test.each(DESIGNS)("%s: a retired map renders no empty grid", (_design, phone) => {
  payload.themes.congressional!.senate_map = null;
  renderPage(phone);
  expect(host.textContent).not.toContain("Senate races by state");
  expect(host.querySelector("button[aria-label*='no race data']")).toBeNull();
});
