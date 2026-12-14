import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, href, ...rest }: { children: React.ReactNode; href: unknown }) =>
    React.createElement("a", { href: String(href), ...rest }, children),
}));

import TopScreen from "@/components/evals/TopScreen";
import { KindsPicture } from "@/components/evals/Topics";
import ForwardRecordSection from "@/components/evals/ForwardRecordSection";
import { calibrationFixture } from "@/lib/evals/fixtures/calibration";
import { forwardRecordView } from "@/lib/evals/forwardRecord";
import type { ForwardRecordState } from "@/components/evals/useForwardRecord";

describe("#14341 /evals hold-still loading slots", () => {
  const readyState: ForwardRecordState = {
    status: "ready",
    view: forwardRecordView(calibrationFixture()),
    truth: {
      kind: "live",
      asOf: "2026-11-06T03:28:13.171793+00:00",
      source: { label: "The live calibration record", href: "https://api.bainluck.com/api/calibration" },
    },
  };

  it("reserves loading heights in TopScreen comes-true and TruthCard, KindsPicture, and ForwardRecordSection", () => {
    const loadingTop = renderToStaticMarkup(
      <TopScreen forward={{ status: "loading" }} study={null} results={null} watchers={null} />,
    );
    expect(loadingTop).toContain("min-h-[168px]");
    expect(loadingTop).toContain("min-h-[81px]");
    expect(loadingTop).toContain("min-h-[178px]");
    expect(loadingTop).toContain("md:min-h-[202px]");
    expect(loadingTop).toContain("lg:min-h-[186px]");
    expect(loadingTop).toContain("xl:min-h-[181px]");

    const readyTop = renderToStaticMarkup(
      <TopScreen forward={readyState} study={null} results={null} watchers={null} />,
    );
    expect(readyTop).not.toContain("min-h-[81px]");

    const loadingKinds = renderToStaticMarkup(<KindsPicture state={{ status: "loading" }} />);
    expect(loadingKinds).toContain('data-kinds-slot="loading"');
    expect(loadingKinds).toContain("min-h-[487px]");
    expect(loadingKinds).toContain("md:min-h-[302px]");
    expect(loadingKinds).toContain("lg:min-h-[249px]");

    const loadingForward = renderToStaticMarkup(<ForwardRecordSection state={{ status: "loading" }} />);
    expect(loadingForward).toContain('data-testid="evals-forward-loading"');
    expect(loadingForward).toContain("min-h-[718px]");
  });

  it("still omits KindsPicture when unavailable and swaps in live figures once ready", () => {
    const unavailableKinds = renderToStaticMarkup(<KindsPicture state={{ status: "unavailable" }} />);
    expect(unavailableKinds).toBe("");

    const readyKinds = renderToStaticMarkup(<KindsPicture state={readyState} />);
    expect(readyKinds).toContain('data-chapter-picture="kinds"');
    expect(readyKinds).not.toContain('data-kinds-slot="loading"');

    const readyForward = renderToStaticMarkup(<ForwardRecordSection state={readyState} />);
    expect(readyForward).toContain('data-forward-status="ready"');
    expect(readyForward).not.toContain('data-testid="evals-forward-loading"');
  });
});
