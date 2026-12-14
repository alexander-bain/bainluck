import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import OddsChart from "@/components/OddsChart";
import { AnalyticsProvider } from "@/components/Analytics/AnalyticsProvider";

describe("#14341: OddsChart empty and waiting states hold the 412px chart floor", () => {
  const renderEmpty = (props: Record<string, unknown> = {}) =>
    renderToStaticMarkup(
      React.createElement(
        AnalyticsProvider,
        null,
        React.createElement(OddsChart, {
          history: [],
          homeTeam: "Meadowlark Owls",
          awayTeam: "Redwood Stags",
          eventStatus: "scheduled",
          ...props,
        } as React.ComponentProps<typeof OddsChart>),
      ),
    );

  it("holds min-h-[412px] on scheduled empty history ('Chart available at game time')", () => {
    const html = renderEmpty({ eventStatus: "scheduled" });
    expect(html).toContain("Chart available at game time");
    expect(html).toContain("min-h-[412px]");
    expect(html).not.toContain("h-64");
  });

  it("holds min-h-[412px] on started empty history ('No history data available')", () => {
    const html = renderEmpty({ eventStatus: "in_progress" });
    expect(html).toContain("No history data available");
    expect(html).toContain("min-h-[412px]");
    expect(html).not.toContain("h-64");
  });

  it("holds min-h-[412px] on endedWithoutResult without chartEndTime ('No recent probability')", () => {
    const html = renderEmpty({ eventStatus: "final", endedWithoutResult: true });
    expect(html).toContain("No recent probability");
    expect(html).toContain("min-h-[412px]");
    expect(html).not.toContain("py-8");
  });
});
