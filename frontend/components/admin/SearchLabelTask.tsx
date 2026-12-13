"use client";

import { useEffect, useRef, useState } from "react";
import type { LocalSearchPost } from "@/lib/ranking/localSearchLabel";
import type { UnifiedLabelItem } from "@/lib/ranking/unifiedLabelSession";

export type SearchPreview = { receipt: string; first_title: string | null };
type Verdict = "fits" | "nothing" | "miss" | "skip";
type Props = {
  batchId: string;
  item: UnifiedLabelItem;
  saving: boolean;
  post: LocalSearchPost;
  waitForResult: (pending: boolean) => void;
  submit: (answer: Verdict, preview?: SearchPreview) => Promise<"expired" | undefined>;
};

// The inbox keys this component by account, batch and item. Never put the
// helper's words in a URL, the saved answer, analytics, or browser storage.
export default function SearchLabelTask({ batchId, item, saving, post, submit, waitForResult }: Props) {
  const [query, setQuery] = useState("");
  const [preview, setPreview] = useState<SearchPreview | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  const clean = query.trim();
  const length = Array.from(clean).length;
  const valid = length >= 2 && length <= 150;
  async function reveal() {
    if (!valid || saving || pending.current || preview) return;
    const request = new AbortController();
    pending.current = request;
    waitForResult(true);
    setLoading(true);
    setError("");
    try {
      const res = await post("search-preview", {
        batch_id: batchId, item_key: item.item_key, position: item.position, query: clean,
      }, request.signal);
      if (request.signal.aborted) return;
      const data = res.ok ? await res.json() : null;
      if (request.signal.aborted) return;
      if (!data || data.batch_id !== batchId || data.item_key !== item.item_key ||
          data.position !== item.position || typeof data.receipt !== "string" ||
          !/^[0-9a-f]{64}$/.test(data.receipt) ||
          (data.first_title !== null && (typeof data.first_title !== "string" || !data.first_title.trim()))) {
        throw new Error("Invalid search preview");
      }
      setPreview({ receipt: data.receipt, first_title: data.first_title });
    } catch {
      if (!request.signal.aborted) setError("Could not show this search. Try again or skip.");
    } finally {
      if (!request.signal.aborted) {
        waitForResult(false);
        pending.current = null;
        setLoading(false);
      }
    }
  }

  async function decide(verdict: Verdict) {
    if (saving) return;
    if (verdict === "skip") {
      pending.current?.abort();
      waitForResult(false);
      pending.current = null;
      setLoading(false);
      setError("");
      await submit("skip");
    } else if (preview && await submit(verdict, preview) === "expired") {
      setPreview(null);
      setError("This result expired. Check the search again or skip.");
    }
  }

  const buttonStyle = "min-h-12 w-full rounded-xl border border-surface-border bg-surface-card px-3 py-2 font-semibold text-text-primary disabled:opacity-50";
  return (
    <section className="mt-3 space-y-2.5" aria-label="Search feedback">
      {preview ? (
        <>
          <div role="status" className="rounded-xl border border-surface-border bg-surface-card p-4">
            <p className="break-words text-sm text-text-secondary-strong">Your search · {clean}</p>
            <p className="mt-3 text-xs font-semibold text-text-secondary-strong">First result</p>
            <p className="break-words text-lg font-semibold text-text-primary">
              {preview.first_title ?? "No results found"}
            </p>
          </div>
          {preview.first_title && (
            <button type="button" className={buttonStyle} disabled={saving} onClick={() => void decide("fits")}>
              First result fits
            </button>
          )}
          <button type="button" className={buttonStyle} disabled={saving} onClick={() => void decide("nothing")}>
            Nothing fits
          </button>
          <button type="button" className={buttonStyle} disabled={saving} onClick={() => void decide("miss")}>
            {preview.first_title ? "I expected another result" : "I expected a result"}
          </button>
        </>
      ) : (
        <form className="space-y-2.5" onSubmit={(event) => { event.preventDefault(); void reveal(); }}>
          <label className="block text-sm font-medium text-text-primary">
            What would you type in Search?
            <input
              className="mt-1 min-h-11 w-full rounded-lg border border-surface-border bg-surface-card px-3 py-2 text-base font-normal"
              value={query}
              onChange={(event) => { setQuery(event.target.value); setError(""); }}
              disabled={saving || loading}
              aria-describedby="search-label-hint"
              autoComplete="off"
              autoCorrect="off"
              spellCheck={false}
            />
          </label>
          <p id="search-label-hint" className="text-sm text-text-secondary-strong">
            Use your own words. Leave out personal details. Use 2 to 150 characters.
          </p>
          <button type="submit" disabled={saving || loading || !valid}
            className="min-h-12 w-full rounded-xl bg-accent-brand px-3 py-2 font-semibold text-text-inverse disabled:opacity-50">
            {loading ? "Searching…" : "See first result"}
          </button>
        </form>
      )}
      {error && <p role="alert" className="text-sm text-accent-danger">{error}</p>}
      <button type="button" disabled={saving} onClick={() => void decide("skip")}
        className="min-h-11 w-full text-sm font-semibold text-text-secondary-strong disabled:opacity-50">
        Skip
      </button>
    </section>
  );
}
