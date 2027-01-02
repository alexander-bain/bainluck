// What a finger can reach when a screen of the game comes up on a short phone (#15273).
//
// The game puts a new card at the top of the page. On a short screen the board, the fifteen
// marks and the card's own words fill it, and the answers sit under the tab bar and the privacy
// banner, or below the fold. For someone who came from a paid ad a tap IS the answer, so the
// page moves just far enough that the answers can be tapped, and no farther: the card's own
// words never go under the site header or the board of scores that sticks beneath it.
//
// This file is the arithmetic and the measuring. It moves nothing by itself.

/** The top and bottom of something, in the viewport's own pixels. */
export interface Span {
  top: number;
  bottom: number;
}

/** Enough of a button to see and tap. */
export const ENOUGH_TO_TAP_PX = 44;

/** Air kept between what is shown and the edge of the clear area. */
export const VIEW_MARGIN_PX = 8;

/** How close to the bars the game's sticking button sits while it is stuck (its own 8px gap, and slack). */
const STUCK_GAP_PX = 24;

/** Whether enough of it shows between the bars to be seen and tapped. */
function showsEnough(t: Span, clear: Span): boolean {
  const visible = Math.min(t.bottom, clear.bottom) - Math.max(t.top, clear.top);
  return visible >= Math.min(ENOUGH_TO_TAP_PX, t.bottom - t.top);
}

/**
 * How far down to move the page so the targets can be read and tapped. 0 when they already can.
 *
 * `clear` is the part of the screen nothing sticks over. `anchorTop` is the top of what must
 * stay on screen (the card): the page never moves so far that it would leave the clear area.
 * `words` are what the targets say. A tall button can show enough of itself to tap while the name
 * at its foot is covered, so the names have to clear the bars too. For them alone the anchor may
 * give up the air above it.
 */
export function scrollToShow(targets: readonly Span[], anchorTop: number, clear: Span, words: readonly Span[] = []): number {
  const shown = targets.filter((t) => t.bottom > t.top);
  if (shown.length === 0 || clear.bottom <= clear.top) return 0;
  const covered = Math.max(0, ...words.map((w) => w.bottom - clear.bottom));
  if (covered === 0 && shown.every((t) => showsEnough(t, clear))) return 0;
  const lowest = Math.max(...shown.map((t) => t.bottom));
  const wanted = lowest + VIEW_MARGIN_PX - clear.bottom;
  const room = anchorTop - clear.top;
  const forWords = covered > 0 ? Math.min(covered + VIEW_MARGIN_PX, room) : 0;
  return Math.max(0, Math.round(Math.max(Math.min(wanted, room - VIEW_MARGIN_PX), forWords)));
}

function spanOf(el: Element | null): Span | null {
  if (!el) return null;
  const rect = el.getBoundingClientRect();
  if (rect.height <= 0 || rect.width <= 0) return null;
  return { top: rect.top, bottom: rect.bottom };
}

/**
 * The part of the screen with nothing stuck over it once the page has moved: under the site
 * header and the game's board (which sticks under the header when it is above `anchorTop`),
 * above the bars at the bottom.
 */
export function clearArea(doc: Document, viewportHeight: number, anchorTop: number = Number.POSITIVE_INFINITY): Span {
  const styleOf = (el: Element) => doc.defaultView?.getComputedStyle(el);
  let top = 0;
  const header = doc.querySelector("header");
  const headerSpan = spanOf(header);
  if (header && headerSpan) {
    const position = styleOf(header)?.position;
    if (position === "sticky" || position === "fixed") top = Math.max(0, headerSpan.bottom);
  }
  // The board of scores sticks under the header as soon as the page moves past it.
  const board = doc.querySelector('[data-testid="board"]');
  const boardSpan = spanOf(board);
  if (board && boardSpan && boardSpan.top < anchorTop && styleOf(board)?.position === "sticky") {
    const sticksAt = Number.parseFloat(styleOf(board)?.top ?? "");
    top = (Number.isFinite(sticksAt) ? sticksAt : top) + (boardSpan.bottom - boardSpan.top);
  }
  let bottom = viewportHeight;
  // The tab bar and the privacy banner are fixed to the bottom of the screen.
  for (const selector of ['nav[aria-label="Mobile navigation"]', '[data-testid="consent-banner"]']) {
    const el = doc.querySelector(selector);
    const span = spanOf(el);
    if (!el || !span) continue;
    if (styleOf(el)?.position !== "fixed") continue;
    if (span.top < bottom && span.top > top) bottom = span.top;
  }
  // The game's own button sticks just above them while it is stuck, and is part of the page
  // when it is not. It counts only while it sits on top of the bars.
  const cta = doc.querySelector('[data-testid="lock-button-sticky"]');
  const ctaSpan = spanOf(cta);
  if (cta && ctaSpan && styleOf(cta)?.position === "sticky") {
    const sitsOnTheBars = Math.abs(bottom - ctaSpan.bottom) <= STUCK_GAP_PX;
    if (sitsOnTheBars && ctaSpan.top > top) bottom = ctaSpan.top;
  }
  return { top, bottom };
}

/** Whether `el` is on the screen now with none of the bars over it. */
export function isInClearView(el: Element, viewportHeight: number): boolean {
  const span = spanOf(el);
  return span !== null && showsEnough(span, clearArea(el.ownerDocument, viewportHeight, span.top));
}

/** Measure the page and say how far to move it. `targets` and `anchor` are CSS selectors. */
export function scrollToShowOnPage(doc: Document, viewportHeight: number, targets: string, anchor: string): number {
  // `anchor` may name several things that must stay on screen: the highest one drawn decides.
  let anchorSpan: Span | null = null;
  doc.querySelectorAll(anchor).forEach((el) => {
    const span = spanOf(el);
    if (span && (anchorSpan === null || span.top < anchorSpan.top)) anchorSpan = span;
  });
  if (!anchorSpan) return 0;
  const anchorTop = (anchorSpan as Span).top;
  const spans: Span[] = [];
  const words: Span[] = [];
  doc.querySelectorAll(targets).forEach((el) => {
    const span = spanOf(el);
    if (!span) return;
    spans.push(span);
    // A line of text is there to be read, not tapped, so all of it has to clear the bars.
    if (el.tagName === "P") words.push(span);
    // An answer's picture and its lines are the button's own children.
    for (const child of Array.from(el.children)) {
      const line = spanOf(child);
      if (line) words.push(line);
    }
  });
  return scrollToShow(spans, anchorTop, clearArea(doc, viewportHeight, anchorTop), words);
}

/** An answer's percentages, choice rows, and the words that explain them: what the button under it must not cover. */
const ANSWER_TO_READ = '[data-testid="context"], [data-testid^="world-number"], [data-testid="row-percent"], [data-testid="choices"]';

/** Where the answer's percentages and explanation are now, or null when `cta` isn't under one. */
function answerToRead(cta: HTMLElement | null): Span | null {
  const answer = cta?.closest?.("section");
  if (!answer) return null;
  const read = Array.from(answer.querySelectorAll(ANSWER_TO_READ), spanOf).filter((s): s is Span => s !== null);
  if (read.length === 0) return null;
  return { top: Math.min(...read.map((s) => s.top)), bottom: Math.max(...read.map((s) => s.bottom)) };
}

/** Bottom space reserved by fixed navigation and privacy bars (even if a bar is mid-slide animation). */
function fixedBottomBarReserve(doc: Document, win: Window): number {
  let reserve = 0;
  const nav = doc.querySelector('nav[aria-label="Mobile navigation"]');
  const navSpan = spanOf(nav);
  const navPos = nav ? win.getComputedStyle(nav).position : "";
  const navHeight = navSpan && navPos === "fixed" ? Math.max(0, win.innerHeight - navSpan.top) : 0;
  if (navHeight > 0) reserve = navHeight;

  const banner = doc.querySelector('[data-testid="consent-banner"]');
  const bannerSpan = spanOf(banner);
  const bannerPos = banner ? win.getComputedStyle(banner).position : "";
  if (bannerSpan && bannerPos === "fixed") {
    const bannerHeight = bannerSpan.bottom - bannerSpan.top;
    const fromBottom = Math.max(0, win.innerHeight - bannerSpan.top);
    // While `animate-slide-up` runs, `top` starts below the viewport even though full height is known.
    const resting = navHeight + bannerHeight;
    reserve = Math.max(reserve, fromBottom, resting);
  }

  return reserve > 0 ? reserve + VIEW_MARGIN_PX : 0;
}

/**
 * Whether the button under an answer, pinned above the bars, would sit on the answer's percentages
 * or explanation with the page at its top. `cta` keeps its `bottom` when it isn't pinned, so the
 * answer is the same in both states and the button can't flip back and forth. Also measures the
 * fixed bottom bars directly so WebKit's `bottom: auto` on `!static` elements (or a privacy banner
 * updating after first paint / mid-slide animation) cannot leave the button covering the readout.
 */
export function pinnedButtonCovers(cta: HTMLElement | null): boolean {
  const win = cta?.ownerDocument.defaultView;
  const read = answerToRead(cta);
  if (!cta || !win || !read) return false;
  const height = cta.getBoundingClientRect().height;
  if (height <= 0) return false;
  const cssGap = Number.parseFloat(win.getComputedStyle(cta).bottom);
  const barGap = fixedBottomBarReserve(cta.ownerDocument, win);
  const gap = Number.isFinite(cssGap) ? Math.max(cssGap, barGap) : barGap;
  if (gap <= 0) return false;
  return read.bottom + win.scrollY + VIEW_MARGIN_PX > win.innerHeight - gap - height;
}

/**
 * How far to move the page as an answer comes up (down is positive, 0 to leave it).
 *
 * The question may have left the page scrolled past where the answer starts. So the page goes back
 * far enough to show the answer from its first line (`first`), and to a button in its own place
 * under it (`button`; null while it is pinned, and so on screen anyway) when the two fit together.
 * When they don't, the answer wins.
 */
export function scrollForAnswer(first: number, button: Span | null, clear: Span): number {
  const most = first - VIEW_MARGIN_PX - clear.top;
  if (button) {
    const least = button.bottom + VIEW_MARGIN_PX - clear.bottom;
    if (least <= most) return Math.round(Math.min(Math.max(0, least), most));
  }
  return Math.round(Math.min(0, most));
}

/**
 * Whether the board of scores comes above this answer on the page. Asked of the page's order, not
 * of where things are now: past the top, the answer's first line can be higher than the stuck board.
 */
function boardIsAbove(answer: Element): boolean {
  const board = answer.ownerDocument.querySelector('[data-testid="board"]');
  if (!board) return false;
  const order = Number.parseInt(answer.ownerDocument.defaultView?.getComputedStyle(answer).order ?? "", 10);
  if (order < 0) return false;
  return Boolean(board.compareDocumentPosition(answer) & 4); // DOCUMENT_POSITION_FOLLOWING
}

/** Measure the answer over `cta` and say how far to move the page. */
export function scrollForAnswerOnPage(cta: HTMLElement | null, inItsPlace: boolean): number {
  const win = cta?.ownerDocument.defaultView;
  const read = answerToRead(cta);
  const answer = cta?.closest?.("section");
  if (!cta || !win || !read || !answer) return 0;
  const button = spanOf(cta);
  // The top of the panel, not a line looked up by name: each answer screen opens with its own.
  const first = Math.min(read.top, spanOf(answer)?.top ?? read.top);
  // The board counts as stuck over the page when it is above the answer, and never otherwise.
  const under = boardIsAbove(answer) ? Number.POSITIVE_INFINITY : Number.NEGATIVE_INFINITY;
  return scrollForAnswer(first, inItsPlace ? button : null, clearArea(cta.ownerDocument, win.innerHeight, under));
}
