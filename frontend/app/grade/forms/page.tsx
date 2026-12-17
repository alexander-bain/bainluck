"use client";

/**
 * Call 411 — Retire /grade/forms: the frozen Nov 26 deck has ended markets
 * shown as open, so it is retired from grading. Existing stored answers stay
 * intact.
 */

import Link from "next/link";
import { useEffect } from "react";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import { setDiscoverLearningGate } from "@/lib/discoverInteractions";

export default function GradeFormsDeckPage() {
  usePageTracking({ pageType: "admin_grade" });
  useScrollDepth({ pageType: "admin_grade" });
  useEngagementTime({ pageType: "admin_grade" });

  useEffect(() => {
    setDiscoverLearningGate(() => false);
    return () => setDiscoverLearningGate(null);
  }, []);

  return (
    <main className="min-h-screen bg-surface-deep px-4 py-10">
      <div className="mx-auto max-w-md rounded-xl border border-surface-border bg-surface-card p-6 text-text-primary shadow-sm">
        <h1 className="text-lg font-semibold text-text-primary">Forms pile sort retired</h1>
        <p className="mt-2 text-sm text-text-secondary" data-testid="forms-retired-notice">
          This frozen deck had ended markets shown as open, so grading on it is retired. Existing
          stored answers stay intact.
        </p>
        <Link
          href="/grade/label"
          data-testid="forms-retired-inbox-link"
          className="mt-4 inline-flex min-h-11 items-center rounded-lg border border-surface-border bg-surface-elevated px-4 text-sm font-semibold text-text-primary hover:border-accent-brand"
        >
          Open the labeling inbox
        </Link>
      </div>
    </main>
  );
}
