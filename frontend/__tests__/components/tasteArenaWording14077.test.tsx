/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import TasteArenaDuel from "@/components/grade/TasteArenaDuel";
import type { DuelCard } from "@/lib/tasteArena/types";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
});

const renderDuel = async (cardA: DuelCard, cardB: DuelCard) => {
  await act(async () => {
    root.render(
      <TasteArenaDuel
        duelId="duel-wording-14077"
        cardA={cardA}
        cardB={cardB}
        guessA={null}
        guessB={null}
        selectedTags={[]}
        result={null}
        submitting={false}
        onGuessA={jest.fn()}
        onGuessB={jest.fn()}
        onToggleTag={jest.fn()}
        onSubmitVerdict={jest.fn()}
        onNextDuel={jest.fn()}
      />
    );
  });
};

describe("TasteArenaDuel distinguishing wording (#14077)", () => {
  it("renders distinguishing subtitles before guessing with no odds leaked", async () => {
    const base: Omit<DuelCard, "id" | "subtitle"> = {
      title: "Will Harbor Club win the regional trophy?",
      category: "Regional Cup",
      date_line: "Autumn 2027",
      kind: "binary",
      options: [
        { index: 0, id: "yes", label: "Yes" },
        { index: 1, id: "no", label: "No" },
      ],
    };

    await renderDuel(
      { ...base, id: 101, subtitle: "Regular season series only." },
      { ...base, id: 102, subtitle: "Postseason knockout round only." }
    );

    const subA = container.querySelector('[data-testid="duel-card-a-subtitle"]');
    const subB = container.querySelector('[data-testid="duel-card-b-subtitle"]');
    expect(subA?.textContent).toBe("Regular season series only.");
    expect(subB?.textContent).toBe("Postseason knockout round only.");
    expect(container.querySelector('[data-testid="duel-card-a"]')?.textContent).not.toContain("Postseason");
    expect(container.querySelector('[data-testid="duel-card-b"]')?.textContent).not.toContain("Regular season");
  });

  it("renders full max-length prompt (500), subtitle (700), category (60), and date (80) endings", async () => {
    const pad = (len: number, prefix: string, end: string) =>
      `${prefix}${"m".repeat(Math.max(0, len - prefix.length - end.length))}${end}`;

    await renderDuel(
      {
        id: 201,
        title: pad(500, "Prompt ", "END-A"),
        subtitle: pad(700, "Sub ", "SUB-A"),
        category: pad(60, "Cat ", "CAT-A"),
        date_line: pad(80, "Date ", "DATE-A"),
        kind: "multi",
        options: [
          { index: 0, id: "opt_0", label: "Harbor Crew" },
          { index: 1, id: "opt_1", label: "Beacon Club" },
          { index: 2, id: "opt_2", label: "Ridge Team" },
        ],
      },
      {
        id: 202,
        title: pad(500, "Prompt ", "END-B"),
        subtitle: pad(700, "Sub ", "SUB-B"),
        category: pad(60, "Cat ", "CAT-B"),
        date_line: pad(80, "Date ", "DATE-B"),
        kind: "multi",
        options: [
          { index: 0, id: "opt_0", label: "Harbor Crew" },
          { index: 1, id: "opt_1", label: "Beacon Club" },
          { index: 2, id: "opt_2", label: "Ridge Team" },
        ],
      }
    );

    const textA = container.querySelector('[data-testid="duel-card-a"]')?.textContent ?? "";
    const textB = container.querySelector('[data-testid="duel-card-b"]')?.textContent ?? "";
    expect(textA).toContain("END-A");
    expect(textA).toContain("SUB-A");
    expect(textA).toContain("CAT-A");
    expect(textA).toContain("DATE-A");
    expect(textB).toContain("END-B");
    expect(textB).toContain("SUB-B");
    expect(textB).toContain("CAT-B");
    expect(textB).toContain("DATE-B");
  });

  it("omits subtitle elements when cards have no subtitle", async () => {
    const base: Omit<DuelCard, "id"> = {
      title: "Will Beacon Club finish first?",
      category: "Sports",
      date_line: "Open market",
      kind: "binary",
      options: [
        { index: 0, id: "yes", label: "Yes" },
        { index: 1, id: "no", label: "No" },
      ],
    };

    await renderDuel({ ...base, id: 301 }, { ...base, id: 302 });
    expect(container.querySelector('[data-testid="duel-card-a-subtitle"]')).toBeNull();
    expect(container.querySelector('[data-testid="duel-card-b-subtitle"]')).toBeNull();
  });
});
