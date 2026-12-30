/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import UnifiedLabelCard from "@/components/admin/UnifiedLabelCard";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;
let consoleErrorSpy: jest.SpyInstance;

beforeEach(() => {
  consoleErrorSpy = jest.spyOn(console, "error").mockImplementation(() => {});
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
  consoleErrorSpy.mockRestore();
});

const SHARED_PREFIX_48 = "Will the 2027 Harbor Arts Fest Best Musical go: ";

describe("UnifiedLabelCard roundup member labels (#16316)", () => {
  it("renders both trailing entrant names after a 48-char shared prefix with no duplicate-key errors", async () => {
    const labelA = `${SHARED_PREFIX_48}Harbor Lights?`;
    const labelB = `${SHARED_PREFIX_48}Beacon Street?`;

    await act(async () => {
      root.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          itemKey="bundle:award:1-2"
          prompt="Keep, fix, or drop this Discover card?"
          card={{
            title: "Harbor Arts Fest Best Musical",
            headline: null,
            source: "discover",
            category: "Entertainment",
            date_line: "Roundup",
            layout: "rows",
            preview_rows: [
              { label: labelA, percent: 61 },
              { label: labelB, percent: 39 },
            ],
            outcomes: [labelA, labelB],
            footer_note: null,
            what_to_check: ["Check if this grouped roundup belongs together and reads clearly."],
          }}
        />
      );
    });

    const text = container.textContent ?? "";
    expect(text).toContain("Harbor Lights?");
    expect(text).toContain("Beacon Street?");
    expect(text).toContain("61%");
    expect(text).toContain("39%");
    expect(consoleErrorSpy).not.toHaveBeenCalled();
  });

  it("keys duplicate row labels uniquely in rows and binary layouts without React warnings", async () => {
    for (const layout of ["rows", "binary"] as const) {
      await act(async () => {
        root.render(
          <UnifiedLabelCard
            kind="keep_fix_drop"
            itemKey={`bundle:dup-${layout}`}
            prompt="Keep, fix, or drop this Discover card?"
            card={{
              title: "Harbor Arts Fest Best Musical",
              headline: null,
              source: "discover",
              category: "Entertainment",
              date_line: "Roundup",
              layout,
              preview_rows: [
                { label: SHARED_PREFIX_48, percent: 61, display_value: "61%" },
                { label: SHARED_PREFIX_48, percent: 39, display_value: "39%" },
              ],
              outcomes: [SHARED_PREFIX_48, SHARED_PREFIX_48],
              footer_note: null,
              what_to_check: [],
            }}
          />
        );
      });

      const text = container.textContent ?? "";
      expect(text).toContain("61%");
      expect(text).toContain("39%");
      expect(consoleErrorSpy).not.toHaveBeenCalled();
    }
  });
});
