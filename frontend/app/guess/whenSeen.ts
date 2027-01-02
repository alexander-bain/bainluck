/**
 * Calls `seen` once, when half of `el` is on the screen and above the phone's tab bar. What is drawn
 * further down a page than anybody scrolls has not been read. Where a browser can't tell, drawn counts.
 */
export function whenSeen(el: Element, seen: () => void): () => void {
  if (typeof IntersectionObserver === "undefined") {
    seen();
    return () => {};
  }
  const observer = new IntersectionObserver(
    (entries) => {
      if (!entries.some((entry) => entry.isIntersecting)) return;
      observer.disconnect();
      seen();
    },
    { threshold: 0.5, rootMargin: "0px 0px -57px 0px" },
  );
  observer.observe(el);
  return () => observer.disconnect();
}
