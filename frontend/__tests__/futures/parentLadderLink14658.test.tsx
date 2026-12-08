/** @jest-environment jsdom */
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { ParentLadderNotice } from "@/components/futures/ParentLadderNotice";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe("#14658 single-date market page links to its parent ladder", () => {
  let host: HTMLDivElement | null = null;
  let root: Root | null = null;

  beforeEach(() => {
    host = document.createElement("div");
    document.body.appendChild(host);
  });

  afterEach(() => {
    if (root) {
      act(() => {
        root?.unmount();
      });
      root = null;
    }
    host?.remove();
    host = null;
  });

  it("renders 'Part of <board name>' with main text color linking to /futures/<id> when parent_ladder is present", async () => {
    root = createRoot(host!);
    await act(async () => {
      root!.render(
        <ParentLadderNotice
          parentLadder={{ id: 112868, name: "Harbor ferry expanded before 2028?" }}
        />,
      );
    });

    const p = host!.querySelector('[data-testid="parent-ladder-link"]');
    expect(p).not.toBeNull();
    expect(p?.className).toContain("text-text-primary");
    expect(p?.className).not.toContain("text-text-secondary");
    expect(p?.textContent).toBe("Part of Harbor ferry expanded before 2028?");
    const anchor = p?.querySelector("a");
    expect(anchor?.getAttribute("href")).toBe("/futures/112868");
    expect(anchor?.className).toContain("text-accent-brand");
  });

  it.each([
    ["null", null],
    ["undefined", undefined],
    ["invalid id", { id: 0, name: "Harbor ferry" }],
    ["blank name", { id: 112868, name: "   " }],
  ])("renders nothing when parent_ladder is %s", async (_label, value) => {
    root = createRoot(host!);
    await act(async () => {
      root!.render(<ParentLadderNotice parentLadder={value as { id?: unknown; name?: unknown } | null} />);
    });

    expect(host!.querySelector('[data-testid="parent-ladder-link"]')).toBeNull();
  });

  it("wires ParentLadderNotice near the top of futures/[id]/page.tsx above FuturesHero with light tokens", () => {
    const pageSrc = fs.readFileSync(path.join(process.cwd(), "app/futures/[id]/page.tsx"), "utf-8");
    const noticeSrc = fs.readFileSync(
      path.join(process.cwd(), "components/futures/ParentLadderNotice.tsx"),
      "utf-8",
    );

    const noticeIdx = pageSrc.indexOf("<ParentLadderNotice parentLadder={market.parent_ladder} />");
    const heroIdx = pageSrc.indexOf("<FuturesHero");
    expect(noticeIdx).toBeGreaterThan(-1);
    expect(heroIdx).toBeGreaterThan(noticeIdx);
    expect(noticeSrc).not.toMatch(/\bdark:/);
    expect(noticeSrc).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
  });
});
