/** @jest-environment jsdom */
import { clearArea, ENOUGH_TO_TAP_PX, isInClearView, scrollToShow, scrollToShowOnPage, VIEW_MARGIN_PX } from "@/lib/guess/keepInView";

// A 375 by 553 screen: the site header to 57, the privacy banner from 446, the tab bar from 496.
const CLEAR = { top: 57, bottom: 446 };

describe("#15273: how far the page moves so an ad visitor's answers can be tapped", () => {
  it("does not move when every answer can already be tapped", () => {
    expect(scrollToShow([{ top: 300, bottom: 364 }, { top: 372, bottom: 436 }], 120, CLEAR)).toBe(0);
    // Touching the edge of the clear area is still clear.
    expect(scrollToShow([{ top: 382, bottom: 446 }], 120, CLEAR)).toBe(0);
  });

  it("leaves a button alone when enough of it shows to tap", () => {
    // 121 of 148 pixels show above the bars.
    expect(scrollToShow([{ top: 325, bottom: 473 }], 100, CLEAR)).toBe(0);
    const bottomEdge = CLEAR.bottom - ENOUGH_TO_TAP_PX;
    expect(scrollToShow([{ top: bottomEdge, bottom: bottomEdge + 120 }], 250, CLEAR)).toBe(0);
    expect(scrollToShow([{ top: bottomEdge + 1, bottom: bottomEdge + 121 }], 250, CLEAR)).toBe(bottomEdge + 121 + VIEW_MARGIN_PX - CLEAR.bottom);
  });

  it("moves just far enough to show the lowest answer, with a little air", () => {
    // Card 2 on that screen: one answer half under the banner, one below the fold.
    expect(scrollToShow([{ top: 441, bottom: 505 }, { top: 535, bottom: 599 }], 285, CLEAR)).toBe(599 + VIEW_MARGIN_PX - 446);
  });

  it("never pushes the card's own words under the site header", () => {
    // The answers want 400 more; the card's top can give up only 285 - 8 - 57.
    expect(scrollToShow([{ top: 700, bottom: 838 }], 285, CLEAR)).toBe(285 - VIEW_MARGIN_PX - 57);
    // A card whose top is already at the header does not move at all.
    expect(scrollToShow([{ top: 700, bottom: 838 }], 57 + VIEW_MARGIN_PX, CLEAR)).toBe(0);
    expect(scrollToShow([{ top: 700, bottom: 838 }], 20, CLEAR)).toBe(0);
  });

  it("counts a small button as reachable only when all of it shows", () => {
    // A 30px button with 20 showing is not enough; with all 30 it is.
    expect(scrollToShow([{ top: 426, bottom: 456 }], 300, CLEAR)).toBe(456 + VIEW_MARGIN_PX - 446);
    expect(scrollToShow([{ top: 410, bottom: 440 }], 300, CLEAR)).toBe(0);
  });

  it("moves for a covered name, though enough of its button shows to tap", () => {
    // Card 6 under the score bar at 360 by 540: 55 of the button's 80 pixels show, and its name is at the foot.
    const clear = { top: 69, bottom: 400.5 };
    const button = { top: 345.5, bottom: 425 };
    const name = { top: 392, bottom: 409 };
    expect(scrollToShow([button], 85, clear)).toBe(0);
    const by = scrollToShow([button], 85, clear, [name]);
    expect(name.bottom - by).toBeLessThanOrEqual(clear.bottom);
    // The bar gives up the air above it and no more.
    expect(85 - by).toBeGreaterThanOrEqual(clear.top);
    // With room above, the whole button comes up, as for any other.
    expect(scrollToShow([button], 200, clear, [name])).toBe(Math.round(425 + VIEW_MARGIN_PX - 400.5));
    // A name that shows moves nothing, and what must stay is never pushed off for one.
    expect(scrollToShow([button], 85, clear, [{ top: 383, bottom: 400 }])).toBe(0);
    expect(scrollToShow([button], 69, clear, [name])).toBe(0);
  });

  it("does nothing with nothing to show, or no clear area", () => {
    expect(scrollToShow([], 300, CLEAR)).toBe(0);
    expect(scrollToShow([{ top: 500, bottom: 500 }], 300, CLEAR)).toBe(0);
    expect(scrollToShow([{ top: 500, bottom: 560 }], 300, { top: 200, bottom: 200 })).toBe(0);
  });

  it("whole pixels only", () => {
    expect(scrollToShow([{ top: 500.4, bottom: 560.6 }], 300, CLEAR)).toBe(Math.round(560.6 + VIEW_MARGIN_PX - 446));
  });
});

describe("#15273: what part of the screen is clear, measured on the page", () => {
  const rects = new Map<Element, { top: number; bottom: number; width?: number }>();
  const realRect = Element.prototype.getBoundingClientRect;

  function put(html: string): HTMLElement {
    const holder = document.createElement("div");
    holder.innerHTML = html;
    const el = holder.firstElementChild as HTMLElement;
    document.body.appendChild(el);
    return el;
  }
  function at(el: Element, top: number, bottom: number, width = 300): void {
    rects.set(el, { top, bottom, width });
  }

  beforeEach(() => {
    Element.prototype.getBoundingClientRect = function (this: Element) {
      const r = rects.get(this) ?? { top: 0, bottom: 0, width: 0 };
      return { top: r.top, bottom: r.bottom, left: 0, right: r.width ?? 0, width: r.width ?? 0, height: r.bottom - r.top, x: 0, y: r.top, toJSON: () => ({}) } as DOMRect;
    };
  });
  afterEach(() => {
    Element.prototype.getBoundingClientRect = realRect;
    rects.clear();
    document.body.innerHTML = "";
  });

  function phone(): { header: HTMLElement; nav: HTMLElement; banner: HTMLElement } {
    const header = put('<header style="position: sticky"></header>');
    const nav = put('<nav aria-label="Mobile navigation" style="position: fixed"></nav>');
    const banner = put('<div data-testid="consent-banner" style="position: fixed"></div>');
    at(header, 0, 57);
    at(nav, 496, 553);
    at(banner, 446, 496);
    return { header, nav, banner };
  }

  it("is under the sticky header and above the tab bar and the privacy banner", () => {
    phone();
    expect(clearArea(document, 553)).toEqual({ top: 57, bottom: 446 });
  });

  it("is the whole screen with no bars: a wide screen hides the tab bar", () => {
    const { nav, banner, header } = phone();
    at(nav, 0, 0, 0);
    banner.remove();
    header.style.position = "static";
    expect(clearArea(document, 800)).toEqual({ top: 0, bottom: 800 });
  });

  it("counts a bar only where it is fixed over the page", () => {
    const { nav, banner } = phone();
    // A banner drawn in the page, not over it, covers nothing.
    banner.style.position = "static";
    expect(clearArea(document, 553)).toEqual({ top: 57, bottom: 496 });
    nav.style.position = "static";
    expect(clearArea(document, 553)).toEqual({ top: 57, bottom: 553 });
  });

  it("reads an answer's lines from inside its button", () => {
    phone();
    const bar = put('<section data-testid="five-card-bar"></section>');
    const answer = put('<button data-testid="tap-3"><span>🎬</span><span>Name</span></button>');
    const [picture, name] = Array.from(answer.children);
    at(bar, 200, 256);
    at(answer, 390, 470);
    at(picture, 400, 432);
    at(name, 436, 456);
    const move = () => scrollToShowOnPage(document, 553, '[data-testid^="tap-"]', '[data-testid="five-card-bar"]');
    expect(move()).toBe(470 + VIEW_MARGIN_PX - 446);
    at(name, 426, 446);
    expect(move()).toBe(0);
  });

  it("shows all of a line of text, where a button may be covered in part", () => {
    phone();
    const score = put('<h2 data-testid="five-card-score"></h2>');
    const line = put('<p data-testid="five-card-bots"></p>');
    at(score, 200, 240);
    const move = () => scrollToShowOnPage(document, 553, '[data-testid="five-card-bots"]', '[data-testid="five-card-score"]');
    // Three lines of it: two show over the bars at 446, and the last is behind them.
    at(line, 400, 460);
    expect(move()).toBe(460 + VIEW_MARGIN_PX - 446);
    at(line, 386, 446);
    expect(move()).toBe(0);
    // The score never leaves the screen for it.
    at(line, 600, 660);
    expect(move()).toBe(200 - 57);
  });

  it("says whether something shows clear of the bars now", () => {
    const { banner } = phone();
    const line = put("<a>Get the app</a>");
    expect(isInClearView(line, 553)).toBe(false);
    at(line, 446, 490);
    expect(isInClearView(line, 553)).toBe(false);
    at(line, 402, 446);
    expect(isInClearView(line, 553)).toBe(true);
    // Under the site header, once the page has moved past it.
    at(line, 30, 74);
    expect(isInClearView(line, 553)).toBe(false);
    at(line, 446, 490);
    banner.remove();
    expect(isInClearView(line, 553)).toBe(true);
  });

  it("without the privacy banner, reaches down to the tab bar", () => {
    const { banner } = phone();
    banner.remove();
    expect(clearArea(document, 553)).toEqual({ top: 57, bottom: 496 });
  });

  it("stops at the game's own button while that is stuck on top of the bars, and not otherwise", () => {
    phone();
    const cta = put('<div data-testid="lock-button-sticky" style="position: sticky"></div>');
    at(cta, 386, 438);
    expect(clearArea(document, 553)).toEqual({ top: 57, bottom: 386 });
    // In the page, under the answers, far from the bars: it is not in the way.
    at(cta, 620, 672);
    expect(clearArea(document, 553)).toEqual({ top: 57, bottom: 446 });
    at(cta, 200, 252);
    expect(clearArea(document, 553)).toEqual({ top: 57, bottom: 446 });
    // The same place, but not a sticking button.
    at(cta, 386, 438);
    cta.style.position = "static";
    expect(clearArea(document, 553)).toEqual({ top: 57, bottom: 446 });
  });

  it("stops under the board of scores when that is above the card and sticks", () => {
    phone();
    const board = put('<div data-testid="board" style="position: sticky; top: 56px"></div>');
    // In the page at 68 to 130 now: 62 tall, and it will stick at 56.
    at(board, 68, 130);
    expect(clearArea(document, 553, 285)).toEqual({ top: 56 + 62, bottom: 446 });
    // Under the card (an ad visitor's first card): it never sticks over it.
    at(board, 520, 582);
    expect(clearArea(document, 553, 285)).toEqual({ top: 57, bottom: 446 });
    // Above the card but not a sticking board.
    at(board, 68, 130);
    board.style.position = "static";
    expect(clearArea(document, 553, 285)).toEqual({ top: 57, bottom: 446 });
    // With no offset of its own it sticks under the header.
    board.style.position = "sticky";
    board.style.top = "";
    expect(clearArea(document, 553, 285)).toEqual({ top: 57 + 62, bottom: 446 });
  });

  it("keeps the card's words under a board that will stick", () => {
    phone();
    const board = put('<div data-testid="board" style="position: sticky; top: 56px"></div>');
    at(board, 68, 130);
    const card = put('<section data-testid="card"><h2 data-testid="prompt"></h2><button data-testid="tap-0"></button></section>');
    at(card, 285, 900);
    at(card.querySelector('[data-testid="prompt"]')!, 330, 400);
    at(card.querySelector('[data-testid="tap-0"]')!, 700, 820);
    // The answer wants 382 more; the words can give up 330 - 8 - (56 + 62).
    expect(scrollToShowOnPage(document, 553, '[data-testid^="tap-"]', '[data-testid="card"] [data-testid="prompt"]')).toBe(330 - VIEW_MARGIN_PX - 118);
  });

  it("measures the card and its answers by selector", () => {
    phone();
    const card = put('<section data-testid="card"><button data-testid="tap-0"></button><button data-testid="tap-1"></button><button data-testid="other"></button></section>');
    at(card, 285, 620);
    at(card.querySelector('[data-testid="tap-0"]')!, 441, 505);
    at(card.querySelector('[data-testid="tap-1"]')!, 535, 599);
    at(card.querySelector('[data-testid="other"]')!, 900, 960);
    expect(scrollToShowOnPage(document, 553, '[data-testid="card"] [data-testid^="tap-"]', '[data-testid="card"]')).toBe(599 + VIEW_MARGIN_PX - 446);
    // No such anchor, or answers not drawn: nothing moves.
    expect(scrollToShowOnPage(document, 553, '[data-testid^="tap-"]', '[data-testid="nope"]')).toBe(0);
    expect(scrollToShowOnPage(document, 553, '[data-testid="nope"]', '[data-testid="card"]')).toBe(0);
  });

  it("keeps the highest of several named things on screen, and ignores one that is not drawn", () => {
    phone();
    const note = put('<p data-testid="note"></p>');
    const card = put('<section data-testid="card"><h2 data-testid="prompt"></h2><button data-testid="tap-0"></button></section>');
    at(card, 285, 620);
    at(card.querySelector('[data-testid="prompt"]')!, 330, 370);
    at(card.querySelector('[data-testid="tap-0"]')!, 535, 599);
    const both = '[data-testid="note"], [data-testid="prompt"]';
    // The note is in the page but not drawn: the card's words decide, and the answer gets all it wants.
    expect(scrollToShowOnPage(document, 553, '[data-testid^="tap-"]', both)).toBe(599 + VIEW_MARGIN_PX - 446);
    // Drawn above the card, the note decides: the page stops when it reaches the header.
    at(note, 180, 228);
    expect(scrollToShowOnPage(document, 553, '[data-testid^="tap-"]', both)).toBe(180 - VIEW_MARGIN_PX - 57);
    // Whichever is written first, the higher one decides.
    expect(scrollToShowOnPage(document, 553, '[data-testid^="tap-"]', '[data-testid="prompt"], [data-testid="note"]')).toBe(180 - VIEW_MARGIN_PX - 57);
    // Drawn below the words, it changes nothing.
    at(note, 400, 430);
    expect(scrollToShowOnPage(document, 553, '[data-testid^="tap-"]', both)).toBe(599 + VIEW_MARGIN_PX - 446);
    // First in the page but drawn lower: the words, higher on the screen, still decide.
    at(card.querySelector('[data-testid="prompt"]')!, 100, 140);
    expect(scrollToShowOnPage(document, 553, '[data-testid^="tap-"]', both)).toBe(100 - VIEW_MARGIN_PX - 57);
  });
});
