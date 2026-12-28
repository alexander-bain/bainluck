"use client";

/**
 * #12095 Phase 2 (Decide 37-B) — /grade: the family grades the latest captured
 * Discover opening ten, one real card at a time.
 *
 * Behind the existing admin auth (the signed-in admin account, or the admin
 * token). The grader types a name once; "kid" marks their grades non-expert,
 * which keeps them out of the founder score. Each grade is one
 * `POST /api/admin/ranking/grades` into `ranking_grades`;
 * `tools/ranking/grades.py export` copies them to `evals/ranking/grades/`, the
 * store the scorecard reads. The card is drawn from the payload the slate
 * stored, inert (no taps, no swipes, no interaction events).
 */

import { Suspense, useCallback, useEffect, useState, type ComponentProps } from "react";
import GradeUsedForNotice from "@/components/ranking/GradeUsedForNotice";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";
import AdminAuthProvider, { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import BackNext from "@/components/admin/BackNext";
import FriendsRound, { RoundLoading } from "@/components/grade/FriendsRound";
import GradeSwitch from "@/app/grade/label/GradeSwitch";
import { WhoseRound, type OtherPage } from "@/hooks/useFriendsRound";
import type DiscoverCardView from "@/components/DiscoverCard";
import { useRetryNotice } from "@/lib/ranking/useRetryNotice";
import { AdminApiError, adminFetch, adminFetchJSON, isAdminRefusal } from "@/lib/adminFetch";
import { setDiscoverLearningGate } from "@/lib/discoverInteractions";
import {
  GRADES,
  GRADE_LABELS,
  GRADE_LINES,
  deckHeadline,
  drawnOnly,
  formatTally,
  gradeDeckInit,
  gradeDeckPath,
  handleGradeDeckReadError,
  leftOutLine,
  normalizeGraderName,
  saveWithOneRetry,
  setFromSearch,
  slateFromSearch,
  type Grade,
  type GradeDeck,
  type TallyEntry,
} from "@/lib/ranking/gradeSession";
import {
  MORNING_NOT_READY_MESSAGE,
  formatCaptureDayPt,
  isCapturedTodayPt,
  normalizeMorningError,
} from "@/lib/ranking/pairSession";

// Only the older screens need these two, and they are most of the page's weight. A
// friend on a phone never downloads them.
const UnifiedLabelPage = dynamic(() => import("@/app/grade/label/page"));
const DiscoverCard = dynamic<ComponentProps<typeof DiscoverCardView>>(() => import("@/components/DiscoverCard"));

const GRADER_KEY = "bainluck_grader_name";
const KID_KEY = "bainluck_grader_kid";

export default function GradePage() {
  usePageTracking({ pageType: "admin_grade" });
  useScrollDepth({ pageType: "admin_grade" });
  useEngagementTime({ pageType: "admin_grade" });
  // A grader's look at a card is not a reader's interest: the Discover writers
  // are closed for as long as this page is mounted (#9643's gate), on top of
  // the card being inert.
  useEffect(() => {
    setDiscoverLearningGate(() => false);
    return () => setDiscoverLearningGate(null);
  }, []);
  return (
    <Suspense fallback={<RoundLoading />}>
      <GradeEntryRouter />
    </Suspense>
  );
}

function GradeEntryRouter() {
  const searchParams = useSearchParams();
  const [windowSearch, setWindowSearch] = useState("");
  useEffect(() => {
    setWindowSearch(window.location.search);
  }, [searchParams]);
  const combinedSearch = searchParams?.toString() || windowSearch;
  const params = new URLSearchParams(combinedSearch);
  // Explicit morning-deck links (`?morning=1`, `?slate=...`, `?set=...`) keep
  // opening the morning card grade screen; `?classic=1` opens the legacy
  // labeling inbox. `/grade` itself is the friends-and-family round (#16556).
  // Taste Arena, with private sets and helpers' pay, is at `/grade/arena`.
  const showMorningRoutine = Boolean(
    slateFromSearch(combinedSearch) ||
      setFromSearch(combinedSearch) ||
      params.get("morning") === "1",
  );
  if (showMorningRoutine) {
    return (
      <AdminAuthProvider>
        <TasteArenaEntryPill />
        <GradeSession />
      </AdminAuthProvider>
    );
  }
  if (params.get("classic") === "1") {
    return (
      <>
        <TasteArenaEntryPill />
        <UnifiedLabelPage />
      </>
    );
  }
  return <FriendsRoundPage />;
}

/** The round, with the owner's way back to the grading inbox above it. Nobody else sees one. */
function FriendsRoundPage() {
  const [whose, setWhose] = useState<OtherPage>(null);
  return (
    <WhoseRound.Provider value={setWhose}>
      {whose === "owner" && (
        <div className="mx-auto w-full max-w-[27rem] md:max-w-3xl">
          <GradeSwitch here="friends" />
        </div>
      )}
      <FriendsRound />
    </WhoseRound.Provider>
  );
}

function TasteArenaEntryPill() {
  return (
    <div className="bg-surface-deep px-4 pt-3">
      <div className="mx-auto flex max-w-md justify-center">
        <Link
          href="/grade/arena"
          className="inline-flex items-center gap-2 rounded-full border border-accent-brand/40 bg-surface-card px-3.5 py-1.5 text-xs font-semibold text-text-primary shadow-card transition-colors hover:border-accent-brand hover:bg-accent-brand/10"
        >
          <span>🍀</span>
          <span>Try Taste Arena — play &amp; judge duels with Clover</span>
          <span className="text-accent-brand">→</span>
        </Link>
      </div>
    </div>
  );
}

/** What this sitting saved for a card. */
interface Given {
  grade: Grade;
  note: string;
  /** A change got no reply, so the server may hold either grade. */
  unsure?: boolean;
}

function GradeSession() {
  const { secret, clearSecret } = useAdminAuth();
  const [deck, setDeck] = useState<GradeDeck | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [nameInput, setNameInput] = useState("");
  const [kid, setKid] = useState(false);
  const [grader, setGrader] = useState<string | null>(null);
  const [index, setIndex] = useState(0);
  const [note, setNote] = useState("");
  // By card. The server reads the newest grade of a card, so a change is saved like any other
  // and the card still counts once.
  const [given, setGiven] = useState<Record<string, Given>>({});
  const [saving, setSaving] = useState(false);
  const [tally, setTally] = useState<TallyEntry[]>([]);
  // #11937: `/grade?slate=<date or id>` grades that saved slate's spread deck.
  // undefined until the URL is read, so the deck isn't fetched twice.
  const [slateRef, setSlateRef] = useState<string | null | undefined>(undefined);
  const [setRef, setSetRef] = useState<string | null>(null);
  const [routineStep, setRoutineStep] = useState<"2" | "3" | null>(null);
  const [isMorningRoutineLink, setIsMorningRoutineLink] = useState(false);
  // While a named slate re-deals for the grader, the grade buttons wait, so a
  // quick tap can't grade a card the new deck is about to skip.
  const [dealing, setDealing] = useState(false);
  const { notice, startWait, clearNotice } = useRetryNotice();

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    setSlateRef(slateFromSearch(window.location.search));
    setSetRef(setFromSearch(window.location.search));
    const stepParam = params.get("step");
    setRoutineStep(stepParam === "2" || stepParam === "3" ? stepParam : null);
    setIsMorningRoutineLink(params.get("morning") === "1");
  }, []);

  useEffect(() => {
    try {
      setNameInput(localStorage.getItem(GRADER_KEY) || "");
      setKid(localStorage.getItem(KID_KEY) === "1");
    } catch {
      // storage unavailable: the grader just types their name
    }
  }, []);

  const loadTally = useCallback(
    async (slateId: string) => {
      try {
        const res = await adminFetchJSON<{ tally: TallyEntry[] }>(
          `/api/admin/ranking/grades?slate_id=${encodeURIComponent(slateId)}&days=2`,
          secret,
        );
        setTally(res.tally);
      } catch {
        // the tally is a nicety; grading goes on without it
      }
    },
    [secret],
  );

  useEffect(() => {
    if (slateRef === undefined) return;
    let cancelled = false;
    const requestedSet = setFromSearch(window.location.search);
    adminFetchJSON<GradeDeck>(gradeDeckPath(slateRef, requestedSet), secret)
      .then((d) => {
        if (cancelled) return;
        // Same before-7:15 AM PT guard on Step 2: morning links (/grade?morning=1 or
        // ?slate=today) never serve yesterday's slate as today's morning deck. A link
        // naming only `?set=` opens that named set.
        const needsTodaySlate =
          slateRef === "today" || isMorningRoutineLink || (!slateRef && !requestedSet);
        if (needsTodaySlate && d.captured_at && !isCapturedTodayPt(d.captured_at)) {
          setError(MORNING_NOT_READY_MESSAGE);
          return;
        }
        setDeck(drawnOnly(d));
        void loadTally(d.slate_id);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        handleGradeDeckReadError(e, "Could not load the cards", {
          clearSecret,
          setError: (msg) => setError(normalizeMorningError(msg)),
        });
      });
    return () => {
      cancelled = true;
    };
  }, [secret, loadTally, clearSecret, slateRef, isMorningRoutineLink]);

  const start = () => {
    const name = normalizeGraderName(nameInput);
    if (!name) return;
    try {
      localStorage.setItem(GRADER_KEY, name);
      localStorage.setItem(KID_KEY, kid ? "1" : "0");
    } catch {
      // not remembered next time; nothing else changes
    }
    setGrader(name);
    setIndex(0);
    setGiven({});
    setNote("");
    // A named slate or set re-deals for this grader, skipping cards they already graded.
    if (slateRef || setRef) {
      setDealing(true);
      adminFetchJSON<GradeDeck>(gradeDeckPath(slateRef ?? null, setFromSearch(window.location.search)), secret, gradeDeckInit(name))
        .then((d) => setDeck(drawnOnly(d)))
        .catch((e: unknown) => setError(e instanceof Error ? e.message : "Could not load the cards"))
        .finally(() => setDealing(false));
    }
  };

  /** Open a card, with the note it was graded with. */
  const show = (to: number) => {
    setIndex(to);
    setNote(given[deck?.items[to]?.item_key ?? ""]?.note ?? "");
    setError(null);
  };

  const submit = async (grade: Grade) => {
    if (!deck || !grader || saving || dealing) return;
    const item = deck.items[index];
    const before = given[item.item_key];
    const words = note.trim();
    if (before && !before.unsure && before.grade === grade && before.note === words) return show(index + 1);
    const keep = (now: Given) => setGiven((all) => ({ ...all, [item.item_key]: now }));
    setSaving(true);
    setError(null);
    try {
      const body = JSON.stringify({
        slate_id: deck.slate_id,
        surface: deck.surface,
        grader,
        kid,
        position: item.position,
        item_key: item.item_key,
        grade,
        note: words || null,
      });
      // #11937: a rate-limited save waits what the server asks and goes again once.
      const res = await saveWithOneRetry(
        () => adminFetch("/api/admin/ranking/grades", secret, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body,
        }),
        (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
        startWait,
      );
      clearNotice();
      if (!res.ok) {
        if (before && !isAdminRefusal(new AdminApiError(res.status, ""))) keep({ ...before, unsure: true });
        setError(`Not saved (${res.status}): ${(await res.text()).slice(0, 200)}`);
        return;
      }
      keep({ grade, note: words });
      show(index + 1);
      void loadTally(deck.slate_id);
    } catch {
      clearNotice();
      if (before) keep({ ...before, unsure: true });
      setError("Not saved: the network dropped. Try that card again.");
    } finally {
      setSaving(false);
    }
  };

  const tallyLine = formatTally(tally);
  const leftOut = deck ? leftOutLine(deck) : "";
  const captureDay = formatCaptureDayPt(deck?.captured_at);
  const stepBase =
    routineStep === "3"
      ? "Step 3 of 3: the extra set"
      : routineStep === "2"
        ? "Step 2 of 3: the deck"
        : null;
  const stepLabel = stepBase ? `${stepBase}${captureDay ? ` · ${captureDay}` : ""}` : null;

  if (error && !deck) {
    return <Shell><p className="text-sm text-text-secondary">{error}</p></Shell>;
  }
  if (!deck) {
    return <Shell><p className="text-sm text-text-muted animate-pulse">Loading the cards…</p></Shell>;
  }

  if (!grader) {
    return (
      <Shell tally={tallyLine}>
        {stepLabel ? (
          <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-accent-brand">{stepLabel}</p>
        ) : isMorningRoutineLink && !slateRef && !setRef ? (
          <p className="mb-2 text-xs text-text-secondary">
            Morning routine?{" "}
            <Link href="/grade/pair" className="font-semibold text-accent-brand hover:underline">
              Start at Step 1 of 3: pick →
            </Link>
          </p>
        ) : null}
        <h1 className="text-xl font-semibold text-text-primary">Who&apos;s grading?</h1>
        <p className="mt-1 text-sm text-text-secondary">{deckHeadline(deck)}</p>
        {leftOut && <p className="mt-1 text-sm text-text-secondary">{leftOut}.</p>}
        <input
          className="mt-4 w-full rounded-lg border border-surface-border bg-surface-card px-3 py-2 text-text-primary"
          placeholder="Your name"
          value={nameInput}
          maxLength={40}
          onChange={(e) => setNameInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") start();
          }}
        />
        <label className="mt-3 flex items-center gap-2 text-sm text-text-secondary">
          <input type="checkbox" checked={kid} onChange={(e) => setKid(e.target.checked)} />
          Kid
        </label>
        <button
          className="mt-4 w-full rounded-lg bg-accent-brand px-4 py-2 font-semibold text-text-inverse disabled:opacity-50"
          disabled={!normalizeGraderName(nameInput)}
          onClick={start}
        >
          Start
        </button>
      </Shell>
    );
  }

  if (index >= deck.items.length) {
    return (
      <Shell tally={tallyLine}>
        {stepLabel && (
          <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-accent-brand">{stepLabel}</p>
        )}
        <h1 className="text-xl font-semibold text-text-primary">
          {deck.items.length ? `All ${deck.items.length} graded. Thanks, ${grader}!` : `Nothing left to grade on this slate, ${grader}.`}
        </h1>
        {routineStep === "2" && !setRef && (
          <p className="mt-2 text-sm text-text-secondary">
            Step 3 of 3 (extra set): none needed today — this deck covers every card on the first page. You&apos;re done for the morning.
          </p>
        )}
        {leftOut && <p className="mt-1 text-sm text-text-secondary">{leftOut}.</p>}
        <GradeUsedForNotice surface="morning" className="mt-3" />
        {index > 0 && (
          <button
            type="button"
            className="mt-4 min-h-[44px] w-full rounded-lg border border-surface-border bg-surface-card px-4 py-2 text-sm font-semibold text-text-primary [@media(hover:hover)]:hover:bg-surface-elevated"
            onClick={() => show(index - 1)}
          >
            Back to last card
          </button>
        )}
        <button className="mt-4 text-sm font-semibold text-accent-brand hover:underline" onClick={() => setGrader(null)}>
          Next grader
        </button>
      </Shell>
    );
  }

  const item = deck.items[index];
  const saved = given[item.item_key];
  // A new note on a card that has its grade is saved by going on, too.
  const next = saved && !saved.unsure && saved.note !== note.trim() ? () => void submit(saved.grade) : () => show(index + 1);
  return (
    <Shell tally={tallyLine}>
      {stepLabel && (
        <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-accent-brand">{stepLabel}</p>
      )}
      <div className="flex items-center justify-between gap-3 text-sm text-text-secondary">
        <BackNext busy={saving || dealing} back={index > 0 ? () => show(index - 1) : undefined} next={saved && next} />
        <p className="min-w-0 text-right [overflow-wrap:anywhere]">
          {grader}
          {kid ? " (kid)" : ""} · card {index + 1} of {deck.items.length}
          <span className="block">{Object.keys(given).length} graded</span>
        </p>
      </div>
      {saved && (
        <p role="status" data-testid="morning-last-grade" className="mt-3 text-sm text-text-secondary">
          {saved.unsure ? "Could not confirm your change to this card. Choose again." : (
            <>You chose <strong className="text-text-primary">{GRADE_LABELS[saved.grade]}</strong>. Tap another to change it.</>
          )}
        </p>
      )}
      <div className="mt-3 pointer-events-none select-none" aria-label={`Card ${item.position}`}>
        {item.card && (
          <DiscoverCard groupedItem={{ type: "single", item: item.card }} positionIndex={item.position - 1} />
        )}
      </div>
      <input
        className="mt-4 w-full rounded-lg border border-surface-border bg-surface-card px-3 py-2 text-sm text-text-primary"
        placeholder="Note (optional)"
        value={note}
        maxLength={300}
        onChange={(e) => setNote(e.target.value)}
      />
      <div className="mt-3 space-y-2">
        {GRADES.map((g) => (
          <button
            key={g}
            type="button"
            aria-pressed={saved && !saved.unsure ? saved.grade === g : undefined}
            className="w-full min-h-[44px] rounded-lg border border-surface-border bg-surface-elevated px-3.5 py-2.5 text-left text-text-primary [@media(hover:hover)]:hover:border-accent-brand disabled:opacity-50 aria-pressed:border-accent-brand aria-pressed:bg-accent-brand/10"
            disabled={saving || dealing}
            onClick={() => void submit(g)}
          >
            <span className="block text-sm font-bold">{GRADE_LABELS[g]}</span>
            <span className="mt-0.5 block text-xs font-normal text-text-secondary">{GRADE_LINES[g]}</span>
          </button>
        ))}
      </div>
      {notice && <p className="mt-2 text-sm text-text-muted" role="status">{notice}</p>}
      {error && <p className="mt-2 text-sm text-text-secondary">{error}</p>}
    </Shell>
  );
}

function Shell({ children, tally }: { children: React.ReactNode; tally?: string }) {
  return (
    // Room under the last button for the cookie banner, so a new grader can
    // scroll the grade buttons clear of it (#12593).
    <div className="min-h-screen bg-surface-deep px-4 pt-6 pb-[calc(1.5rem+var(--consent-banner-height,0px))]">
      <div className="mx-auto max-w-md">
        {children}
        {tally && <p className="mt-6 text-center text-sm text-text-muted">{tally}</p>}
        <p className="mt-4 text-center text-xs text-text-muted">
          <Link href="/grade/label" className="hover:underline">
            Unified phone labeler (506: A) →
          </Link>
          {" · "}
          <Link href="/grade/sets-v2" className="hover:underline">
            Sets blind 40 v2 (#13544) →
          </Link>
        </p>
      </div>
    </div>
  );
}
