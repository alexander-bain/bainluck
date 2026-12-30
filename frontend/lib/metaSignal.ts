/**
 * Tell Meta that a visitor from one of its ads played card 5 (ruling 924, #15273).
 *
 * One signal per game, and Meta's code is fetched only then, so a visitor who
 * leaves earlier, declines or came from anywhere else never loads it. Its
 * automatic collection of clicks and page details is off and no page view is
 * sent. What Meta still gets from any request (address of the page, IP address,
 * browser, its cookies) is on /privacy, and a test keeps those words there for
 * as long as an id is set here.
 *
 * To switch it off: set NEXT_PUBLIC_META_SIGNAL to "off" on Vercel and redeploy,
 * or empty the id below.
 */
import { getStoredConsent } from "@/lib/analytics/config";
import { readLabTraffic } from "@/lib/analytics/labTraffic";
import { getTelemetryConsent } from "@/lib/analytics/telemetryConsent";
import { isMetaAdVisit, metaNoticeWasShown, metaWasAccepted } from "@/lib/metaAdVisit";

/** Public by design: it is in every page that uses Meta's code. */
export const META_DATASET_ID = "1508258481431941";
const META_SCRIPT = "https://connect.facebook.net/en_US/fbevents.js";

type Fbq = ((...args: unknown[]) => void) & {
  callMethod?: (...args: unknown[]) => void;
  queue: unknown[][];
  push: unknown;
  loaded: boolean;
  version: string;
  disablePushState: boolean;
};
type MetaWindow = Window & { fbq?: Fbq; _fbq?: Fbq };

let sent = false;

function browserAsksNotToBeTracked(): boolean {
  const nav = navigator as Navigator & { globalPrivacyControl?: boolean };
  return nav.globalPrivacyControl === true || nav.doNotTrack === "1";
}

/**
 * Whether this visitor's fifth card may be told to Meta. Someone who has not
 * answered the notice counts only once the notice naming Meta was on screen.
 */
export function mayTellMeta(): boolean {
  if (typeof window === "undefined" || !META_DATASET_ID) return false;
  if (process.env.NEXT_PUBLIC_META_SIGNAL === "off") return false;
  if (!isMetaAdVisit() || browserAsksNotToBeTracked() || readLabTraffic()) return false;
  // The stored choice too: another tab may have said no a moment ago.
  const choices = [getTelemetryConsent(), getStoredConsent()];
  if (choices.includes("none") || choices.includes("analytics")) return false;
  return choices.includes("all") ? metaWasAccepted() : metaNoticeWasShown();
}

function startMeta(): Fbq {
  const w = window as MetaWindow;
  if (w.fbq) return w.fbq;
  // Meta's own starter, written out: calls wait in a queue until its script arrives.
  const fbq = function (...args: unknown[]) {
    if (fbq.callMethod) fbq.callMethod(...args);
    else fbq.queue.push(args);
  } as Fbq;
  fbq.push = fbq;
  fbq.loaded = true;
  fbq.version = "2.0";
  fbq.queue = [];
  // Moving between our pages must not send anything.
  fbq.disablePushState = true;
  w.fbq = fbq;
  w._fbq = fbq;
  fbq("set", "autoConfig", false, META_DATASET_ID);
  fbq("init", META_DATASET_ID);
  const script = document.createElement("script");
  script.async = true;
  script.src = META_SCRIPT;
  document.head.appendChild(script);
  return fbq;
}

/** Returns whether the signal was handed to Meta's code. Never throws into the game. */
export function tellMetaCardFivePlayed(): boolean {
  try {
    if (sent || !mayTellMeta()) return false;
    sent = true;
    startMeta()("trackSingle", META_DATASET_ID, "ViewContent");
    return true;
  } catch {
    return false;
  }
}

export function resetMetaSignalForTests(): void {
  sent = false;
}
