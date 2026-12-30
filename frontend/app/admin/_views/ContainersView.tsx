"use client";

/**
 * Decision 386: A (#12221 Item 9) — Private preview of dynamic Kit container pages
 * side-by-side at 390 px in Light & Dark.
 */

import { useEffect, useState } from "react";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import {
  KitContainerPageView,
  type KitContainerPagesPreviewResponse,
} from "@/components/collections/KitContainerPageView";
import { adminFetchJSON } from "@/lib/adminFetch";

import { formatCaptureTimePT } from "./captureTime";

export default function ContainersView() {
  const { secret, clearSecret } = useAdminAuth();
  const [payload, setPayload] = useState<KitContainerPagesPreviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [showDebug, setShowDebug] = useState(false);

  useEffect(() => {
    setShowDebug(new URLSearchParams(window.location.search).get("debug") === "1");
  }, []);

  useEffect(() => {
    if (!secret) return;
    let cancelled = false;
    setLoading(true);
    setErrorMsg(null);
    adminFetchJSON<KitContainerPagesPreviewResponse>("/api/containers/preview/kit-pages", secret)
      .then((res) => {
        if (!cancelled) {
          if (res.status === "error") {
            setErrorMsg(res.error || "Could not load Kit container preview pages from cache.");
            setPayload(null);
            setLoading(false);
            return;
          }
          setPayload(res);
          setLoading(false);
        }
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        const msg = err instanceof Error ? err.message : String(err);
        if (msg.includes("401") || msg.includes("403")) {
          clearSecret({ rejected: true });
          return;
        }
        setErrorMsg(`Could not load Kit container preview pages (${msg})`);
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [secret, clearSecret]);

  return (
    <div className="max-w-[860px] space-y-6">
        <div>
          <h2 className="text-lg font-bold text-text-primary">Pages for sets of markets that have none yet</h2>
          <p className="mt-1 text-sm leading-relaxed text-text-secondary-strong">
            Drawn at phone width, in the light and dark looks the iPhone app uses. Preview only: readers do
            not see these.
          </p>
          {payload?.snapshot_captured_at && (
            <p className="mt-1.5 text-[11px] font-medium text-text-muted">
              Saved {formatCaptureTimePT(payload.snapshot_captured_at)}
              {payload.deck_id ? ` · Deck ${payload.deck_id}` : ""}
            </p>
          )}
          {payload?.coverage_partial && (
            <div
              data-testid="kit-preview-coverage-partial"
              className="mt-2 rounded-lg border border-accent-warning/40 bg-accent-warning/10 px-2.5 py-1.5 text-xs font-medium text-kit-warn"
            >
              One of tonight&apos;s coverage checks failed, so some pages may repeat sets that already exist.
            </div>
          )}
        </div>

        {loading && (
          <div className="rounded-xl border border-surface-border bg-surface-card p-6 text-center text-sm text-text-secondary">
            Loading…
          </div>
        )}

        {errorMsg && (
          <div className="rounded-xl border border-accent-danger/40 bg-surface-card p-4 text-xs font-medium text-accent-danger">
            {errorMsg}
          </div>
        )}

        {!loading && !errorMsg && payload && (payload.status === "not_built_yet" || payload.pages.length === 0) && (
          <div
            data-testid="kit-preview-not-built"
            className="rounded-xl border border-surface-border bg-surface-card p-6 text-center text-sm text-text-secondary"
          >
            Nothing built yet. These are made overnight.
          </div>
        )}

        {payload && payload.pages.length > 0 && (
          <div className="space-y-8">
            {payload.pages.map((page) => (
              <div key={page.slug} className="space-y-2">
                <div className="flex items-center justify-between px-1 text-xs font-semibold text-text-secondary">
                  <span>{page.title} ({page.slug})</span>
                  <span>{page.section_count} distinct shapes · {page.market_count} markets</span>
                </div>
                <div className="flex flex-wrap gap-6">
                  <div className="w-[390px] max-w-full shrink-0 space-y-1">
                    <div className="px-1 text-[10px] font-bold uppercase tracking-wider text-text-muted">
                      Light · 390 px
                    </div>
                    <KitContainerPageView page={page} surfaceScheme="light" showDebugMeta={showDebug} />
                  </div>
                  <div className="w-[390px] max-w-full shrink-0 space-y-1">
                    <div className="px-1 text-[10px] font-bold uppercase tracking-wider text-text-muted">
                      Dark · 390 px
                    </div>
                    <KitContainerPageView page={page} surfaceScheme="dark" showDebugMeta={showDebug} />
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
    </div>
  );
}
