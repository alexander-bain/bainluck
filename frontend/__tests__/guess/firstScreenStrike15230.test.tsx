import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import FirstScreenHero from "@/app/guess/FirstScreenHero";

type DomNode = {
  tagName?: string;
  textContent: string;
  childNodes: DomNode[];
  [extra: string]: unknown;
};

const doc = minimalDom.document as unknown as {
  createElement: (tag: string) => DomNode;
};

function walk(node: DomNode): DomNode[] {
  return [node, ...node.childNodes.flatMap((child) => walk(child))];
}

function getProps(node: DomNode): Record<string, unknown> {
  const key = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  return key ? ((node[key] as Record<string, unknown>) ?? {}) : {};
}

function findByTestId(root: DomNode, testId: string): DomNode | undefined {
  return walk(root).find((node) => getProps(node)["data-testid"] === testId);
}

function findAllByTestId(root: DomNode, testId: string): DomNode[] {
  return walk(root).filter((node) => getProps(node)["data-testid"] === testId);
}

describe("#15230 Call 247 first-screen identity rows", () => {
  let container: DomNode | null = null;
  let root: Root | null = null;

  beforeEach(() => {
    container = doc.createElement("div");
    root = createRoot(container as unknown as Element);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root!.unmount();
      });
    }
    container = null;
    root = null;
  });

  it("draws a >=2px danger line in front of ordinary-ink words and filled circles behind every mark", async () => {
    await act(async () => {
      root!.render(
        <FirstScreenHero
          examples={null}
          taglineTestId="start-tagline"
          notBettingTestId="start-not-betting"
        />,
      );
    });

    const list = findByTestId(container!, "first-screen-identity")!;
    expect(list).toBeDefined();

    // No system line-through anywhere in the identity rows.
    for (const node of walk(list)) {
      const cls = String(getProps(node).className ?? "");
      expect(cls).not.toContain("line-through");
    }

    const rowIds = ["identity-row-not-gambling", "identity-row-not-market"] as const;
    const expectedWords = ["Gambling", "A prediction market"];
    const expectedSrOnly = ["Not gambling", "Not a prediction market"];

    rowIds.forEach((rowId, i) => {
      const row = findByTestId(list, rowId)!;
      expect(row).toBeDefined();

      const mark = findByTestId(row, "identity-mark")!;
      const markCls = String(getProps(mark).className ?? "");
      expect(markCls).toContain("rounded-full");
      expect(markCls).toContain("bg-accent-danger");
      expect(markCls).toContain("text-white");
      expect(markCls).toContain("h-[1.15em]");
      expect(markCls).toContain("w-[1.15em]");
      expect(markCls).toContain("text-lg");

      const word = findByTestId(row, "identity-word")!;
      const wordCls = String(getProps(word).className ?? "");
      expect(word.textContent).toBe(expectedWords[i]);
      expect(wordCls).toContain("text-text-primary");
      expect(wordCls).not.toContain("text-text-secondary");
      expect(wordCls).not.toContain("text-text-muted");
      expect(wordCls).not.toContain("opacity-");

      const strikes = findAllByTestId(row, "identity-strike-line");
      expect(strikes.length).toBe(expectedWords[i].split(" ").length);
      for (const strike of strikes) {
        const strikeCls = String(getProps(strike).className ?? "");
        expect(strikeCls).toContain("bg-accent-danger");
        expect(strikeCls).toContain("h-[max(3px,0.16em)]");
      }

      const srNode = walk(row).find((node) => String(getProps(node).className ?? "").includes("sr-only"));
      expect(srNode?.textContent).toBe(expectedSrOnly[i]);
    });

    const trueRow = findByTestId(list, "identity-row-guessing-game")!;
    expect(trueRow).toBeDefined();
    expect(findAllByTestId(trueRow, "identity-strike-line")).toHaveLength(0);

    const trueMark = findByTestId(trueRow, "identity-mark")!;
    const trueMarkCls = String(getProps(trueMark).className ?? "");
    expect(trueMarkCls).toContain("rounded-full");
    expect(trueMarkCls).toContain("bg-accent-brand");
    expect(trueMarkCls).toContain("text-white");
    expect(trueMarkCls).toContain("h-[1.15em]");
    expect(trueMarkCls).toContain("w-[1.15em]");
    expect(trueMarkCls).toContain("text-lg");

    const trueWord = findByTestId(trueRow, "identity-word")!;
    expect(trueWord.textContent).toBe("A free daily guessing game");
    expect(String(getProps(trueWord).className ?? "")).toContain("text-text-primary");
  });
});
