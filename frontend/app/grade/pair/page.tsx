"use client";

/**
 * #11937 (171-A) — /grade/pair?slate=<id>&pair=<name>: the blind side-by-side.
 * Two first tens for one slate, drawn as Discover draws them, side by side at
 * phone width. The server picks which side is which and never says; the grader
 * answers left, right or no difference, saved per slate and pair.
 */

import { useEffect, useRef, useState } from "react";
import GradeUsedForNotice from "@/components/ranking/GradeUsedForNotice";
import { usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";
import AdminAuthProvider, { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import DiscoverCard from "@/components/DiscoverCard";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";
import { setDiscoverLearningGate } from "@/lib/discoverInteractions";
import { handleGradeDeckReadError, normalizeGraderName, saveWithOneRetry } from "@/lib/ranking/gradeSession";
import {
  MORNING_NOT_READY_MESSAGE,
  PAIR_CHOICES,
  PAIR_CHOICE_LABELS,
  formatCaptureDayPt,
  gradeDeckHref,
  isCapturedTodayPt,
  normalizeMorningError,
  pairPath,
  pairTargetFromSearch,
  type PairChoice,
  type PairDeck,
  type PairSide,
} from "@/lib/ranking/pairSession";

const GRADER_KEY = "bainluck_grader_name";

export default function PairPage() {
  usePageTracking({ pageType: "admin_grade" });
  useScrollDepth({ pageType: "admin_grade" });
  useEngagementTime({ pageType: "admin_grade" });
  useEffect(() => {
    setDiscoverLearningGate(() => false);
    return () => setDiscoverLearningGate(null);
  }, []);
  return (
    <AdminAuthProvider>
      <PairSession />
    </AdminAuthProvider>
  );
}

function Column({ side, label }: { side: PairSide[]; label: string }) {
  // Cards are drawn at Discover's own phone width (390 px), never scaled, so
  // both tens read exactly as Discover draws them.
  return (
    <section aria-label={label} className="w-[390px] max-w-full shrink-0">
      <div className="pointer-events-none select-none">
        {side.map((s, i) => (
          <div key={i} className="mb-3">
            <DiscoverCard groupedItem={{ type: "single", item: s.card }} positionIndex={i} />
          </div>
        ))}
      </div>
    </section>
  );
}

function PairSession() {
  const { secret, mode, email, accountSessionId, credentialPending: rawCredentialPending, clearSecret } = useAdminAuth();
  const credentialPending = Boolean(rawCredentialPending);
  const credentialPendingRef = useRef(credentialPending);
  credentialPendingRef.current = credentialPending;
  const pendingAuthWaitersRef = useRef<Array<{ resolve: () => void; reject: (err: unknown) => void }>>([]);
  const isAccountMode = mode === "account";
  const secretRef = useRef(secret);
  secretRef.current = secret;
  const sessionKey = isAccountMode
    ? accountSessionId != null
      ? `account-session:${accountSessionId}`
      : email
        ? `account:${email}`
        : `account-token:${secret}`
    : `secret:${secret}`;
  const sessionGenRef = useRef(0);
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const rejectPendingAuthWaiters = () => {
    const waiters = pendingAuthWaitersRef.current.splice(0);
    for (const w of waiters) {
      w.reject(new DOMException("Session changed", "AbortError"));
    }
  };
  const clearRetryTimer = () => {
    if (retryTimerRef.current !== null) {
      clearTimeout(retryTimerRef.current);
      retryTimerRef.current = null;
    }
    rejectPendingAuthWaiters();
  };
  useEffect(() => {
    if (!credentialPending && pendingAuthWaitersRef.current.length > 0) {
      const waiters = pendingAuthWaitersRef.current.splice(0);
      for (const w of waiters) {
        w.resolve();
      }
    }
  }, [credentialPending]);
  const [ref, setRef] = useState<{ slate: string | null; pair: string | null } | null | undefined>(undefined);
  const [deck, setDeck] = useState<PairDeck | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [grader, setGrader] = useState("");
  const [showLegacyNameInput, setShowLegacyNameInput] = useState(false);
  const lastCheckedHeaderNameRef = useRef<string>("");
  const [saved, setSaved] = useState<PairChoice | null>(null);
  const [saving, setSaving] = useState(false);
  // Amendment 2: asked before the columns, stored with the pick.
  const [opened, setOpened] = useState<boolean | null>(null);
  // On a phone the two tens take turns at full size; both must be opened once.
  const [tab, setTab] = useState<"left" | "right">("left");
  const [seenRight, setSeenRight] = useState(false);
  const [alreadyPicked, setAlreadyPicked] = useState(false);

  useEffect(() => {
    setRef(pairTargetFromSearch(window.location.search));
  }, []);

  useEffect(() => {
    if (isAccountMode) {
      setGrader("");
      setShowLegacyNameInput(false);
      return;
    }
    try {
      const stored = localStorage.getItem(GRADER_KEY) || "";
      setGrader(stored);
      // Keep any remembered name visible and correctable for a legacy deck with no verified pick.
      setShowLegacyNameInput(true);
    } catch {
      // storage unavailable: the grader types a name
      setShowLegacyNameInput(true);
    }
  }, [isAccountMode, sessionKey]);

  useEffect(() => {
    return () => {
      sessionGenRef.current += 1;
      clearRetryTimer();
    };
  }, []);

  useEffect(() => {
    if (!ref) return;
    let cancelled = false;
    sessionGenRef.current += 1;
    clearRetryTimer();
    setSaving(false);
    setDeck(null);
    setError(null);
    setSaved(null);
    setAlreadyPicked(false);
    setOpened(null);
    setTab("left");
    setSeenRight(false);

    let legacyHeaderName = "";
    if (!isAccountMode) {
      try {
        legacyHeaderName = normalizeGraderName(localStorage.getItem(GRADER_KEY) || "");
      } catch {
        legacyHeaderName = "";
      }
    }
    lastCheckedHeaderNameRef.current = legacyHeaderName;
    const readInit =
      !isAccountMode && legacyHeaderName
        ? { headers: { "X-Grader-Name": encodeURIComponent(legacyHeaderName) } }
        : undefined;

    adminFetchJSON<PairDeck>(pairPath(ref.slate, ref.pair), secretRef.current, readInit)
      .then((d) => {
        if (cancelled) return;
        // Defense in depth: the bare morning link never shows yesterday's slate.
        if (!ref.slate && d.captured_at && !isCapturedTodayPt(d.captured_at)) {
          setError(MORNING_NOT_READY_MESSAGE);
          return;
        }
        setDeck(d);
        setAlreadyPicked(d.already_picked === true);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        handleGradeDeckReadError(e, "Could not load the two first tens", {
          clearSecret,
          setError: (msg) => setError(normalizeMorningError(msg)),
        });
      });
    return () => {
      cancelled = true;
      sessionGenRef.current += 1;
      clearRetryTimer();
    };
  }, [ref, sessionKey, isAccountMode, clearSecret]);

  const pick = async (choice: PairChoice) => {
    const legacyName = isAccountMode ? "" : normalizeGraderName(grader);
    if (!deck || (!isAccountMode && !legacyName) || saving || opened === null || saved || alreadyPicked || credentialPendingRef.current) return;
    const myGen = sessionGenRef.current;
    setSaving(true);
    setError(null);
    try {
      const rememberLegacyName = () => {
        if (!isAccountMode && legacyName) {
          try {
            localStorage.setItem(GRADER_KEY, legacyName);
          } catch {
            // not remembered; nothing else changes
          }
        }
      };
      if (!isAccountMode && legacyName !== lastCheckedHeaderNameRef.current) {
        const rechecked = await adminFetchJSON<PairDeck>(
          pairPath(deck.slate_id, deck.pair),
          secretRef.current,
          { headers: { "X-Grader-Name": encodeURIComponent(legacyName) } },
        );
        if (myGen !== sessionGenRef.current) return;
        if (rechecked?.slate_id === deck.slate_id && rechecked?.pair === deck.pair) {
          lastCheckedHeaderNameRef.current = legacyName;
          if (rechecked.already_picked === true) {
            rememberLegacyName();
            setOpened(null);
            setAlreadyPicked(true);
            return;
          }
        }
      }
      const body = JSON.stringify({
        slate_id: deck.slate_id,
        pair: deck.pair,
        grader: legacyName,
        choice,
        opened_discover_today: opened === true,
      });
      const res = await saveWithOneRetry(
        () => {
          if (myGen !== sessionGenRef.current) {
            throw new DOMException("Session changed", "AbortError");
          }
          return adminFetch("/api/admin/ranking/pair-picks", secretRef.current, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body,
          });
        },
        (ms) =>
          new Promise<void>((resolve, reject) => {
            if (myGen !== sessionGenRef.current) {
              reject(new DOMException("Session changed", "AbortError"));
              return;
            }
            clearRetryTimer();
            retryTimerRef.current = setTimeout(() => {
              retryTimerRef.current = null;
              if (myGen !== sessionGenRef.current) {
                reject(new DOMException("Session changed", "AbortError"));
                return;
              }
              if (credentialPendingRef.current) {
                pendingAuthWaitersRef.current.push({
                  resolve: () => {
                    if (myGen !== sessionGenRef.current) {
                      reject(new DOMException("Session changed", "AbortError"));
                      return;
                    }
                    resolve();
                  },
                  reject,
                });
                return;
              }
              resolve();
            }, ms);
          }),
      );
      if (myGen !== sessionGenRef.current) return;
      if (res.status === 409) {
        const rawText = await res.text().catch(() => "");
        if (myGen !== sessionGenRef.current) return;
        let detail = "";
        try {
          const parsed = JSON.parse(rawText) as { detail?: unknown };
          if (typeof parsed?.detail === "string") detail = parsed.detail;
        } catch {
          detail = "";
        }
        if (detail === "already picked") {
          // Only a verified earlier choice can show completion; other 409s stay errors.
          // Never display an unconfirmed local radio answer beside verified completion.
          rememberLegacyName();
          setOpened(null);
          setAlreadyPicked(true);
          return;
        }
        setError(`Not saved (409): ${(detail || rawText).slice(0, 200)}`);
        return;
      }
      if (!res.ok) {
        const errText = (await res.text()).slice(0, 200);
        if (myGen !== sessionGenRef.current) return;
        setError(`Not saved (${res.status}): ${errText}`);
        return;
      }
      if (res.status === 204) {
        if (myGen !== sessionGenRef.current) return;
        setError("Could not verify your pick. Try again.");
        return;
      }
      const okPayload = (await res.json().catch(() => null)) as { status?: unknown; detail?: unknown } | null;
      if (myGen !== sessionGenRef.current) return;
      if (!okPayload || okPayload.status !== "ok" || okPayload.detail != null) {
        setError("Could not verify your pick. Try again.");
        return;
      }
      rememberLegacyName();
      setSaved(choice);
    } catch {
      if (myGen !== sessionGenRef.current) return;
      setError("Not saved: the network dropped. Try again.");
    } finally {
      if (myGen === sessionGenRef.current) setSaving(false);
    }
  };

  if (ref === null) {
    return <Shell><p className="text-sm text-text-secondary">This link needs ?slate= and ?pair=.</p></Shell>;
  }
  if (error && !deck) return <Shell><p className="text-sm text-text-secondary">{error}</p></Shell>;
  if (!deck) return <Shell><p className="text-sm text-text-muted animate-pulse">Loading the two card lists…</p></Shell>;

  const canPick = (isAccountMode || !!normalizeGraderName(grader)) && opened !== null && !saved && !alreadyPicked && !saving && !credentialPending;
  const captureDay = formatCaptureDayPt(deck.captured_at);
  const count = deck.left.length;
  const countWord = count === 10 ? "ten" : String(count);
  const sideLabelPrefix = count === 10 ? "" : ` (${count})`;
  const inMorningRoutine = !ref?.slate;
  const deckNextHref = inMorningRoutine
    ? `${gradeDeckHref(deck.slate_id, deck.pair)}&step=2`
    : gradeDeckHref(deck.slate_id, deck.pair);
  return (
    <Shell>
      {inMorningRoutine && (
        <p className="text-xs font-semibold uppercase tracking-wide text-accent-brand">
          Step 1 of 3: pick{captureDay ? ` · ${captureDay}` : ""}
        </p>
      )}
      <h1 className="mt-1 text-base font-semibold text-text-primary">
        Which first {countWord} would you rather open Discover to?
      </h1>
      <p className="mt-1 text-sm text-text-secondary">
        Two orders of {captureDay ? `${captureDay}'s` : "this morning's"} cards{sideLabelPrefix}.{" "}
        {inMorningRoutine
          ? "Pick first, then grade Step 2 (the deck) and Step 3 (extra set, if any)."
          : "Pick first, then grade this slate's deck."}
      </p>
      {!isAccountMode && showLegacyNameInput && (
        <input
          className="mt-3 w-full max-w-sm rounded-lg border border-surface-border bg-surface-card px-3 py-2 text-sm text-text-primary disabled:opacity-50"
          placeholder="Your name"
          value={grader}
          maxLength={40}
          disabled={saving || saved !== null || alreadyPicked}
          onChange={(e) => {
            if (!saving && !saved && !alreadyPicked) setGrader(e.target.value);
          }}
        />
      )}
      {!alreadyPicked && (
        <fieldset className="mt-3 text-sm text-text-primary">
          <legend className="font-semibold">Have you already opened Discover today?</legend>
          <div className="mt-1 flex gap-4">
            {[["yes", true], ["no", false]].map(([label, value]) => (
              <label key={String(label)} className="flex items-center gap-2">
                <input
                  type="radio"
                  name="opened"
                  checked={opened === value}
                  disabled={saving || saved !== null || alreadyPicked}
                  onChange={() => {
                    if (!saving && !saved && !alreadyPicked) setOpened(value as boolean);
                  }}
                />
                {label === "yes" ? "Yes" : "No"}
              </label>
            ))}
          </div>
        </fieldset>
      )}

      {/* Phone: the two lists take turns at full size. */}
      <div className="mt-3 flex gap-2 md:hidden" role="tablist">
        {(["left", "right"] as const).map((t) => (
          <button
            key={t}
            role="tab"
            aria-selected={tab === t}
            className={`flex-1 rounded-lg border px-3 py-2 text-sm font-semibold ${tab === t ? "border-accent-brand text-text-primary" : "border-surface-border text-text-secondary"}`}
            onClick={() => {
              setTab(t);
              if (t === "right") setSeenRight(true);
            }}
          >
            {t === "left" ? `Left ${countWord}` : `Right ${countWord}`}
          </button>
        ))}
      </div>
      {!seenRight && <p className="mt-1 text-xs text-text-muted md:hidden">Open both {count === 10 ? "tens" : "lists"} before picking.</p>}
      <div className="mt-3 md:hidden">
        <Column side={tab === "left" ? deck.left : deck.right} label={tab === "left" ? `Left ${countWord}` : `Right ${countWord}`} />
      </div>

      {/* Wide screen: both lists side by side, full size. */}
      <div className="mt-3 hidden gap-6 md:flex">
        <Column side={deck.left} label={`Left ${countWord}`} />
        <Column side={deck.right} label={`Right ${countWord}`} />
      </div>

      {/* Above the phone tab bar (57 px, painted over the page at z-50, #7848);
          at the bottom of the window on a wide screen. */}
      <div className="sticky bottom-[64px] z-40 mt-3 grid max-w-[804px] grid-cols-3 gap-2 bg-surface-deep py-2 md:bottom-0">
        {PAIR_CHOICES.map((c) => (
          <button
            key={c}
            className="rounded-lg border border-surface-border bg-surface-elevated px-2 py-3 text-sm font-semibold text-text-primary disabled:opacity-50"
            disabled={!canPick || (!seenRight && isPhone())}
            onClick={() => void pick(c)}
          >
            {PAIR_CHOICE_LABELS[c]}
          </button>
        ))}
      </div>
      {alreadyPicked && (
        <p className="mt-1 text-sm text-text-secondary" role="status">
          Already picked for this morning. The first pick stands.{" "}
          <a className="font-semibold text-accent-brand hover:underline" href={deckNextHref}>
            {inMorningRoutine ? "Continue to Step 2 of 3: the deck →" : "Continue to this slate's deck →"}
          </a>
        </p>
      )}
      {saved && (
        <p className="mt-1 text-sm text-text-secondary" role="status">
          Saved: {PAIR_CHOICE_LABELS[saved]}.{" "}
          <a className="font-semibold text-accent-brand hover:underline" href={deckNextHref}>
            {inMorningRoutine ? "Continue to Step 2 of 3: the deck →" : "Continue to this slate's deck →"}
          </a>
        </p>
      )}
      {(alreadyPicked || saved) && <GradeUsedForNotice surface="pair" className="mt-3" />}
      {error && <p className="mt-1 text-sm text-text-secondary">{error}</p>}
    </Shell>
  );
}

function isPhone(): boolean {
  return typeof window !== "undefined" && !window.matchMedia("(min-width: 768px)").matches;
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="min-h-screen bg-surface-deep px-3 py-4">
      <div className="mx-auto max-w-[820px]">{children}</div>
    </div>
  );
}
