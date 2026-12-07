"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect } from "react";

import { useGuessRetry } from "./GuessRetryScope";

export default function GuessError({ error, reset }: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  const retry = useGuessRetry();
  const pathname = usePathname();

  useEffect(() => {
    if (!process.env.NEXT_PUBLIC_SENTRY_DSN) return;
    void import("@sentry/nextjs")
      .then((sentry) => sentry.captureException(error, { tags: { game_route: pathname } }))
      .catch(() => {});
  }, [error, pathname]);

  return (
    <div className="mx-auto max-w-md space-y-4 rounded-3xl border-2 border-surface-border bg-surface-card p-5 text-center">
      <h1 className="text-2xl font-black text-text-primary" role="alert">The game hit a problem.</h1>
      <div className="flex flex-wrap items-center justify-center gap-3">
        {retry?.canRetry && (
          <button
            type="button"
            className="min-h-11 rounded-full bg-text-primary px-5 py-2 text-sm font-bold text-surface-card"
            onClick={() => {
              if (retry.claimRetry()) reset();
            }}
          >
            Try again
          </button>
        )}
        <Link href="/guess/start" className="px-3 py-2 text-sm font-bold text-text-primary underline">
          Back to the start
        </Link>
      </div>
    </div>
  );
}
