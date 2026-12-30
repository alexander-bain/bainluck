import { SIGNED_IN_MARKER } from "@/hooks/useAuth";
import type { AccountPitchMoment } from "./accountPitchMoments";
import { recordAccountAnswer } from "./funnelCount";

/** `useAuth` sets this mark when a sign-in goes through, before its promise ends. */
function signedInHere(): boolean {
  try {
    return window.localStorage.getItem(SIGNED_IN_MARKER) === "true";
  } catch {
    return false;
  }
}

/**
 * Signs in from one of the four places that ask for an account and counts a yes for
 * that place when it went through (#15210). A closed or failed sign-in window is no
 * answer. `start` runs at once, inside the tap, so the browser lets its window open.
 */
export async function signInFromMoment(
  moment: AccountPitchMoment,
  start: () => Promise<void> | void,
): Promise<void> {
  const before = signedInHere();
  await start();
  if (!before && signedInHere()) recordAccountAnswer(moment, "yes");
}
