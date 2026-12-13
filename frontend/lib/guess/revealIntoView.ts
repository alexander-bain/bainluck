"use client";

/**
 * Find the highest pixel Y coordinate occluded by fixed bottom overlays
 * (privacy consent banner, mobile bottom navigation bar, fixed dialogs).
 */
export function measureBottomOcclusionTop(
  win: Window | undefined = typeof window !== "undefined" ? window : undefined,
  doc: Document | undefined = typeof document !== "undefined" ? document : undefined,
): number {
  if (!win || !doc) return 0;
  const vh = win.innerHeight || doc.documentElement?.clientHeight || 0;
  if (vh <= 0) return 0;

  let top = vh;
  const overlays = doc.querySelectorAll<HTMLElement>(
    '[data-testid="consent-banner"], nav, [role="dialog"]',
  );
  overlays.forEach((node) => {
    const rect = node.getBoundingClientRect();
    if (rect.height <= 0 || rect.width <= 0) return;
    if (typeof win.getComputedStyle === "function") {
      const style = win.getComputedStyle(node);
      if (style.position !== "fixed" || style.display === "none" || style.visibility === "hidden") {
        return;
      }
    }
    if (rect.top > vh * 0.4 && rect.top < top && rect.bottom <= vh + 4) {
      top = rect.top;
    }
  });

  // Floor using the CSS variable published by ConsentBanner and mobile BottomNav (57px).
  const rootStyle =
    doc.documentElement && typeof win.getComputedStyle === "function"
      ? win.getComputedStyle(doc.documentElement)
      : null;
  const bannerRaw =
    doc.documentElement?.style.getPropertyValue("--consent-banner-height") ||
    rootStyle?.getPropertyValue("--consent-banner-height") ||
    "";
  const bannerHeight = Number.parseFloat(bannerRaw) || 0;
  const hasVisibleBanner = Boolean(doc.querySelector('[data-testid="consent-banner"]'));
  const mobileNavHeight = win.innerWidth > 0 && win.innerWidth < 768 ? 57 : 0;
  const cssFloor = vh - mobileNavHeight - (hasVisibleBanner ? bannerHeight : 0);

  return Math.max(0, Math.min(top, cssFloor));
}

/**
 * When a control expands choices beneath itself, scroll the window minimally
 * so the expanded container clears any fixed bottom chrome (tab bar, banner).
 */
export function scrollExpandedChoicesIntoView(
  el: HTMLElement | null,
  options: {
    marginPx?: number;
    win?: Window;
    doc?: Document;
  } = {},
): number {
  const win = options.win ?? (typeof window !== "undefined" ? window : undefined);
  const doc = options.doc ?? (typeof document !== "undefined" ? document : undefined);
  if (!el || !win || !doc) return 0;

  const marginPx = options.marginPx ?? 12;
  const occlusionTop = measureBottomOcclusionTop(win, doc);
  const safeBottom = occlusionTop - marginPx;
  const rect = el.getBoundingClientRect();
  if (rect.height <= 0 || rect.bottom <= safeBottom) return 0;

  const delta = Math.ceil(rect.bottom - safeBottom);
  if (typeof win.scrollBy === "function") {
    try {
      win.scrollBy({ top: delta, behavior: "auto" });
    } catch {
      win.scrollBy(0, delta);
    }
  }
  return delta;
}
