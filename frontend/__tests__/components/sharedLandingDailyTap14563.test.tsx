import "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot } from "react-dom/client";

const mockTrackEvent = jest.fn();

jest.mock("@/lib/analytics", () => ({
  ...jest.requireActual("@/lib/analytics"),
  trackEvent: (...args: unknown[]) => mockTrackEvent(...args),
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({
    href,
    children,
    onClick,
    ...rest
  }: {
    href: string;
    children: React.ReactNode;
    onClick?: React.MouseEventHandler<HTMLAnchorElement>;
  }) => React.createElement("a", { href, onClick, ...rest }, children),
}));

jest.mock("swr", () => ({
  __esModule: true,
  default: () => ({ data: { items: [] }, error: undefined, isLoading: false, mutate: () => undefined }),
}));

import { SharedMoreFromDiscoverSection } from "@/components/event/SharedEventLanding1D";
import { KNOWN_EVENT_NAMES, sanitizeEvent } from "@/lib/analytics/sanitize";

type El = HTMLElement & { [k: string]: unknown };
function descendants(node: El): El[] {
  return [node, ...Array.from(node.childNodes).flatMap((n) => descendants(n as El))];
}
function reactProps(node: El): Record<string, (arg?: unknown) => void> {
  const key = Object.keys(node).find((k) => k.startsWith("__reactProps$"))!;
  return node[key] as Record<string, (arg?: unknown) => void>;
}

describe("#14563 shared-link Play today's Daily click tracking", () => {
  beforeEach(() => {
    mockTrackEvent.mockClear();
  });

  it("registers shared_landing_daily_tap in KNOWN_EVENT_NAMES and retains all params in sanitizeEvent", () => {
    expect(KNOWN_EVENT_NAMES.has("shared_landing_daily_tap")).toBe(true);
    const cleaned = sanitizeEvent("shared_landing_daily_tap", {
      event_id: 15310172,
      from_page: "shared_event",
      to_page: "/guess/start",
    });
    expect(cleaned).toEqual({
      name: "shared_landing_daily_tap",
      params: {
        event_id: 15310172,
        from_page: "shared_event",
        to_page: "/guess/start",
      },
    });
  });

  it("fires shared_landing_daily_tap when clicking [data-testid='shared-landing-guess-bridge']", async () => {
    const host = document.createElement("div") as unknown as El;
    const root = createRoot(host as unknown as Element);

    await act(async () => {
      root.render(React.createElement(SharedMoreFromDiscoverSection, { currentEventId: 15310172 }));
    });

    const bridge = descendants(host).find((n) => n["data-testid"] === "shared-landing-guess-bridge");
    expect(bridge).toBeDefined();

    await act(async () => {
      reactProps(bridge!).onClick?.();
    });

    expect(mockTrackEvent).toHaveBeenCalledTimes(1);
    expect(mockTrackEvent).toHaveBeenCalledWith("shared_landing_daily_tap", {
      event_id: 15310172,
      from_page: "shared_event",
      to_page: "/guess/start",
    });

    await act(async () => {
      root.unmount();
    });
  });
});
