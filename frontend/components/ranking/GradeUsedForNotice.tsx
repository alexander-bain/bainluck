"use client";

import {
  CALL379_USED_FOR_COPY,
  type GradeUsedForSurface,
} from "@/lib/ranking/usedForPurpose379";

interface GradeUsedForNoticeProps {
  surface: GradeUsedForSurface;
  className?: string;
}

/**
 * Call 379 item 3 (#14562): consistent "What these answers are used for" block
 * rendered on completion across the twelve website-only grading screens.
 */
export default function GradeUsedForNotice({
  surface,
  className = "",
}: GradeUsedForNoticeProps) {
  return (
    <div
      data-testid={`grade-used-for-${surface}`}
      className={`rounded-lg border border-surface-border bg-surface-deep p-3 ${className}`.trim()}
    >
      <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
        What these answers are used for
      </p>
      <p className="mt-1 text-sm text-text-primary">{CALL379_USED_FOR_COPY[surface]}</p>
    </div>
  );
}
