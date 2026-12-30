/**
 * Who hears that we tell Meta about card 5, and whose yes covers it (ruling 924, #15273).
 *
 * Only a visit from one of our paid ads on Facebook or Instagram. The privacy
 * notice says so to that visitor, and nobody else's notice changes.
 */
import { isPaidAdLink } from "@/lib/guess/adLink";

const META_SOURCE = /^(?:meta|facebook|instagram|fb|ig)$/i;

/** An Accept pressed under these words. An older Accept was given when the notice said no ads. */
const ACCEPTED_KEY = "bainluck_meta_accepted";

let noticeShown = false;

export function isMetaAdVisit(search?: string): boolean {
  const raw = search ?? (typeof window === "undefined" ? "" : window.location.search);
  const params = new URLSearchParams(raw);
  return isPaidAdLink(params) && META_SOURCE.test((params.get("utm_source") ?? "").trim());
}

/** The notice naming Meta is on this visitor's screen. */
export function noteMetaNoticeShown(): void {
  noticeShown = true;
}

export function metaNoticeWasShown(): boolean {
  return noticeShown;
}

export function rememberMetaAccepted(): void {
  try {
    localStorage.setItem(ACCEPTED_KEY, "1");
  } catch {
    // Storage is blocked, so a later visit is treated as if nobody accepted.
  }
}

export function metaWasAccepted(): boolean {
  try {
    return localStorage.getItem(ACCEPTED_KEY) === "1";
  } catch {
    return false;
  }
}

export function resetMetaAdVisitForTests(): void {
  noticeShown = false;
}
