/** @jest-environment jsdom */
/**
 * Call 317 part 2 — In the Rodeo at 390 by 664 default text, the room for the
 * slider and "Lock it in" on the first screen comes from the header above the
 * card (title/copy block + compact single-row mobile stats strip).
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
  __esModule: true,
  useOptionalAuthContext: () => null,
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

import RodeoPage from "@/app/guess/rodeo/page";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(rounds = 8): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }
}

const STATEMENT_64_CHARS = "Harbor Gulls defeat the Oakwood Owls in double overtime tonight?";

describe("Call 317 part 2 — Rodeo header compaction keeps slider and button on first screen", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    expect(STATEMENT_64_CHARS).toHaveLength(64);
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/rodeo/cards")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            read_at: "2024-01-15T12:00:00Z",
            version: 1,
            count: 20,
            cards: Array.from({ length: 20 }, (_, i) => ({
              id: `fictional-srv-${i + 1}`,
              topic: "Sports",
              prompt: STATEMENT_64_CHARS,
              sub: "Oakwood hosts the conference finals tonight.",
              answer: 52,
            })),
          }),
        };
      }
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }) as unknown as typeof fetch;
    host = document.createElement("div");
    document.body.appendChild(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
  });

  it("compacts header spacing and mobile stats strip above rodeo-card while leaving slider and Lock it in intact", async () => {
    await act(async () => {
      root = createRoot(host);
      root.render(<RodeoPage />);
    });
    await flushUi();

    const header = host.querySelector('[data-testid="rodeo-header"]') as HTMLElement;
    expect(header).not.toBeNull();
    expect(header.className).toContain("pt-0.5");

    const h1 = header.querySelector("h1") as HTMLElement;
    expect(h1.textContent).toBe("Oddly Fun Rodeo");
    expect(h1.className).toContain("text-xl");
    expect(h1.className).toContain("sm:text-3xl");

    const paragraphs = Array.from(header.querySelectorAll("p"));
    expect(paragraphs).toHaveLength(2);
    expect(paragraphs[0].textContent).toContain("One slider after another.");
    expect(paragraphs[1].textContent).toBe("Nothing to bet, nothing to buy. Just a fun quiz.");
    for (const p of paragraphs) {
      expect(p.className).toContain("text-xs");
      expect(p.className).toContain("leading-tight");
    }

    const wrapper = header.parentElement as HTMLElement;
    expect(wrapper.className).toContain("space-y-1.5");

    for (const id of ["rodeo-run", "rodeo-best", "rodeo-handicap"]) {
      const valueEl = host.querySelector(`[data-testid="${id}"]`) as HTMLElement;
      expect(valueEl).not.toBeNull();
      const tile = valueEl.parentElement as HTMLElement;
      expect(tile.className).toContain("py-1");
      expect(valueEl.className).toContain("text-base");
      expect(valueEl.className).toContain("leading-none");
    }

    const card = host.querySelector('[data-testid="rodeo-card"]') as HTMLElement;
    expect(card.className).toContain("p-3.5");
    expect(card.className).toContain("space-y-2");
    const h2 = card.querySelector("h2") as HTMLElement;
    expect(h2.textContent).toBe(STATEMENT_64_CHARS);
    expect(h2.textContent).toHaveLength(64);
    expect(h2.className).toContain("text-[21px]");
    expect(h2.className).toContain("sm:text-2xl");
    const context = card.querySelector('[data-testid="rodeo-context"]') as HTMLElement;
    expect(context.textContent).toBe("Oakwood hosts the conference finals tonight.");
    const guessEl = card.querySelector('[data-testid="rodeo-guess"]') as HTMLElement;
    expect(guessEl.className).toContain("text-4xl");
    expect(guessEl.className).toContain("sm:text-6xl");
    const slider = card.querySelector('[data-testid="rodeo-slider"]') as HTMLInputElement;
    const lock = card.querySelector('[data-testid="rodeo-lock"]') as HTMLButtonElement;
    expect(slider).not.toBeNull();
    expect(lock).not.toBeNull();
    expect(header.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(lock.className).toContain("py-2.5");
  });
});
