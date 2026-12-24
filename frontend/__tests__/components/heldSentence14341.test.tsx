/** @jest-environment jsdom */
/**
 * #14341: a card's sentence changes when its price does, and nothing below the
 * card may move. jsdom lays nothing out, so this stands in for the browser: 50
 * characters to a line, 20 px to a line, and `min-height` honoured.
 */
import fs from "node:fs";
import path from "node:path";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { ExpandableContextText, releaseHeldSentences } from "@/components/discover/shared";
import { sentencePreview } from "@/components/discover/utils";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const LINE_PX = 20;
const ONE_LINE = "Ada Crane leads at 18%";
const TWO_LINES = "Marlow Finch, Ada Crane and The Quiet Hours are all at 18% after a new song";
const FOUR_LINES = `${TWO_LINES} came out this morning, with Bo Tillery next at 6% and no other name above 3%`;

describe("#14341 a card keeps its height when a live sentence changes", () => {
  let host: HTMLDivElement;
  let root: Root;
  let charsPerLine: number;
  const realOffsetWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "offsetWidth")!;

  const paragraph = () => host.querySelector("p")!;
  const heightOf = (element: Element) =>
    Math.max(
      Math.ceil((element.textContent ?? "").length / charsPerLine) * LINE_PX,
      parseFloat((element as HTMLElement).style.minHeight) || 0,
    );
  const button = () => host.querySelector("button");
  const show = (text: string) => act(async () => { root.render(<ExpandableContextText text={text} />); });
  const tap = () => act(async () => { button()!.click(); });

  beforeEach(async () => {
    charsPerLine = 50;
    jest.spyOn(window, "getComputedStyle").mockImplementation(
      (element) => ({ height: `${heightOf(element)}px` }) as CSSStyleDeclaration,
    );
    Object.defineProperty(HTMLElement.prototype, "offsetWidth", { configurable: true, get: () => charsPerLine * 7 });
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => { root.unmount(); });
    host.remove();
    Object.defineProperty(HTMLElement.prototype, "offsetWidth", realOffsetWidth);
    jest.restoreAllMocks();
  });

  it("draws a new card exactly as before", async () => {
    await show(TWO_LINES);
    expect(paragraph().textContent).toBe(TWO_LINES);
    expect(paragraph().getAttribute("style")).toBeNull();
    expect(button()).toBeNull();
  });

  it("leaves the space when the new sentence is shorter", async () => {
    await show(TWO_LINES);
    await show(ONE_LINE);
    expect(paragraph().textContent).toBe(ONE_LINE);
    expect(heightOf(paragraph())).toBe(2 * LINE_PX);
  });

  it.each([
    ["one line", ONE_LINE, 1],
    ["two lines", TWO_LINES, 2],
  ])("cuts a longer sentence to the %s the card already had, and See more opens every word", async (_name, first, lines) => {
    await show(first);
    await show(FOUR_LINES);
    expect(heightOf(paragraph())).toBe(lines * LINE_PX);
    // What is left is whole words from the front of the sentence, and nearly all that fit.
    const kept = paragraph().textContent!.replace("...See more", "").split(" ");
    const words = FOUR_LINES.split(" ");
    expect(kept).toEqual(words.slice(0, kept.length));
    const twoWordsMore = `${words.slice(0, kept.length + 2).join(" ")}...See more`;
    expect(Math.ceil(twoWordsMore.length / charsPerLine)).toBeGreaterThan(lines);

    await tap();
    expect(paragraph().textContent).toBe(`${FOUR_LINES}Show less`);
  });

  it("gives a sentence that fits again all its words back", async () => {
    await show(TWO_LINES);
    await show(FOUR_LINES);
    expect(button()?.textContent).toBe("See more");
    await show(`${ONE_LINE}, up 4 points since Monday`);
    expect(paragraph().textContent).toBe(`${ONE_LINE}, up 4 points since Monday`);
    expect(heightOf(paragraph())).toBe(2 * LINE_PX);
  });

  it("starts over when the reader closes the text, when the column is wider, and when they ask for new cards", async () => {
    await show(ONE_LINE);
    await show(FOUR_LINES);
    expect(heightOf(paragraph())).toBe(LINE_PX);
    await tap();
    await tap();
    const closed = heightOf(paragraph());
    expect(paragraph().textContent).toBe(`${sentencePreview(FOUR_LINES)}See more`);
    expect(closed).toBeGreaterThan(2 * LINE_PX);

    await show(ONE_LINE);
    expect(heightOf(paragraph())).toBe(closed);
    charsPerLine = 90;
    await show(TWO_LINES);
    expect(heightOf(paragraph())).toBe(LINE_PX);

    await show(FOUR_LINES);
    expect(heightOf(paragraph())).toBe(LINE_PX);
    releaseHeldSentences();
    await show(FOUR_LINES);
    expect(paragraph().textContent).toBe(`${sentencePreview(FOUR_LINES)}See more`);
    expect(heightOf(paragraph())).toBe(2 * LINE_PX);
  });

  it("measures again when the phone is turned, not at the next live sentence", async () => {
    const turned: (() => void)[] = [];
    const real = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class {
      constructor(callback: () => void) { turned.push(callback); }
      observe() {}
      unobserve() {}
      disconnect() {}
    } as unknown as typeof ResizeObserver;
    try {
      await show(ONE_LINE);
      await show(TWO_LINES);
      expect(heightOf(paragraph())).toBe(LINE_PX);
      charsPerLine = 40;
      await act(async () => { turned.forEach((callback) => callback()); });
      expect(paragraph().textContent).toBe(TWO_LINES);
      expect(heightOf(paragraph())).toBe(2 * LINE_PX);
      await show(TWO_LINES.replace("18%", "19%"));
      expect(paragraph().textContent).toBe(TWO_LINES.replace("18%", "19%"));
      expect(heightOf(paragraph())).toBe(2 * LINE_PX);
    } finally {
      globalThis.ResizeObserver = real;
    }
  });

  it("Discover lets the sentences go when the reader asks for new cards", () => {
    const page = fs.readFileSync(path.join(__dirname, "../../app/discover/page.tsx"), "utf8");
    const refresh = page.slice(page.indexOf("const handleRefreshFeed = useCallback("));
    expect(refresh.indexOf("releaseHeldSentences();")).toBeGreaterThan(-1);
    expect(refresh.indexOf("releaseHeldSentences();")).toBeLessThan(refresh.indexOf("runManualRefresh("));
  });
});

describe("a preview never ends inside a word", () => {
  it("at any length a card may cut it to", () => {
    const words = FOUR_LINES.split(" ");
    for (let maxChars = 25; maxChars < FOUR_LINES.length; maxChars += 1) {
      const kept = sentencePreview(FOUR_LINES, maxChars).replace(/\.\.\.$/, "").split(" ");
      expect({ maxChars, kept }).toEqual({ maxChars, kept: words.slice(0, kept.length) });
    }
  });
});
