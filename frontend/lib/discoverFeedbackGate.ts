/**
 * #9643 — WHO MAY TEACH DISCOVER.
 *
 * A swipe (or its button twin: thumbs up / "less like this") is preference
 * feedback. It writes the local profile (`recordDiscoverInteraction`), queues a
 * server interaction (`sendDiscoverInteraction`) and, for a dismiss, the local
 * dismiss set. v3 rule: only a signed-in reader teaches the feed. A signed-out
 * reader who swipes is invited to sign in instead, and nothing is written.
 *
 * Three states, not two, because auth restore is asynchronous:
 *
 *   learn  — resolved, signed in, with a stable uid. Feedback proceeds.
 *   invite — resolved and signed out. Feedback is refused; the page offers
 *            sign-in.
 *   hold   — auth still resolving, or a user object without a uid yet. Feedback
 *            is refused SILENTLY: this may be a signed-in reader mid-restore, and
 *            telling them to sign in would be wrong.
 *
 * A refused attempt is dropped, never queued. Signing in afterwards does not
 * replay it — the first thing a new account learns from is its own first swipe.
 *
 * Two layers. The writers themselves refuse anything but `learn`
 * (`setDiscoverLearningGate` in `lib/discoverInteractions.ts`), which covers
 * impressions, taps, shares and expands too. This file's attempt decision is the
 * UI half: an explicit like / dismiss is refused before the card changes state,
 * and a signed-out reader is shown the invitation.
 */

import { createContext, useContext } from "react";

export type DiscoverLearningState = "learn" | "invite" | "hold";
export type DiscoverFeedbackKind = "like" | "dismiss";

export interface DiscoverLearningAuth {
  isLoading: boolean;
  isAuthenticated: boolean;
  uid: string | null | undefined;
}

export function resolveDiscoverLearning(auth: DiscoverLearningAuth): DiscoverLearningState {
  if (auth.isLoading) return "hold";
  if (!auth.isAuthenticated) return "invite";
  return auth.uid ? "learn" : "hold";
}

export interface DiscoverFeedbackDecision {
  /** The card may record the feedback and run its dismiss. */
  proceed: boolean;
  /** The page should open the sign-in invitation. */
  invite: boolean;
}

export interface DiscoverDismissDecision {
  /** Whether the dismiss may record feedback/profile/durable storage. */
  proceedFeedback: boolean;
  /** Whether the card should leave the visible feed for this visit. */
  hideForVisit: boolean;
  /** Whether to show the sign-in invitation on this dismiss. */
  invite: boolean;
}

export function decideDiscoverFeedbackAttempt(state: DiscoverLearningState): DiscoverFeedbackDecision {
  if (state === "learn") return { proceed: true, invite: false };
  if (state === "invite") return { proceed: false, invite: true };
  return { proceed: false, invite: false };
}

/**
 * Decision 612 / Call 133: signed-out dismiss hides the card for this visit on-device only,
 * records nothing, and offers the sign-in invitation at most once per visit.
 */
export function decideDiscoverDismissAttempt(
  state: DiscoverLearningState,
  inviteAlreadyOffered: boolean,
): DiscoverDismissDecision {
  if (state === "learn") return { proceedFeedback: true, hideForVisit: true, invite: false };
  if (state === "invite") return { proceedFeedback: false, hideForVisit: true, invite: !inviteAlreadyOffered };
  return { proceedFeedback: false, hideForVisit: false, invite: false };
}

/**
 * Run one provider sign-in from the invitation. A cancelled popup or a provider
 * error must leave the feed usable, so the rejection is absorbed here (the auth
 * hook already surfaces `authError`) and `onSettled` always runs — the page uses
 * it to close the invitation either way.
 */
export async function runDiscoverInviteSignIn(
  signIn: () => Promise<void>,
  onSettled: () => void,
): Promise<void> {
  try {
    await signIn();
  } catch {
    // Cancelled or failed: browsing continues signed out.
  } finally {
    onSettled();
  }
}

/**
 * The page's attempt handler, for explicit feedback controls deep in the card
 * tree (the bundle action bar) that the page does not render directly. Absent ⇒
 * every attempt proceeds, as before; the writers' own gate still applies.
 */
export const DiscoverFeedbackAttemptContext = createContext<((kind?: DiscoverFeedbackKind) => boolean) | null>(null);

export function useDiscoverFeedbackAttempt(): ((kind?: DiscoverFeedbackKind) => boolean) | null {
  return useContext(DiscoverFeedbackAttemptContext);
}
