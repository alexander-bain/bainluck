/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

const mockFetchTypeahead = jest.fn();
const mockFetchSearchCompletions = jest.fn();

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn() }),
  usePathname: () => "/",
}));

jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: jest.fn() }),
}));

jest.mock("@/lib/api", () => ({
  fetchTypeahead: (...args: unknown[]) => mockFetchTypeahead(...args),
  fetchSearchCompletions: (...args: unknown[]) => mockFetchSearchCompletions(...args),
  fetchTrendingSearches: jest.fn().mockResolvedValue({ queries: [] }),
}));

import SearchBar from "@/components/SearchBar";
import MobileSearchOverlay from "@/components/MobileSearchOverlay";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushMicrotasks(): Promise<void> {
  for (let i = 0; i < 8; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

function setInputValue(input: HTMLInputElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

describe("840: D follow-up (#16041) — stale completions cleared on query change / error", () => {
  let host: HTMLDivElement;

  beforeEach(() => {
    jest.useFakeTimers();
    host = document.createElement("div");
    document.body.appendChild(host);
    mockFetchTypeahead.mockReset();
    mockFetchSearchCompletions.mockReset();
  });

  afterEach(() => {
    jest.useRealTimers();
    document.body.innerHTML = "";
  });

  it.each([
    {
      name: "SearchBar",
      renderEl: () => <SearchBar />,
      getInput: (container: HTMLElement) => container.querySelector("input") as HTMLInputElement,
      getPortal: () => host,
    },
    {
      name: "MobileSearchOverlay",
      renderEl: () => <MobileSearchOverlay isOpen onClose={jest.fn()} />,
      getInput: () => document.body.querySelector('input[type="text"], input:not([type]), input') as HTMLInputElement,
      getPortal: () => document.body,
    },
  ])("$name drops prior query completions when new query completions return 503", async ({ renderEl, getInput, getPortal }) => {
    mockFetchTypeahead.mockImplementation(async (q: string) => {
      if (q === "ta") {
        return {
          suggestions: [{ type: "team", text: "Tavora FC", sport_key: "soccer_epl", team_slug: "tavora-fc" }],
          collections: [],
        };
      }
      return {
        suggestions: [{ type: "team", text: "Xylo Rovers", sport_key: "soccer_epl", team_slug: "xylo-rovers" }],
        collections: [],
      };
    });

    mockFetchSearchCompletions.mockImplementation(async (q: string) => {
      if (q === "ta") {
        return {
          completions: [
            { text: "Tavora Alpha", type: "futures", market_id: 101 },
            { text: "Tavora Beta", type: "futures", market_id: 102 },
            { text: "Tavora Gamma", type: "event", event_id: 103, sport_key: "soccer_epl" },
          ],
        };
      }
      throw new Error("HTTP 503 Service Unavailable");
    });

    const root = createRoot(host);
    await act(async () => {
      root.render(renderEl());
    });
    await flushMicrotasks();

    const input = getInput(host);
    await act(async () => {
      input.focus();
      setInputValue(input, "ta");
    });
    await act(async () => {
      jest.advanceTimersByTime(250);
    });
    await flushMicrotasks();

    const portal = getPortal();
    expect(portal.textContent).toContain("Tavora FC");
    expect(portal.textContent).toContain("Tavora Alpha");
    expect(portal.textContent).toContain("Tavora Beta");
    expect(portal.textContent).toContain("Tavora Gamma");

    // Replace with "xy" where suggestions succeed but completions fail with 503
    await act(async () => {
      setInputValue(input, "xy");
    });
    await act(async () => {
      jest.advanceTimersByTime(250);
    });
    await flushMicrotasks();

    expect(portal.textContent).toContain("Xylo Rovers");
    expect(portal.textContent).not.toContain("Tavora Alpha");
    expect(portal.textContent).not.toContain("Tavora Beta");
    expect(portal.textContent).not.toContain("Tavora Gamma");
    expect(portal.querySelector('[data-testid="search-completions"]')).toBeNull();

    await act(async () => {
      root.unmount();
    });
  });

  it.each([
    {
      name: "SearchBar",
      renderEl: () => <SearchBar />,
      getInput: (container: HTMLElement) => container.querySelector("input") as HTMLInputElement,
      getPortal: () => host,
    },
    {
      name: "MobileSearchOverlay",
      renderEl: () => <MobileSearchOverlay isOpen onClose={jest.fn()} />,
      getInput: () => document.body.querySelector('input[type="text"], input:not([type]), input') as HTMLInputElement,
      getPortal: () => document.body,
    },
  ])("$name immediately clears prior completions on first keystroke while typing every 90ms", async ({ renderEl, getInput, getPortal }) => {
    mockFetchTypeahead.mockResolvedValue({
      suggestions: [{ type: "team", text: "Tavora FC", sport_key: "soccer_epl", team_slug: "tavora-fc" }],
      collections: [],
    });
    mockFetchSearchCompletions.mockResolvedValue({
      completions: [
        { text: "Tavora Alpha", type: "futures", market_id: 101 },
        { text: "Tavora Beta", type: "futures", market_id: 102 },
        { text: "Tavora Gamma", type: "event", event_id: 103, sport_key: "soccer_epl" },
      ],
    });

    const root = createRoot(host);
    await act(async () => {
      root.render(renderEl());
    });
    await flushMicrotasks();

    const input = getInput(host);
    await act(async () => {
      input.focus();
      setInputValue(input, "ta");
    });
    await act(async () => {
      jest.advanceTimersByTime(250);
    });
    await flushMicrotasks();

    const portal = getPortal();
    expect(portal.textContent).toContain("Tavora Alpha");

    // Type ten letters 90ms apart (faster than 150ms/200ms debounce): old completions disappear immediately on step 1 and stay hidden
    let next = "ta";
    for (let i = 0; i < 10; i += 1) {
      next += "z";
      await act(async () => {
        setInputValue(input, next);
      });
      await act(async () => {
        jest.advanceTimersByTime(90);
      });
      expect(portal.textContent).not.toContain("Tavora Alpha");
      expect(portal.querySelector('[data-testid="search-completions"]')).toBeNull();
    }

    await act(async () => {
      root.unmount();
    });
  });

  it.each([
    {
      name: "SearchBar",
      renderEl: () => <SearchBar />,
      getInput: (container: HTMLElement) => container.querySelector("input") as HTMLInputElement,
      getPortal: () => host,
    },
    {
      name: "MobileSearchOverlay",
      renderEl: () => <MobileSearchOverlay isOpen onClose={jest.fn()} />,
      getInput: () => document.body.querySelector('input[type="text"], input:not([type]), input') as HTMLInputElement,
      getPortal: () => document.body,
    },
  ])("$name clears old team suggestions as well as completions at 55ms on prefix switch or delete to 1 char (#16080 follow-up)", async ({ renderEl, getInput, getPortal }) => {
    mockFetchTypeahead.mockResolvedValue({
      suggestions: [{ type: "team", text: "Tavora FC", sport_key: "soccer_epl", team_slug: "tavora-fc" }],
      collections: [],
    });
    mockFetchSearchCompletions.mockResolvedValue({
      completions: [{ text: "Tavora Alpha", type: "futures", market_id: 101 }],
    });

    const root = createRoot(host);
    await act(async () => {
      root.render(renderEl());
    });
    await flushMicrotasks();

    const input = getInput(host);
    await act(async () => {
      setInputValue(input, "ta");
    });
    await act(async () => {
      jest.advanceTimersByTime(250);
    });
    await flushMicrotasks();

    const portal = getPortal();
    expect(portal.textContent).toContain("Tavora FC");
    expect(portal.textContent).toContain("Tavora Alpha");

    // Prefix switch at 55ms: old team and completion must both disappear immediately
    await act(async () => {
      setInputValue(input, "xy");
    });
    await act(async () => {
      jest.advanceTimersByTime(55);
    });
    expect(portal.textContent).not.toContain("Tavora FC");
    expect(portal.textContent).not.toContain("Tavora Alpha");

    // Wait for "xy" response, then delete back to 1 character and confirm old team disappears immediately at 55ms
    await act(async () => {
      jest.advanceTimersByTime(250);
    });
    await flushMicrotasks();
    expect(portal.textContent).toContain("Tavora FC");

    await act(async () => {
      setInputValue(input, "x");
    });
    await act(async () => {
      jest.advanceTimersByTime(55);
    });
    expect(portal.textContent).not.toContain("Tavora FC");
    expect(portal.textContent).not.toContain("Tavora Alpha");

    await act(async () => {
      root.unmount();
    });
  });
});
