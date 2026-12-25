"use client";

/**
 * #13551 (Rulings 366: B & 367: A) — Card preview, Samples:
 * Renders all 8 Kit v1 worked examples at 390px directly from GET /api/containers/preview/kit-v1
 * using only the 4 generic layouts + 8 marks (variant is an optional hint only).
 */

import { useEffect, useState } from "react";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { KitCardRenderer } from "@/components/discover/kit/KitCardRenderer";
import type { KitV1PreviewResponse } from "@/components/discover/kit/types";
import { adminFetchJSON, isAdminAuthError } from "@/lib/adminFetch";
import { setDiscoverLearningGate } from "@/lib/discoverInteractions";

export default function SampleCardsView() {
  // Looking at cards here must not teach Discover anything.
  useEffect(() => {
    setDiscoverLearningGate(() => false);
    return () => setDiscoverLearningGate(null);
  }, []);

  const { secret, clearSecret } = useAdminAuth();
  const [payload, setPayload] = useState<KitV1PreviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [openJsonIdx, setOpenJsonIdx] = useState<number | null>(null);

  useEffect(() => {
    if (!secret) return;
    let cancelled = false;
    setLoading(true);
    setErrorMsg(null);
    adminFetchJSON<KitV1PreviewResponse>("/api/containers/preview/kit-v1", secret)
      .then((res) => {
        if (!cancelled) setPayload(res);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        if (isAdminAuthError(err)) {
          clearSecret({ rejected: true });
          return;
        }
        setErrorMsg(err instanceof Error ? err.message : "Failed to load Kit v1 preview");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [secret, clearSecret]);

  return (
    <div className="w-full max-w-[390px] space-y-4">
        <div>
          <h2 className="text-lg font-bold text-text-primary">Sample cards</h2>
          <p className="mt-1 text-sm leading-relaxed text-text-secondary-strong">
            One example of each layout and mark, at phone width, then the ones the rules refuse to draw.
          </p>
        </div>

        {loading && (
          <div className="rounded-xl border border-surface-border bg-surface-card p-4 text-xs text-text-muted">
            Loading Kit v1 specs…
          </div>
        )}

        {errorMsg && (
          <div className="rounded-xl border border-accent-danger/40 bg-surface-card p-4 text-xs text-accent-danger">
            {errorMsg}
          </div>
        )}

        {payload && (
          <>
            <section className="space-y-4">
              {payload.items.map((spec, idx) => (
                <div key={`${spec.id || spec.layout}-${idx}`} className="space-y-1.5">
                  <div className="flex items-center justify-between px-1 text-[11px] font-semibold text-text-muted">
                    <span>
                      {idx + 1}. layout: {spec.layout} (variant hint: {spec.variant ?? "none"})
                    </span>
                    <button
                      type="button"
                      onClick={() => setOpenJsonIdx(openJsonIdx === idx ? null : idx)}
                      className="text-accent-brand hover:underline"
                    >
                      {openJsonIdx === idx ? "Hide JSON" : "View JSON"}
                    </button>
                  </div>
                  <KitCardRenderer spec={spec} />
                  {openJsonIdx === idx && (
                    <pre className="max-h-60 overflow-auto rounded-xl border border-surface-border bg-surface-card p-2.5 text-[10px] text-text-secondary">
                      {JSON.stringify(spec, null, 2)}
                    </pre>
                  )}
                </div>
              ))}
            </section>

            <section className="space-y-2.5 pt-2">
              <h3 className="px-1 text-xs font-bold uppercase tracking-wide text-text-muted">
                Refused ({payload.refusals.length})
              </h3>
              {payload.refusals.map((ref) => (
                <div key={ref.title} className="space-y-1">
                  <div className="px-1 text-[11px] font-semibold text-text-secondary">
                    {ref.title}
                  </div>
                  <KitCardRenderer spec={ref.spec} />
                </div>
              ))}
            </section>
          </>
        )}
    </div>
  );
}
