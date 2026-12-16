export interface ReviewerContext {
  mode?: string | null;
  accessLevel?: string | null;
  email?: string | null;
  explicitReviewer?: string | null;
}

export const RANKING_REVIEWER_MAX_LEN = 100;

/**
 * Call 377 item 4 (#14562): stop hardcoding fixed `"alex"` / `"admin"`
 * reviewers in judgment POST payloads across Containers, Containers v2, Forms,
 * Sets v2, and Scout.
 *
 * - An explicit `?reviewer=` (only honored for owner / secret sessions) is forwarded.
 * - A signed-in non-owner account sends its account email (when known) or omits `reviewer`.
 * - The owner omits `reviewer` so the server applies its existing default as before.
 */
export function resolveGradingPostReviewer({
  mode,
  accessLevel,
  email,
  explicitReviewer,
}: ReviewerContext): string | undefined {
  const cleanExplicit = (explicitReviewer || "").trim();
  if (cleanExplicit && (accessLevel === "owner" || mode === "secret")) {
    return cleanExplicit.slice(0, RANKING_REVIEWER_MAX_LEN);
  }
  if (mode === "account" && accessLevel !== "owner") {
    const cleanEmail = (email || "").trim();
    return cleanEmail ? cleanEmail.slice(0, RANKING_REVIEWER_MAX_LEN) : undefined;
  }
  return undefined;
}

/**
 * Match restored judgment rows to the active grader so non-owner helpers see
 * only their own saved work and the owner sees owner rows without helper leakage.
 */
export function matchesGradingReviewerRow(
  rowReviewer: string | null | undefined,
  { mode, accessLevel, email, explicitReviewer }: ReviewerContext,
): boolean {
  const raw = (rowReviewer || "").trim().toLowerCase();
  const cleanExplicit = (explicitReviewer || "").trim().toLowerCase();
  if (cleanExplicit && (accessLevel === "owner" || mode === "secret")) {
    return raw === cleanExplicit;
  }
  if (mode === "account" && accessLevel !== "owner") {
    const cleanEmail = (email || "").trim().toLowerCase();
    return Boolean(cleanEmail && raw === cleanEmail);
  }
  const cleanEmail = (email || "").trim().toLowerCase();
  return !raw || raw === "alex" || raw === "admin" || (Boolean(cleanEmail) && raw === cleanEmail);
}

/** Scope local draft keys for non-owner accounts so helpers never collide in localStorage. */
export function scopedDraftStorageKey(
  baseKey: string,
  { mode, accessLevel, email, explicitReviewer }: ReviewerContext,
): string {
  const cleanExplicit = (explicitReviewer || "").trim();
  if (cleanExplicit && (accessLevel === "owner" || mode === "secret")) {
    return `${baseKey}:${cleanExplicit}`;
  }
  if (mode === "account" && accessLevel !== "owner") {
    const cleanEmail = (email || "").trim().toLowerCase();
    if (cleanEmail) return `${baseKey}:${cleanEmail}`;
  }
  return baseKey;
}
