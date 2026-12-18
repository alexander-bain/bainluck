import "../helpers/minimalDom";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { FuturesChart } from "@/components/FuturesChart";
import type { FuturesOutcomeHistory } from "@/lib/types";

describe("FuturesChart legend wraps unbroken labels inside 390px viewport (#16162 / #15847)", () => {
  const hex64 = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90";
  const hex112 = hex64 + "0123456789abcdef0123456789abcdef0123456789abcdef";

  const makeOutcome = (id: number, name: string): FuturesOutcomeHistory =>
    ({
      outcome_id: id,
      name,
      history: [
        { timestamp: "2025-11-10T00:00:00Z", probability: 0.45 },
        { timestamp: "2025-11-11T00:00:00Z", probability: 0.55 },
      ],
    }) as unknown as FuturesOutcomeHistory;

  it("gives interactive legend container, buttons, dot, and label wrapping bounds for unbroken hex labels", () => {
    const html = renderToStaticMarkup(
      <FuturesChart
        historyData={[makeOutcome(1, "Short label"), makeOutcome(2, hex64), makeOutcome(3, hex112)]}
        selectedOutcomes={new Set([1, 2, 3])}
        onToggleOutcome={() => {}}
      />,
    );

    expect(html).toContain(hex64);
    expect(html).toContain(hex112);

    const legendMatch = html.match(/data-testid="futures-chart-legend"[^>]*class="([^"]+)"/);
    expect(legendMatch).not.toBeNull();
    const legendClasses = legendMatch?.[1] ?? "";
    expect(legendClasses).toContain("flex-wrap");
    expect(legendClasses).toContain("min-w-0");
    expect(legendClasses).toContain("max-w-full");

    const buttonParts = html.split("<button").slice(1);
    expect(buttonParts.length).toBeGreaterThanOrEqual(3);
    for (const label of ["Short label", hex64, hex112]) {
      const part = buttonParts.find((p) => p.includes(label));
      expect(part).toBeDefined();
      const classMatch = part?.match(/class="([^"]+)"/);
      expect(classMatch).not.toBeNull();
      const buttonClasses = classMatch?.[1] ?? "";
      expect(buttonClasses).toContain("min-w-0");
      expect(buttonClasses).toContain("max-w-full");
    }

    expect(html).toContain("shrink-0");
    expect(html).toContain("[overflow-wrap:anywhere]");
    expect(html).toContain("break-words");
  });
});
