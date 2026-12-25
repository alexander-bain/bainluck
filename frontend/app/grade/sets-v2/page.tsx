"use client";

/**
 * #13544 / #13553 (Split Part A) — /grade/sets-v2: 390px blind 40-set grader (Deck 2).
 * Draws 40 anonymized candidate sets (`blind-01`..`blind-40`) one at a time,
 * hiding provider source fields so "kalshi" / "polymarket" never appear on cards.
 */

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import ContainerGradeAnswerPanel, {
  useScrollTopOnCardChange,
} from "@/components/ranking/ContainerGradeAnswerPanel";
import GradeUsedForNotice from "@/components/ranking/GradeUsedForNotice";
import AdminAuthProvider, { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import setsV2DeckRaw from "@/data/fun_scout_blind_40_deck_v2_2026_11_23.json";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";
import { setDiscoverLearningGate } from "@/lib/discoverInteractions";
import {
  canonicalContainerGradesString,
  computeSha256Hex,
  type ContainerGrade,
  type ContainerGradeEntry,
} from "@/lib/ranking/blindDeckGrade363a";
import {
  matchesGradingReviewerRow,
  resolveGradingPostReviewer,
  scopedDraftStorageKey,
} from "@/lib/ranking/reviewerIdentity";
import {
  filterUsableDeckItems,
  formatHeldBackNoWordsNotice,
  isPlaceholderCardText,
} from "@/lib/ranking/noWordsRule";

interface BlindSetMemberV2 {
  market_id: number;
  title: string;
}

interface BlindSetCardV2 {
  card_id: string;
  title: string;
  kicker: string;
  category: string;
  summary: string;
  look: string;
  grade_options: readonly ContainerGrade[];
  members: BlindSetMemberV2[];
}

interface BlindSetsV2Deck {
  deck_id: string;
  created_at: string;
  seed: number;
  card_count: number;
  grade_options: readonly ContainerGrade[];
  blind: boolean;
  sealed_checksum_sha256: string;
  cards: BlindSetCardV2[];
}

interface SavedSetJudgmentRow {
  market_name?: string;
  reviewer?: string | null;
  label?: string;
  notes?: string | null;
  created_at?: string;
  label_metadata?: {
    item_id?: string;
    grade?: ContainerGrade;
    note?: string;
    timestamp?: string;
  };
}

const SETS_V2_DECK = setsV2DeckRaw as unknown as BlindSetsV2Deck;
const SETS_V2_DRAFT_SLOT = "sets-v2-draft";

export default function GradeSetsV2DeckPage() {
  usePageTracking({ pageType: "admin_grade" });
  useScrollDepth({ pageType: "admin_grade" });
  useEngagementTime({ pageType: "admin_grade" });

  useEffect(() => {
    setDiscoverLearningGate(() => false);
    return () => setDiscoverLearningGate(null);
  }, []);

  return (
    <AdminAuthProvider>
      <SetsV2DeckSession />
    </AdminAuthProvider>
  );
}

function SetsV2DeckSession({ deck = SETS_V2_DECK }: { deck?: BlindSetsV2Deck }) {
  const { secret, mode, email, accessLevel, clearSecret } = useAdminAuth();
  const reviewerCtx = useMemo(
    () => ({ mode, accessLevel, email }),
    [mode, accessLevel, email],
  );
  const draftStorageKey = scopedDraftStorageKey(SETS_V2_DRAFT_SLOT, reviewerCtx);
  const postReviewer = resolveGradingPostReviewer(reviewerCtx);
  const { usable: cards, heldBackCount } = useMemo(
    () => filterUsableDeckItems(deck.cards, (c) => isPlaceholderCardText(c.title)),
    [deck.cards],
  );
  const heldBackNotice = formatHeldBackNoWordsNotice(heldBackCount, "card");

  const [index, setIndex] = useState(0);
  useScrollTopOnCardChange(index);
  const [grades, setGrades] = useState<Record<string, ContainerGradeEntry>>({});
  const [noteInput, setNoteInput] = useState("");
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [frozenSha, setFrozenSha] = useState<string | null>(null);
  const [copiedSha, setCopiedSha] = useState(false);

  useEffect(() => {
    if (!draftStorageKey) return;
    try {
      const raw = localStorage.getItem(draftStorageKey);
      if (raw) {
        const parsed = JSON.parse(raw) as Record<string, ContainerGradeEntry>;
        if (parsed && typeof parsed === "object") {
          setGrades(parsed);
        }
      }
    } catch {
      // storage unavailable
    }
  }, [draftStorageKey]);

  useEffect(() => {
    if (!secret) return;
    let cancelled = false;
    (async () => {
      try {
        const res = await adminFetchJSON<{ judgments?: SavedSetJudgmentRow[] }>(
          "/api/admin/ranking-judgments?surface=grade_sets_v2_deck&limit=100",
          secret,
        );
        if (cancelled) return;
        const restored: Record<string, ContainerGradeEntry> = {};
        for (const row of res.judgments || []) {
          if (!matchesGradingReviewerRow(row.reviewer, reviewerCtx)) continue;
          const itemId = row.label_metadata?.item_id || row.market_name;
          const grade = (row.label_metadata?.grade || row.label) as ContainerGrade | undefined;
          if (!itemId || !grade || !["Keep", "Fix", "Drop"].includes(grade) || restored[itemId]) {
            continue;
          }
          restored[itemId] = {
            grade,
            note: (row.label_metadata?.note ?? row.notes ?? "").trim(),
            updated_at: row.label_metadata?.timestamp || row.created_at || "",
          };
        }
        if (Object.keys(restored).length > 0) {
          setGrades((prev) => ({ ...prev, ...restored }));
        }
      } catch {
        // draft fallback remains active
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [secret, reviewerCtx]);

  const currentCard = cards[index] ?? cards[0] ?? null;

  useEffect(() => {
    if (!currentCard) return;
    setNoteInput(grades[currentCard.card_id]?.note || "");
    setStatusMsg(null);
    setErrorMsg(null);
  }, [currentCard, grades]);

  useEffect(() => {
    if (draftStorageKey) {
      try {
        localStorage.setItem(draftStorageKey, JSON.stringify(grades));
      } catch {
        // ignore
      }
    }
    const gradedCountNow = cards.filter((c) => Boolean(grades[c.card_id])).length;
    if (gradedCountNow === cards.length && cards.length > 0) {
      const canonical = canonicalContainerGradesString(deck.deck_id, grades);
      void computeSha256Hex(canonical).then((hex) => setFrozenSha(hex));
    } else {
      setFrozenSha(null);
    }
  }, [grades, cards, deck.deck_id, draftStorageKey]);

  const counts = useMemo(() => {
    const out: Record<ContainerGrade, number> = { Keep: 0, Fix: 0, Drop: 0 };
    for (const c of cards) {
      const entry = grades[c.card_id];
      if (entry) out[entry.grade] += 1;
    }
    return out;
  }, [grades, cards]);

  const gradedCount = counts.Keep + counts.Fix + counts.Drop;

  const cardLacksWords = Boolean(currentCard && isPlaceholderCardText(currentCard.title));

  const submitGrade = async (grade: ContainerGrade) => {
    if (!currentCard || saving || cardLacksWords) return;
    setSaving(true);
    setErrorMsg(null);
    setStatusMsg(null);
    const ts = new Date().toISOString();
    const trimmedNote = noteInput.trim();
    try {
      const res = await adminFetch("/api/admin/ranking-judgments", secret, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          surface: "grade_sets_v2_deck",
          item_type: "sets_blind_40_v2",
          market_name: currentCard.card_id,
          label: grade,
          notes: trimmedNote || null,
          ...(postReviewer ? { reviewer: postReviewer } : {}),
          label_metadata: {
            deck_id: deck.deck_id,
            seed: deck.seed,
            item_id: currentCard.card_id,
            grade,
            note: trimmedNote,
            timestamp: ts,
          },
        }),
      });
      if (res.status === 401 || res.status === 403) {
        clearSecret({ rejected: true });
        return;
      }
      if (!res.ok) {
        setErrorMsg(`Save failed (${res.status})`);
        return;
      }
      const nextGrades: Record<string, ContainerGradeEntry> = {
        ...grades,
        [currentCard.card_id]: { grade, note: trimmedNote, updated_at: ts },
      };
      setGrades(nextGrades);
      setStatusMsg(`Saved ${currentCard.card_id}: ${grade}`);
      if (index + 1 < cards.length) {
        setIndex(index + 1);
      }
    } catch {
      setErrorMsg("Network error saving grade. Try again.");
    } finally {
      setSaving(false);
    }
  };

  const handleCopySha = async () => {
    if (!frozenSha) return;
    try {
      await navigator.clipboard.writeText(frozenSha);
      setCopiedSha(true);
      setTimeout(() => setCopiedSha(false), 2000);
    } catch {
      setCopiedSha(false);
    }
  };

  return (
    <main className="min-h-screen bg-surface-deep px-3 py-4 text-text-primary">
      <div className="mx-auto w-full max-w-[390px] space-y-4">
        <header className="rounded-xl border border-surface-border bg-surface-card p-4">
          <div className="flex items-center justify-between gap-2 text-xs text-text-muted">
            <Link href="/grade/arena" className="font-semibold text-accent-brand hover:underline">
              ← Grade home
            </Link>
            <span>Seed {deck.seed}</span>
          </div>
          <h1 className="mt-1.5 text-lg font-bold text-text-primary">
            Sets blind 40 v2 (#13544)
          </h1>
          {heldBackNotice && (
            <p data-testid="sets-v2-held-back-notice" className="mt-1.5 text-xs font-medium text-text-secondary">
              {heldBackNotice}
            </p>
          )}
          <div className="mt-2 flex items-center justify-between text-xs font-semibold">
            <span className="text-accent-brand">
              {currentCard ? `Set ${index + 1} of ${cards.length} (${currentCard.card_id})` : `0 of ${cards.length}`}
            </span>
            <span className="text-text-secondary">
              {gradedCount}/{cards.length} · Keep {counts.Keep} · Fix {counts.Fix} · Drop {counts.Drop}
            </span>
          </div>
          <div className="mt-2.5 grid grid-cols-10 gap-1">
            {cards.map((c, i) => {
              const g = grades[c.card_id]?.grade;
              const active = i === index;
              return (
                <button
                  key={c.card_id}
                  type="button"
                  onClick={() => setIndex(i)}
                  className={`rounded py-1 text-[10px] font-bold border ${
                    active
                      ? "border-accent-brand bg-accent-brand text-text-inverse"
                      : g
                      ? "border-surface-border bg-surface-elevated text-accent-brand"
                      : "border-surface-border bg-surface-card text-text-muted"
                  }`}
                >
                  {i + 1}
                </button>
              );
            })}
          </div>
        </header>

        {frozenSha && (
          <section className="rounded-xl border border-surface-border bg-surface-card p-4 space-y-2">
            <div className="text-xs font-bold uppercase tracking-wide text-accent-live">
              All {cards.length} sets graded · Ready to freeze before key opens
            </div>
            <p className="text-xs text-text-secondary">
              Frozen grades SHA-256 (post on #13544 before Fable opens the sealed key):
            </p>
            <div className="rounded-lg border border-surface-border bg-surface-elevated p-2 font-mono text-[11px] text-text-primary break-all">
              {frozenSha}
            </div>
            <button
              type="button"
              onClick={() => void handleCopySha()}
              className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-1.5 text-xs font-semibold text-accent-brand"
            >
              {copiedSha ? "Copied SHA-256" : "Copy SHA-256"}
            </button>
            <GradeUsedForNotice surface="sets_v2" />
          </section>
        )}

        {currentCard ? (
          <>
            <section className="rounded-xl border border-surface-border bg-surface-card p-3">
              <div className="flex items-center justify-between text-xs text-text-muted">
                <span>
                  Current grade:{" "}
                  <strong className="text-text-primary">
                    {grades[currentCard.card_id]?.grade || "Not graded yet"}
                  </strong>
                </span>
                <div className="flex gap-2">
                  <button
                    type="button"
                    disabled={index === 0}
                    onClick={() => setIndex((i) => Math.max(0, i - 1))}
                    className="font-semibold text-accent-brand disabled:opacity-35"
                  >
                    ← Prev
                  </button>
                  <button
                    type="button"
                    disabled={index + 1 >= cards.length}
                    onClick={() => setIndex((i) => Math.min(cards.length - 1, i + 1))}
                    className="font-semibold text-accent-brand disabled:opacity-35"
                  >
                    Next →
                  </button>
                </div>
              </div>
            </section>

            <article className="rounded-xl border border-surface-border bg-surface-card p-4 space-y-3">
              <div className="flex items-center justify-between gap-2 text-[11px] font-bold uppercase tracking-wide">
                <span className="text-accent-brand">{currentCard.kicker}</span>
                <span className="rounded border border-surface-border bg-surface-elevated px-2 py-0.5 text-[10px] font-semibold text-text-secondary">
                  {currentCard.look}
                </span>
              </div>
              <h2 className="text-base font-bold leading-snug text-text-primary">
                {currentCard.title}
              </h2>
              <p className="text-xs leading-relaxed text-text-secondary">
                {currentCard.summary}
              </p>
              <ul className="divide-y divide-surface-border/70 border-t border-surface-border pt-2">
                {currentCard.members.map((member) => (
                  <li
                    key={member.market_id}
                    className="py-2 text-xs font-medium leading-snug text-text-primary"
                  >
                    {member.title}
                  </li>
                ))}
              </ul>
            </article>

            <ContainerGradeAnswerPanel
              currentGrade={grades[currentCard.card_id]?.grade}
              noteInput={noteInput}
              onNoteChange={setNoteInput}
              saving={saving}
              answersDisabled={cardLacksWords}
              noWordsMessage={
                cardLacksWords ? "This card has no usable words and cannot be graded." : null
              }
              onSubmit={(option) => void submitGrade(option)}
              statusMsg={statusMsg}
              errorMsg={errorMsg}
            />
          </>
        ) : null}
      </div>
    </main>
  );
}
