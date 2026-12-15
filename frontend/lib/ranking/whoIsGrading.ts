import type { AdminAuthMode } from "@/lib/adminAuthState";
import { normalizeGraderName } from "@/lib/ranking/gradeSession";

export interface WhoIsGradingInput {
  mode?: AdminAuthMode | null;
  displayName?: string | null;
  email?: string | null;
  explicitName?: string | null;
  storedName?: string | null;
  fallbackName?: string | null;
}

/**
 * Call 377 item 2 (#14562): single shared identity resolver used by both the
 * labeling inbox probes and the destination grading screens so they never
 * disagree on who is grading.
 */
export function resolveWhoIsGrading({
  mode,
  displayName,
  email,
  explicitName,
  storedName,
  fallbackName,
}: WhoIsGradingInput): string {
  const explicit = normalizeGraderName(explicitName || "");
  if (explicit) return explicit;

  if (mode === "account") {
    const accountName =
      normalizeGraderName(displayName || "") ||
      normalizeGraderName(email ? email.split("@")[0] : "");
    return accountName || normalizeGraderName(fallbackName || "") || "Helper";
  }

  return (
    normalizeGraderName(storedName || "") ||
    normalizeGraderName(displayName || "") ||
    normalizeGraderName(email ? email.split("@")[0] : "") ||
    normalizeGraderName(fallbackName || "") ||
    ""
  );
}
