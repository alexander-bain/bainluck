/** @jest-environment jsdom */
/**
 * #15315 Step 1 / Call 269 — Minus one and plus one buttons beside every slider
 * on the website's Rodeo and Showdown, matching the Daily's Dial buttons.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({
    user: null,
    isLoading: false,
    isAuthenticated: false,
    isAuthAvailable: false,
    authError: null,
    signInWithGoogle: jest.fn(),
    signInWithApple: jest.fn(),
    signOut: jest.fn(),
    getToken: jest.fn(async () => null),
  }),
}));

import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(rounds = 6): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

function setRangeValue(input: HTMLInputElement, value: number): void {
  const nativeSetter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  nativeSetter?.call(input, String(value));
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.dispatchEvent(new Event("change", { bubbles: true }));
}

describe("#15315 Step 1 / Call 269 — −1 and +1 slider step buttons on Rodeo and Showdown", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);

    globalThis.fetch = jest.fn(async () => ({
      ok: false,
      status: 503,
      json: async () => ({ detail: "use starter bank" }),
    })) as unknown as typeof fetch;
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
    globalThis.fetch = origFetch;
  });

  it("Rodeo: renders 44px −1 and +1 buttons beside the slider and clamps to [1, 99]", async () => {
    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi();

    const down = host.querySelector<HTMLButtonElement>('[data-testid="rodeo-step-down"]');
    const up = host.querySelector<HTMLButtonElement>('[data-testid="rodeo-step-up"]');
    const slider = host.querySelector<HTMLInputElement>('[data-testid="rodeo-slider"]');
    const guessEl = host.querySelector<HTMLElement>('[data-testid="rodeo-guess"]');

    expect(down).not.toBeNull();
    expect(up).not.toBeNull();
    expect(slider).not.toBeNull();
    expect(down!.textContent).toBe("−1");
    expect(up!.textContent).toBe("+1");
    expect(down!.className).toContain("min-h-[44px]");
    expect(down!.className).toContain("min-w-[44px]");
    expect(up!.className).toContain("min-h-[44px]");
    expect(up!.className).toContain("min-w-[44px]");
    expect(down!.className).not.toMatch(/dark:|bg-slate-|bg-gray-/);
    expect(guessEl!.textContent).toBe("50%");

    await act(async () => {
      down!.click();
    });
    expect(guessEl!.textContent).toBe("49%");
    expect(slider!.value).toBe("49");

    await act(async () => {
      up!.click();
      up!.click();
    });
    expect(guessEl!.textContent).toBe("51%");
    expect(slider!.value).toBe("51");

    await act(async () => {
      setRangeValue(slider!, 1);
    });
    await act(async () => {
      down!.click();
    });
    expect(guessEl!.textContent).toBe("1%");

    await act(async () => {
      setRangeValue(slider!, 99);
    });
    await act(async () => {
      up!.click();
    });
    expect(guessEl!.textContent).toBe("99%");
  });

  it("Showdown: renders per-seat −1 and +1 buttons, isolates seats, clamps to [1, 99], and skips Pure Luck", async () => {
    await act(async () => {
      root?.render(<ShowdownPage />);
    });
    await flushUi();

    const inputs = host.querySelectorAll<HTMLInputElement>('[data-testid="showdown-setup"] input');
    expect(inputs.length).toBeGreaterThanOrEqual(2);
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(inputs[0], "Maya");
      inputs[0].dispatchEvent(new Event("input", { bubbles: true }));
      inputs[0].dispatchEvent(new Event("change", { bubbles: true }));
      setter?.call(inputs[1], "Devon");
      inputs[1].dispatchEvent(new Event("input", { bubbles: true }));
      inputs[1].dispatchEvent(new Event("change", { bubbles: true }));
    });

    const startBtn = host.querySelector<HTMLButtonElement>('[data-testid="showdown-start"]');
    await act(async () => {
      startBtn!.click();
    });
    await flushUi();

    const down0 = host.querySelector<HTMLButtonElement>('[data-testid="showdown-step-down-0"]');
    const up0 = host.querySelector<HTMLButtonElement>('[data-testid="showdown-step-up-0"]');
    const down1 = host.querySelector<HTMLButtonElement>('[data-testid="showdown-step-down-1"]');
    const up1 = host.querySelector<HTMLButtonElement>('[data-testid="showdown-step-up-1"]');
    const slider0 = host.querySelector<HTMLInputElement>("#showdown-slider-0");
    const slider1 = host.querySelector<HTMLInputElement>("#showdown-slider-1");
    const guess0 = host.querySelector<HTMLElement>('[data-testid="showdown-guess-0"]');
    const guess1 = host.querySelector<HTMLElement>('[data-testid="showdown-guess-1"]');

    expect(down0).not.toBeNull();
    expect(up0).not.toBeNull();
    expect(down1).not.toBeNull();
    expect(up1).not.toBeNull();
    expect(host.querySelector('[data-testid="showdown-step-down-2"]')).toBeNull();
    expect(host.querySelector('[data-testid="showdown-step-up-2"]')).toBeNull();

    expect(down0!.getAttribute("aria-label")).toBe("Down 1 for Maya");
    expect(up0!.getAttribute("aria-label")).toBe("Up 1 for Maya");
    expect(down0!.className).toContain("min-h-[44px]");
    expect(down0!.className).toContain("min-w-[44px]");

    await act(async () => {
      down0!.click();
    });
    expect(guess0!.textContent).toBe("49%");
    expect(guess1!.textContent).toBe("50%");

    await act(async () => {
      up1!.click();
    });
    expect(guess0!.textContent).toBe("49%");
    expect(guess1!.textContent).toBe("51%");

    await act(async () => {
      setRangeValue(slider0!, 1);
      setRangeValue(slider1!, 99);
    });
    await act(async () => {
      down0!.click();
      up1!.click();
    });
    expect(guess0!.textContent).toBe("1%");
    expect(guess1!.textContent).toBe("99%");
  });

  it("disables only the step that cannot move each slider", async () => {
    jest.spyOn(window, "scrollTo").mockImplementation(() => {});
    for (const [mode, page] of [
      ["rodeo", <RodeoPage key="r" />],
      ["showdown", <ShowdownPage key="s" />],
    ] as const) {
      await act(async () => {
        root?.render(page);
      });
      await flushUi();
      if (mode === "showdown") {
        await act(async () => {
          host.querySelector<HTMLButtonElement>('[data-testid="showdown-start"]')!.click();
        });
      }
      const suffix = mode === "showdown" ? "-0" : "";
      const slider = host.querySelector<HTMLInputElement>(`#${mode}-slider${suffix}`)!;
      const minus = host.querySelector<HTMLButtonElement>(`[data-testid="${mode}-step-down${suffix}"]`)!;
      const plus = host.querySelector<HTMLButtonElement>(`[data-testid="${mode}-step-up${suffix}"]`)!;
      for (const [value, blocked, working] of [
        [Number(slider.min), minus, plus],
        [Number(slider.max), plus, minus],
      ] as const) {
        await act(async () => {
          setRangeValue(slider, value);
        });
        expect(blocked.disabled).toBe(true);
        expect(working.disabled).toBe(false);
        await act(async () => {
          working.click();
        });
        expect(blocked.disabled).toBe(false);
      }
    }
  });
});
