"use client";

import { useEffect, useState } from "react";

import RadarProgressStrip from "@/components/radar/RadarProgressStrip";
import {
  hoursUntilNextDailyCards,
  joinNames,
  packMax,
  pureLuckBeatSentence,
  standings,
  stepScoreLabel,
  stepWins,
  togetherReport,
  topicWins,
  totalPoints,
} from "@/lib/guess/engine";
import { cleanDailyNickname, formatOrdinal, DAILY_PACK_CHANGED_COPY, isAllowedNicknameChars } from "@/lib/guess/api";
import { shareMessage } from "@/lib/guess/link";
import { buildCallSheet, highlightShareText, type CallHighlight } from "@/lib/guess/callHighlights";
import { RESULTS_HIGHLIGHT_TAG } from "@/lib/guess/oneQuestion";
import {
  CARD_RATING_QUEUE_CHANGED,
  flushPendingCardRatings,
  getUnsavedCardRatingDropCount,
  pendingCardRatingCount,
} from "@/lib/guess/ratingRetry";
import { trackGuessLinkShare, trackGuessResultsTap } from "@/lib/guess/analytics";
import { recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";
import { dailyCheckInPrompt, effectiveComeBackAskAnswer } from "@/lib/guess/dailyCheckIn";
import { ACCOUNT_SAVE_RETRY_COPY } from "@/lib/guess/sync";
import { loadLastPlayerName, markSendNameAskAnswered, normalizeBlockedBoardName } from "@/lib/guess/storage";
import type { PlayerEntry } from "@/lib/guess/types";
import { signInFromMoment } from "@/lib/accountAnswer";
import { recordFunnelStep } from "@/lib/funnelCount";

import {
  BackTomorrowChecklist,
  ComeBackAskCard,
  ManualChallengeLink,
  SHOW_WEBSITE_GET_APP_ROW,
  saveChecklistDone,
} from "./BackTomorrowChecklist";
import { BoardErrorBanner } from "./BoardErrors";
import { AdminHiddenPanel, BlockedNamesUndoStrip } from "./BoardModeration";
import { tintFor } from "./CardFace";
import { buildChartData, GameChartsPair } from "./DailyBoard";
import { BotsResult } from "./BotsResult";
import { EditionNotices, Header } from "./DailyHeader";
import LiveCallsPulseCard from "./LiveCallsPulseCard";
import LiveCallTonight from "./LiveCallTonight";
import { AskAFriend, questionShareUrl } from "./OneQuestion";
import { PANEL, PRIMARY, QUIET } from "./playStyles";
import { PublicBoardPanel } from "./PublicBoardPanel";
import PureLuckFace, { pureLuckResultPose } from "./PureLuckFace";
import ResultsMoreWaysPanel from "./ResultsMoreWaysPanel";
import { ReturnForecastCard } from "./ReturnForecastCard";
import ScoreCurveCard from "./ScoreCurveCard";
import { SharePanel } from "./SharePanel";
import SignedInStatsPanel, { formatTodayRankLabel } from "./SignedInStatsPanel";
import { StepTable } from "./StepTable";
import type { Daily } from "./useDailyGame";
import YourCardsPanel from "./YourCardsPanel";

function RatingDeliveryStatus({ day }: { day: string }) {
  const [counts, setCounts] = useState({ pending: 0, dropped: 0 });
  useEffect(() => {
    const refresh = () => setCounts({ pending: pendingCardRatingCount(day), dropped: getUnsavedCardRatingDropCount(day) });
    refresh();
    window.addEventListener(CARD_RATING_QUEUE_CHANGED, refresh);
    return () => window.removeEventListener(CARD_RATING_QUEUE_CHANGED, refresh);
  }, [day]);
  if (!counts.pending && !counts.dropped) return null;
  return (
    <div role="status" className="text-sm text-text-secondary" data-testid="rating-delivery">
      {counts.pending > 0 && (
        <>
          Some feedback is waiting to send.{" "}
          <button type="button" className={QUIET} onClick={() => void flushPendingCardRatings(day)}>
            Try again
          </button>
        </>
      )}
      {counts.dropped > 0 && <p>Some feedback from this game didn’t reach us.</p>}
    </div>
  );
}

/** Two-mode share panel on the 15-card Call Sheet: default to 1-card highlight, toggle to all 15. */
function CallSheetShareSection({
  pack,
  isLegacyPack,
  isToday,
  groupCode,
  challengeScore,
  dayPossessive,
  hashPart,
  isUnnamedSolo,
  boardNickname,
  highlightCard,
  dare,
  renderAll15,
}: {
  pack: Daily["pack"];
  isLegacyPack: boolean;
  isToday: boolean;
  groupCode: string | null;
  challengeScore: number;
  dayPossessive: string;
  hashPart: string;
  isUnnamedSolo: boolean;
  boardNickname: string | null;
  highlightCard: CallHighlight | null;
  /** What the one card asks of a friend. */
  dare: { heading: string; button: string };
  renderAll15: () => React.ReactNode;
}) {
  const [mode, setMode] = useState<"highlight" | "all15">(highlightCard ? "highlight" : "all15");
  const activeMode = highlightCard ? mode : "all15";

  return (
    <section className={PANEL} data-testid="share">
      {highlightCard && (
        <div
          className="mb-3 grid grid-cols-2 gap-1.5 rounded-2xl border border-surface-border bg-surface-elevated p-1"
          role="tablist"
          aria-label="Share options"
          data-testid="share-mode-toggle"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeMode === "highlight"}
            data-testid="share-mode-highlight"
            onClick={() => setMode("highlight")}
            className={`min-h-[38px] rounded-xl px-2 text-xs font-black transition-colors ${
              activeMode === "highlight"
                ? "bg-text-primary text-surface-deep"
                : "text-text-secondary hover:text-text-primary"
            }`}
          >
            Send 1 card
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeMode === "all15"}
            data-testid="share-mode-all15"
            onClick={() => setMode("all15")}
            className={`min-h-[38px] rounded-xl px-2 text-xs font-black transition-colors ${
              activeMode === "all15"
                ? "bg-text-primary text-surface-deep"
                : "text-text-secondary hover:text-text-primary"
            }`}
          >
            Challenge on all 15
          </button>
        </div>
      )}

      {activeMode === "highlight" && highlightCard ? (
        <div data-testid="share-highlight-panel">
          <div className="text-sm font-black text-text-primary">
            {dare.heading}
          </div>
          <p className="mt-1 text-sm text-text-secondary">
            They see only this card and your pick, never your score.
          </p>
          <div className="my-2.5 rounded-2xl border border-surface-border bg-surface-elevated px-3 py-2">
            <p className="line-clamp-2 text-sm font-bold leading-snug text-text-primary">
              {highlightCard.card.prompt}
            </p>
            <p className="mt-1 text-xs font-semibold text-text-secondary">
              Your call: {highlightCard.yourCallLabel}
            </p>
          </div>
          <AskAFriend
            label={dare.button}
            text={highlightShareText(highlightCard.card, highlightCard.pick)}
            url={questionShareUrl(pack, highlightCard.pick, RESULTS_HIGHLIGHT_TAG, highlightCard.index)}
            onSent={(method) => {
              recordFunnelStep("G", "invite_sent", { flushImmediately: true });
              if (!isLegacyPack && isToday) {
                // Keep the overall Daily funnel attribution, but never credit pre-score `share_2.question_share`
                // (`guess_versions.py:14-15`) after the 15-card results screen.
                recordDailyFunnelStep("question_share", { roundKey: pack.id, versionStep: null });
              }
              trackGuessLinkShare({
                guess_day: pack.id,
                share_method: method,
                share_surface: "one_question",
                has_group: Boolean(groupCode),
                is_legacy_pack: isLegacyPack,
              });
            }}
          />
        </div>
      ) : (
        <div data-testid="share-all15-panel">
          <div className="text-sm font-black text-text-primary">
            Which friend could beat {challengeScore}? 🤔
          </div>
          <p className="mt-1 text-sm text-text-secondary">
            {isLegacyPack
              ? hashPart
                ? "Whoever opens the link plays the same cards and sees your guess after each one. They can send it on, and the link keeps everyone."
                : "Whoever opens the link plays the same cards."
              : isUnnamedSolo && !boardNickname
                ? `Whoever opens this link plays ${dayPossessive} cards.`
                : `Whoever opens this link plays ${dayPossessive} cards against this group board and lands on the same standings when finished.`}
          </p>
          {renderAll15()}
        </div>
      )}
    </section>
  );
}

/** What the one card to send says. Missed cards are the better dare, and are the ones offered first. */
function cardDare(card: CallHighlight | null, adGame: boolean) {
  // Paid ads' visitors keep the words they have while their tests run (#15273).
  if (adGame) return { heading: "Send your standout call to a friend", button: "Send this card to a friend" };
  const missed = card?.kind === "twist" && card.points < card.maxPoints;
  return {
    heading: `${missed ? "Your hardest card" : "Your best call"}. Would a friend get it?`,
    button: "Stump a friend on this one",
  };
}

/**
 * After the last card: who won, the boards, the charts and sending it. `liveCall` says whether the
 * game to call tonight is on the screen, null until that is known.
 */
export function dailyResults(
  daily: Daily,
  liveCall: { shown: boolean | null; onShown: (shown: boolean) => void },
) {
  const {
    pack, isLegacyPack, isToday, earlierDayNotice, expiredDayNotice, showDailyEmailReminder, isDesktop,
    boardVisibilityNotice, game, setGame, canShare, groupCode, pendingJoinBoard, boardLoading, boardError,
    saveStatus, packChangedRef, restoreVersionMismatch, restoreVersionMismatchRef, submitGenRef,
    renameReqGenRef, localInteractionGenRef, saveError, conflictName, setConflictName, boardNameDraft,
    setBoardNameDraft, boardNickname, boardEntryId, boardEntryKey, linkSenderName, linkSenderEntryId,
    renameBusy, setRenameBusy, renameError, setRenameError, sendNameAsked, setSendNameAsked,
    sendNamePromptOpen, setSendNamePromptOpen, sendNameDraft, setSendNameDraft, sendNameError,
    setSendNameError, sendNameBusyHint, setSendNameBusyHint, publicBoard, publicBoardLoading,
    publicBoardError, setPublicPage, setPublicRefreshTick, inviteSenderFromUrl, adminToken, hiddenEntries,
    unhideBusyId, moderationError, blockedNames, blockedNameKeySet, cardVotes, cardDownReasons,
    dismissedDownCards, returnSelfForecast, returnAsksAccepted, checklistDoneState, setChecklistDoneState,
    manualChallengeLink, setManualChallengeLink, checklistLinkCopied, setChecklistLinkCopied, reminderStatus,
    reminderError, settledOnHomeThisVisit, dayLabel, dayPossessive, cleanDraftName, total, coin, dailyCheckIn,
    checkInState, notifyChannelState, auth, rememberedSignedIn, hydratedFromAccount, accountSyncError,
    setAccountSyncError, setAccountHydrateTick, accountStreak, myStats, myStatsLoading, myStatsError,
    refreshMyStats, dailyAccountSyncPending, returnForecastSyncPending, detailsOpen, setDetailsOpen,
    inlineLeaderboardOpen, setInlineLeaderboardOpen, everyoneTodayRef, liveReturnForecast,
    effectiveReturnStage, returnSettlementLine, chooseReturnSelfForecast, retryReturnForecastSync,
    acceptReturnAsk, answerNotifyChannel, answerDailyCheckIn, skipDailyCheckIn, handleGetAppTap, loadBoard,
    leaveFailedGroup, isUnnamedSolo, accountMatchedOwnNames, ownEntryIdSet, visiblePeople,
    hiddenGroupBlockedNames, board, boardSkills, stepRows, firstNameSuggestion, restartAfterPackChange,
    playAgain, submitRating, submitDownReason, isResultOwnerMismatchForCurrentAuth, submitFinishedPlayers,
    primaryEntryId, myEntryIds, foreignOrPendingJoinedOwner, handleUnhideEntry, handleUnblockName,
    flushDailyAndForecastPending, persistOddlyFunReminder, startReminderSignIn, activeRefusedBoardName,
    commitUnnamedPlayerName, renameUnnamedBoardEntry, renameConflictAndSave, retrySave, voteFun, hashPart,
    buildChallengeShareUrl, url, boardAdminModeration, boardReport, boardBlock, bots, adGame,
  } = daily;

  const final = standings(pack, board, total);
  const firstPlaceEntries = final.filter((s) => s.place === 1).map((s) => s.entry);
  const winners = firstPlaceEntries.map((e) => e.name);
  const isOwnResultEntry = (entry: PlayerEntry): boolean => {
    if (entry.from === "here") return true;
    const eid = entry.entryId ?? null;
    return eid !== null && ownEntryIdSet.has(eid);
  };
  const winnerLabels = firstPlaceEntries.map((entry) => {
    if (entry.from === "house") return entry.name;
    if (isOwnResultEntry(entry) && (entry.name === "You" || /^Player\s+\d+$/i.test(entry.name.trim()))) {
      return "You";
    }
    return entry.name;
  });
  const coinPoints = totalPoints(pack, coin);
  const report = togetherReport(pack, visiblePeople);
  const wins = topicWins(pack, visiblePeople);
  const byStep = stepWins(pack, visiblePeople);
  const solo = visiblePeople.length === 1;
  const me = game.here[0];
  const callSheet = me ? buildCallSheet(pack, me.guesses) : null;
  // `tomorrow_1` counts who comes back the next day, and a call is a reason to, so a paid ad's
  // visitors don't get one while it runs (#15273).
  const offersCall = Boolean(isToday && !isLegacyPack && solo && me && !adGame);
  const bestTopic = solo && wins.length > 0
    ? wins.slice().sort((a, b) => b.average - a.average)[0]
    : null;
  const groupHumanRows = stepRows.filter((r) => !r.isHouse);
  const isSoloResults = Boolean(solo && !pendingJoinBoard && groupHumanRows.length < 2);

  const { pointSeries, chanceSeries, topPoints } = buildChartData(pack, visiblePeople, board, total, ownEntryIdSet, boardSkills);

  const challengeScore = me
    ? totalPoints(pack, me)
    : game.here.reduce((best, p) => Math.max(best, totalPoints(pack, p)), 0);
  const pureLuckChanceText = pureLuckBeatSentence(pack, challengeScore);

  const groupHumanEntryIds = new Set<number>();
  for (const r of stepRows) {
    if (!r.isHouse && typeof r.entryId === "number" && r.entryId > 0) groupHumanEntryIds.add(r.entryId);
  }
  for (const id of myEntryIds) {
    if (id > 0) groupHumanEntryIds.add(id);
  }

  const readyPublicBoard =
    !isLegacyPack &&
    publicBoard &&
    typeof publicBoard.total_count === "number" &&
    Array.isArray(publicBoard.entries)
      ? publicBoard
      : null;
  const dayHumanEntries = readyPublicBoard
    ? readyPublicBoard.entries.length > 0
      ? readyPublicBoard.entries
      : readyPublicBoard.me
        ? [readyPublicBoard.me]
        : []
    : [];
  const hasMatchedOwnDayEntry = Boolean(
    readyPublicBoard &&
      (Boolean(readyPublicBoard.me) || dayHumanEntries.some((e) => myEntryIds.has(e.entry_id))),
  );
  const fullDayOverlap = Boolean(
    readyPublicBoard &&
      hasMatchedOwnDayEntry &&
      readyPublicBoard.total_count > 1 &&
      dayHumanEntries.length > 0 &&
      readyPublicBoard.total_count === dayHumanEntries.length &&
      dayHumanEntries.every((e) => groupHumanEntryIds.has(e.entry_id)),
  );
  const overlapNoun = isToday ? "today" : `on ${dayLabel}`;
  const fullOverlapRankLine = (() => {
    if (!fullDayOverlap || !readyPublicBoard) return null;
    const totalN = readyPublicBoard.total_count;
    const ownEntries = dayHumanEntries.filter((e) => myEntryIds.has(e.entry_id));
    if (game.here.length <= 1 && (readyPublicBoard.me || ownEntries.length === 1)) {
      const meRank = readyPublicBoard.me?.rank ?? ownEntries[0]?.rank;
      if (typeof meRank === "number") {
        return `You are ${formatOrdinal(meRank)} of ${totalN} ${overlapNoun}.`;
      }
    }
    if (ownEntries.length > 0) {
      return `${ownEntries.map((e) => `${e.nickname} is ${formatOrdinal(e.rank)}`).join(", ")} of ${totalN} ${overlapNoun}.`;
    }
    return `${totalN} ${totalN === 1 ? "player" : "players"} ${overlapNoun}.`;
  })();
  const isOnlyPlayerOnDayBoard = Boolean(
    readyPublicBoard &&
      readyPublicBoard.total_count === 1 &&
      (Boolean(readyPublicBoard.me) || dayHumanEntries.some((e) => myEntryIds.has(e.entry_id))),
  );
  const firstToPlayLine = isOnlyPlayerOnDayBoard
    ? isToday
      ? "You are the first to play today."
      : `You were the first on ${dayLabel}.`
    : null;
  const showPublicBoardInline = Boolean(
    !isLegacyPack &&
      !fullDayOverlap &&
      (inlineLeaderboardOpen || (isSoloResults && !isOnlyPlayerOnDayBoard)),
  );
  const rawGlobalStanding = (() => {
    if (isLegacyPack) return null;
    if (readyPublicBoard?.me) {
      return `${formatOrdinal(readyPublicBoard.me.rank)} of ${readyPublicBoard.total_count} ${overlapNoun}`;
    }
    return formatTodayRankLabel(
      publicBoard?.score_curve,
      challengeScore,
      publicBoard?.me?.points ?? null,
    );
  })();
  const globalStandingPill =
    rawGlobalStanding && rawGlobalStanding !== "--" ? rawGlobalStanding : null;
  const everyoneTodayLinkLabel =
    readyPublicBoard && !isOnlyPlayerOnDayBoard && readyPublicBoard.total_count > 0
      ? readyPublicBoard.me
        ? `${formatOrdinal(readyPublicBoard.me.rank)} of ${readyPublicBoard.total_count} ${overlapNoun} · ${inlineLeaderboardOpen ? "Hide board" : "See board"}`
        : `See all ${readyPublicBoard.total_count} ${overlapNoun} · ${inlineLeaderboardOpen ? "Hide board" : "See board"}`
      : null;

  const message = shareMessage(
    game.here.map((p) => ({ name: p.name, points: totalPoints(pack, p) })),
    coinPoints,
    url,
    me ? pack.steps.map((info, i) => `${info.name} ${stepScoreLabel(pack, me, i)}`) : [],
  );

  const hasTypedOwnName =
    game.here.length !== 1 || cleanDraftName(game.here[0]?.name ?? "").toLowerCase() !== "you";
  const needsSendNameAsk = game.phase === "results" && !hasTypedOwnName && !sendNameAsked && !loadLastPlayerName();
  const buildChallengeShareText = () => {
    if (solo && me) {
      return `I scored ${challengeScore} on Oddly Fun. Can you beat me?`;
    }
    return winners.length === 1
      ? `${winners[0]} scored ${final[0].points} on Oddly Fun.`
      : `Play ${dayPossessive} Oddly Fun.`;
  };
  const resultShareText = buildChallengeShareText();

  const together = report.together;
  const togetherLine =
    report.together > report.best
      ? `Together you scored ${together}. That is better than any one of you.`
      : report.beat === 0
        ? `Together you scored ${together}. Every one of you did better alone.`
        : `Together you scored ${together}. That beats ${report.beat} of the ${visiblePeople.length} of you.`;
  const coinLine =
    together > report.coin
      ? `Pure Luck scored ${report.coin}. Together you beat it by ${together - report.coin}.`
      : together < report.coin
        ? `Pure Luck scored ${report.coin}. It beat the lot of you by ${report.coin - together}.`
        : `Pure Luck scored ${report.coin}. A tie.`;
  const withoutLine = report.without
    ? `Without ${report.without.name}, together you score ${report.without.score}.${
        together <= report.coin && report.without.score > report.coin ? " You would have beaten Pure Luck." : ""
      }`
    : "";

    const cleanUrlInviteSender = inviteSenderFromUrl?.trim().toLowerCase() ?? null;
    const urlSenderMatchesAccountName = Boolean(
      cleanUrlInviteSender &&
        auth?.user?.displayName &&
        cleanUrlInviteSender === cleanDailyNickname(auth.user.displayName).toLowerCase(),
    );
    const safeUrlInviteSender =
      inviteSenderFromUrl &&
      cleanUrlInviteSender &&
      Boolean(groupCode) &&
      !boardLoading &&
      !(linkSenderEntryId !== null && ownEntryIdSet.has(linkSenderEntryId)) &&
      !accountMatchedOwnNames.has(cleanUrlInviteSender) &&
      !(boardNickname && cleanUrlInviteSender === boardNickname.trim().toLowerCase()) &&
      !urlSenderMatchesAccountName &&
      !hydratedFromAccount &&
      !blockedNameKeySet.has(cleanUrlInviteSender)
        ? inviteSenderFromUrl
        : null;
    const otherPeople = visiblePeople.filter((p) => p.from !== "here" && p.from !== "house");
    const visibleLinks = game.link.filter(
      (l) => !blockedNameKeySet.has(normalizeBlockedBoardName(l.name)),
    );
    const cleanLinkSender = linkSenderName?.trim().toLowerCase() ?? null;
    const linkSenderIsSelf = Boolean(
      (linkSenderEntryId !== null && ownEntryIdSet.has(linkSenderEntryId)) ||
        (cleanLinkSender &&
          (accountMatchedOwnNames.has(cleanLinkSender) ||
            (boardNickname && cleanLinkSender === boardNickname.trim().toLowerCase()) ||
            (auth?.user?.displayName &&
              cleanLinkSender === cleanDailyNickname(auth.user.displayName).toLowerCase()))),
    );
    const hasNamedInviteSender = Boolean(
      (linkSenderName || linkSenderEntryId !== null) &&
        !linkSenderIsSelf &&
        !(cleanLinkSender && blockedNameKeySet.has(cleanLinkSender)),
    );
    const matchedInviteSender =
      linkSenderEntryId !== null
        ? (otherPeople.find((p) => p.entryId === linkSenderEntryId) ??
          otherPeople.find(
            (p) =>
              p.from === "link" &&
              (p.entryId == null) &&
              (!cleanLinkSender || p.name.trim().toLowerCase() === cleanLinkSender),
          ) ??
          null)
        : linkSenderName
          ? (otherPeople.find(
              (p) => p.name.trim().toLowerCase() === linkSenderName.trim().toLowerCase(),
            ) ?? null)
          : null;
    const senderEntry =
      game.here.length === 1 && me
        ? hasNamedInviteSender
          ? matchedInviteSender
          : (visibleLinks[0] ?? null)
        : null;
    const inviteSenderName = hasNamedInviteSender
      ? (matchedInviteSender?.name ?? safeUrlInviteSender)
      : (senderEntry?.name ?? visibleLinks[0]?.name ?? otherPeople[0]?.name ?? safeUrlInviteSender);
    const handleSendChallenge = async () => {
      setManualChallengeLink(undefined);
      let method: "native_share" | "copy" | null = null;
      if (canShare && typeof navigator !== "undefined" && typeof navigator.share === "function") {
        try {
          await navigator.share({
            url,
            text: resultShareText,
          });
          method = "native_share";
        } catch (error) {
          if (!(error instanceof Error && error.name === "AbortError")) setManualChallengeLink(url);
          return;
        }
      } else if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
        try {
          await navigator.clipboard.writeText(url);
          method = "copy";
          setChecklistLinkCopied(true);
        } catch {
          setManualChallengeLink(url);
          return;
        }
      } else {
        setManualChallengeLink(url);
        return;
      }

      setChecklistDoneState(saveChecklistDone(pack.id, { challenge: true }));
      acceptReturnAsk("challenge");
      recordFunnelStep("G", "invite_sent", { flushImmediately: true });
      if (!isLegacyPack && isToday) {
        recordDailyFunnelStep("share", { roundKey: pack.id });
      }
      trackGuessLinkShare({
        guess_day: pack.id,
        share_method: method,
        share_surface: "results",
        has_group: Boolean(groupCode),
        is_legacy_pack: isLegacyPack,
      });
    };
    const selfConfirmedOnBoard =
      !isLegacyPack &&
      !pendingJoinBoard &&
      saveStatus !== "saving" &&
      saveStatus !== "conflict" &&
      saveStatus !== "pack_changed" &&
      saveStatus !== "error" &&
      (Boolean(publicBoard?.me) || (saveStatus === "saved" && (myEntryIds.size > 0 || Boolean(boardEntryId))));
    const boardContextLine = inviteSenderName
      ? `See how you and ${inviteSenderName} did.`
      : selfConfirmedOnBoard
        ? isToday
          ? "Your score is on today's board."
          : `Your score is on ${dayPossessive} board.`
        : null;

  if (!isLegacyPack && restoreVersionMismatch) {
    return (
      <div className="px-1 pb-4">
        <div className="mx-auto max-w-md space-y-4" data-testid="results">
          <Header pack={pack} right="" />
          <EditionNotices
            earlierDayNotice={isToday ? earlierDayNotice : null}
            expiredDayNotice={expiredDayNotice}
          />
          <section className={PANEL} data-testid="save-error" role="alert">
            <div className="text-sm font-black text-text-primary">Could not save to the group board.</div>
            <p className="mt-1 text-sm text-text-secondary">{saveError || DAILY_PACK_CHANGED_COPY}</p>
            <button
              type="button"
              onClick={restartAfterPackChange}
              data-testid="save-pack-changed-restart"
              className={`${QUIET} mt-3`}
            >
              Start fresh
            </button>
          </section>
        </div>
      </div>
    );
  }

  return (
    <div className="px-1 pb-4">
      <div className="mx-auto max-w-md space-y-4" data-testid="results">
        {!isToday && !isLegacyPack && (
          <div className={PANEL} data-testid="earlier-day-banner">
            <p className="text-base font-black text-text-primary">This is {dayLabel}&apos;s game.</p>
            <a
              href="/guess?from=start"
              className={`mt-3 flex items-center justify-center ${PRIMARY}`}
              data-testid="today-link"
            >
              Play today&apos;s cards
            </a>
          </div>
        )}
        <Header pack={pack} right="" />
        <EditionNotices
          earlierDayNotice={isToday || isLegacyPack ? earlierDayNotice : null}
          expiredDayNotice={expiredDayNotice}
        />
        {boardError && (
          <BoardErrorBanner
            error={boardError}
            canRetry={Boolean(groupCode) && boardError.canRetry}
            onRetry={() => {
              if (groupCode) void loadBoard(groupCode);
            }}
            onLeaveGroup={leaveFailedGroup}
          />
        )}
        {!isLegacyPack && groupCode && foreignOrPendingJoinedOwner && (
          accountSyncError ? (
            <section className={PANEL} data-testid="account-sync-error" role="alert">
              <div className="text-sm font-black text-text-primary">Could not check your saved game.</div>
              <p className="mt-1 text-sm text-text-secondary">{accountSyncError}</p>
              <button
                type="button"
                onClick={() => {
                  setAccountSyncError(null);
                  setAccountHydrateTick((t) => t + 1);
                }}
                data-testid="account-sync-retry"
                className={`${QUIET} mt-3`}
              >
                Try again
              </button>
            </section>
          ) : (
            <p className={`${PANEL} text-sm text-text-secondary`} data-testid="account-sync-loading">
              Loading your game…
            </p>
          )
        )}
        {!isLegacyPack &&
          pendingJoinBoard &&
          groupCode &&
          !foreignOrPendingJoinedOwner &&
          saveStatus !== "conflict" &&
          !activeRefusedBoardName && (
          <section className={PANEL} data-testid="add-my-game-panel">
              <div className="text-sm font-black text-text-primary">
                {isUnnamedSolo
                  ? "You already finished this day's cards."
                  : `You already finished this day's cards as ${joinNames(game.here.map((p) => p.name))}.`}
              </div>
              <p className="mt-1 text-sm text-text-secondary">
                Add your game to this group&apos;s board so everyone here sees your score.
              </p>
              <button
                type="button"
                onClick={() => {
                  if (isResultOwnerMismatchForCurrentAuth()) return;
                  localInteractionGenRef.current += 1;
                  void submitFinishedPlayers(groupCode, game.here);
                }}
                disabled={saveStatus === "saving"}
                data-testid="add-my-game-btn"
                className={`${PRIMARY} mt-3`}
              >
                Add my game to this board
              </button>
            </section>
        )}
        {!isLegacyPack && saveStatus === "saving" && (
          <p className={`${PANEL} text-sm text-text-secondary`} data-testid="save-status">
            Saving your finished game to the group board…
          </p>
        )}
        {!isLegacyPack && (saveStatus === "conflict" || saveStatus === "pack_changed" || saveStatus === "error") && saveError && (
          <section className={PANEL} data-testid="save-error" role="alert">
            <div className="text-sm font-black text-text-primary">Could not save to the group board.</div>
            <p className="mt-1 text-sm text-text-secondary">{saveError}</p>
            {saveStatus === "pack_changed" ? (
              <button
                type="button"
                onClick={restartAfterPackChange}
                data-testid="save-pack-changed-restart"
                className={`${QUIET} mt-3`}
              >
                Start fresh
              </button>
            ) : saveStatus === "conflict" ? (
              <>
                {boardVisibilityNotice && (
                  <p className="mt-1 text-xs text-text-secondary" data-testid="conflict-board-notice">
                    {boardVisibilityNotice} Up to 12 characters.
                  </p>
                )}
                <div className="mt-3 flex gap-2">
                  <input
                    value={conflictName}
                    onChange={(e) => setConflictName(e.target.value)}
                    maxLength={12}
                    placeholder="Pick another nickname"
                    data-testid="conflict-name-input"
                    className="min-h-[44px] min-w-0 flex-1 rounded-2xl border-2 border-surface-border bg-surface-card px-3 text-sm font-bold text-text-primary placeholder:text-text-muted"
                  />
                  <button
                    type="button"
                    onClick={renameConflictAndSave}
                    disabled={!cleanDraftName(conflictName) || !isAllowedNicknameChars(conflictName)}
                    data-testid="conflict-save-button"
                    className={QUIET}
                  >
                    Save name
                  </button>
                </div>
              </>
            ) : (
              <button
                type="button"
                onClick={retrySave}
                data-testid="save-retry-button"
                className={`${QUIET} mt-3`}
              >
                Try saving again
              </button>
            )}
          </section>
        )}
        {(() => {
          const markGridNode =
            callSheet && callSheet.marks.length > 0 ? (
              <div
                className="mx-auto mt-3 grid max-w-[168px] grid-cols-5 gap-1.5"
                aria-label="Spoiler-free card marks"
                data-testid="results-mark-grid"
              >
                {callSheet.marks.map((mark, idx) => (
                  <span
                    key={idx}
                    role="img"
                    aria-label={`Card ${idx + 1}: ${mark === "hit" ? "hit" : mark === "close" ? "close" : "miss"}`}
                    data-mark={mark}
                    className={`h-4 w-full rounded-md ${
                      mark === "hit"
                        ? "bg-accent-live"
                        : mark === "close"
                          ? "bg-accent-warning"
                          : "border-2 border-surface-border bg-surface-elevated"
                    }`}
                  />
                ))}
              </div>
            ) : null;

          if (senderEntry && me) {
            const myTotal = totalPoints(pack, me);
            const senderTotal = totalPoints(pack, senderEntry);
            const vsSenderHeadline =
              myTotal > senderTotal
                ? `You beat ${senderEntry.name}, ${myTotal} to ${senderTotal}.`
                : myTotal < senderTotal
                  ? `${senderEntry.name} beat you, ${senderTotal} to ${myTotal}.`
                  : `You and ${senderEntry.name} tied at ${myTotal}.`;
            return (
              <div className="min-h-[176px] text-center" data-testid="results-hero-summary">
                {myTotal >= senderTotal && (
                  <div className="text-5xl" aria-hidden="true">
                    {myTotal > senderTotal ? "🏆" : "🤝"}
                  </div>
                )}
                <h2 className="mt-1 text-2xl font-black text-text-primary" data-testid="winner">
                  {vsSenderHeadline}
                </h2>
                <p className="mt-1 text-base text-text-primary" data-testid="results-totals-line">
                  {pureLuckChanceText}
                </p>
                {globalStandingPill && (
                  <div className="mt-2 flex flex-wrap items-center justify-center gap-2">
                    <span
                      className="rounded-full border border-surface-border bg-surface-card px-2.5 py-0.5 text-xs font-black text-text-primary"
                      data-testid="results-global-rank-pill"
                    >
                      {globalStandingPill}
                    </span>
                  </div>
                )}
                {markGridNode}
              </div>
            );
          }
          if (solo && me) {
            const myTotal = totalPoints(pack, me);
            const dayMax = packMax(pack);
            const soloSubject =
              me.name === "You" || /^Player\s+\d+$/i.test(me.name.trim()) ? "You" : me.name;
            const soloHeadline =
              myTotal > coinPoints
                ? `${soloSubject} beat Pure Luck.`
                : myTotal < coinPoints
                  ? "Pure Luck wins. Ouch."
                  : `${soloSubject} tied Pure Luck.`;
            const marginCopy =
              myTotal > coinPoints
                ? `You beat Pure Luck by ${myTotal - coinPoints}.`
                : myTotal < coinPoints
                  ? `Pure Luck beat you by ${coinPoints - myTotal}. It happens to the best.`
                  : "You tied Pure Luck.";
            return (
              <div className="min-h-[176px] text-center" data-testid="results-hero-summary">
                {myTotal > coinPoints ? (
                  <div className="flex h-[56px] items-center justify-center gap-3">
                    <span className="text-5xl leading-none" aria-hidden="true">
                      🏆
                    </span>
                    <PureLuckFace pose="grumpy" size={56} />
                  </div>
                ) : (
                  <div className="flex h-[56px] items-center justify-center">
                    <PureLuckFace
                      pose={myTotal < coinPoints ? "ooh" : "idle"}
                      size={56}
                    />
                  </div>
                )}
                <h2 className="mt-1 text-3xl font-black text-text-primary" data-testid="winner">
                  {soloHeadline}
                </h2>
                <p className="mt-1 text-base text-text-primary" data-testid="results-totals-line">
                  You {myTotal} of {dayMax}, Pure Luck {coinPoints}. {marginCopy}
                </p>
                <p className="mt-1 text-sm text-text-primary" data-testid="results-pure-luck-chance">
                  {pureLuckChanceText}
                </p>
                {(globalStandingPill || bestTopic) && (
                  <div className="mt-2 flex flex-wrap items-center justify-center gap-2">
                    {globalStandingPill && (
                      <span
                        className="rounded-full border border-surface-border bg-surface-card px-2.5 py-0.5 text-xs font-black text-text-primary"
                        data-testid="results-global-rank-pill"
                      >
                        {globalStandingPill}
                      </span>
                    )}
                    {bestTopic && (
                      <span
                        className={`rounded-full px-2.5 py-0.5 text-xs font-black ${tintFor(bestTopic.topic).chip}`}
                        data-testid="results-best-topic-pill"
                      >
                        Best: {bestTopic.topic}
                      </span>
                    )}
                  </div>
                )}
                {markGridNode}
              </div>
            );
          }
          return (
            <div className="min-h-[176px] text-center" data-testid="results-hero-summary">
              {firstPlaceEntries.some((e) => e.from === "house") ? (
                <div className="flex h-[56px] items-center justify-center">
                  <PureLuckFace
                    pose={firstPlaceEntries.length === 1 && firstPlaceEntries[0].from === "house" ? "ooh" : "idle"}
                    size={56}
                  />
                </div>
              ) : (
                <div className="flex h-[56px] items-center justify-center text-5xl leading-none" aria-hidden="true">
                  🏆
                </div>
              )}
              <h2 className="mt-1 text-3xl font-black text-text-primary" data-testid="winner">
                {firstPlaceEntries.length === 1 && firstPlaceEntries[0].from === "house"
                  ? "Pure Luck wins. Ouch."
                  : winnerLabels.length === 1
                    ? `${winnerLabels[0]} won your group.`
                    : `${joinNames(winnerLabels)} tied for first in your group.`}
              </h2>
              <p className="mt-1 text-sm text-text-primary" data-testid="results-pure-luck-chance">
                {pureLuckChanceText}
              </p>
              {globalStandingPill && (
                <div className="mt-2 flex flex-wrap items-center justify-center gap-2">
                  <span
                    className="rounded-full border border-surface-border bg-surface-card px-2.5 py-0.5 text-xs font-black text-text-primary"
                    data-testid="results-global-rank-pill"
                  >
                    {globalStandingPill}
                  </span>
                </div>
              )}
              {markGridNode}
            </div>
          );
        })()}

        {solo && me && (
          <BotsResult
            pack={pack}
            mine={totalPoints(pack, me)}
            bots={bots}
            record={
              auth?.isAuthenticated && myStats?.recent_plays?.some((play) => play.day === pack.id)
                ? (myStats.bots_record ?? null)
                : null
            }
            signIn={
              auth?.isAuthAvailable && !auth.isAuthenticated && !auth.isLoading
                ? {
                    error: auth.authError ?? null,
                    onApple: () => {
                      acceptReturnAsk("account");
                      void signInFromMoment("first_guess_finish", auth.signInWithApple);
                    },
                    onGoogle: () => {
                      acceptReturnAsk("account");
                      void signInFromMoment("first_guess_finish", auth.signInWithGoogle);
                    },
                  }
                : null
            }
          />
        )}

        {!isLegacyPack && isToday && (
          <p className="text-center text-sm font-semibold text-text-primary" data-testid="daily-next-cards-note">
            {hoursUntilNextDailyCards()}
          </p>
        )}

        {callSheet && (callSheet.sharpestCall || callSheet.biggestTwist) && (
          <section className={PANEL} data-testid="call-sheet-highlights">
            <div className="text-sm font-black text-text-primary">Your Call Sheet</div>
            <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
              {callSheet.sharpestCall && (
                <div
                  className="rounded-2xl border border-surface-border bg-surface-elevated p-3"
                  data-testid="highlight-sharpest"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-black uppercase tracking-wide text-kit-accent">
                      Best call
                    </span>
                    <span className="text-xs font-black tabular-nums text-text-primary">
                      +{callSheet.sharpestCall.points}
                    </span>
                  </div>
                  <p className="mt-1 line-clamp-2 text-sm font-bold leading-snug text-text-primary">
                    {callSheet.sharpestCall.card.prompt}
                  </p>
                  <p className="mt-1 text-xs text-text-secondary">
                    You: {callSheet.sharpestCall.yourCallLabel} · World: {callSheet.sharpestCall.worldLabel}
                  </p>
                  <p className="mt-0.5 text-xs font-bold text-text-primary">
                    {callSheet.sharpestCall.summaryLine}
                  </p>
                </div>
              )}
              {callSheet.biggestTwist && (
                <div
                  className="rounded-2xl border border-surface-border bg-surface-elevated p-3"
                  data-testid="highlight-twist"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-black uppercase tracking-wide text-accent-warning">
                      {callSheet.biggestTwist.summaryLine === "Tough close call"
                        ? "Closest call"
                        : "Biggest twist"}
                    </span>
                    <span className="text-xs font-black tabular-nums text-text-primary">
                      +{callSheet.biggestTwist.points}
                    </span>
                  </div>
                  <p className="mt-1 line-clamp-2 text-sm font-bold leading-snug text-text-primary">
                    {callSheet.biggestTwist.card.prompt}
                  </p>
                  <p className="mt-1 text-xs text-text-secondary">
                    You: {callSheet.biggestTwist.yourCallLabel} · World: {callSheet.biggestTwist.worldLabel}
                  </p>
                  <p className="mt-0.5 text-xs font-bold text-text-primary">
                    {callSheet.biggestTwist.summaryLine}
                  </p>
                </div>
              )}
            </div>
          </section>
        )}

        {/* Beat 2/3 integration slot: reserved for #17007 BotsResult (AI bot rivals after card 15). */}

        {!isLegacyPack && effectiveReturnStage === "first_return" && returnSettlementLine && !settledOnHomeThisVisit && (
          <section className={PANEL} data-testid="return-settlement">
            <p className="text-sm font-bold text-text-primary">{returnSettlementLine}</p>
          </section>
        )}

        <CallSheetShareSection
          pack={pack}
          isLegacyPack={isLegacyPack}
          isToday={isToday}
          groupCode={groupCode}
          challengeScore={challengeScore}
          dayPossessive={dayPossessive}
          hashPart={hashPart}
          isUnnamedSolo={isUnnamedSolo}
          boardNickname={boardNickname}
          highlightCard={callSheet?.shareableCard ?? null}
          dare={cardDare(callSheet?.shareableCard ?? null, adGame)}
          renderAll15={() => (
          <SharePanel
            message={message}
            shareUrl={url}
            shareText={resultShareText}
            canShare={canShare}
            testId="share-panel"
            shouldAskName={needsSendNameAsk}
            nameAskOpen={sendNamePromptOpen}
            onOpenNameAsk={() => {
              setSendNameDraft(firstNameSuggestion ?? "");
              setSendNameError(null);
              setSendNamePromptOpen(true);
            }}
            renderNameAsk={({ shareWith }) => {
              const submitSendName = async () => {
                if (renameBusy) {
                  setSendNameBusyHint(true);
                  return;
                }
                const nextName = cleanDraftName(sendNameDraft);
                if (!nextName || nextName.toLowerCase() === "you" || (!isLegacyPack && !isAllowedNicknameChars(sendNameDraft))) {
                  setSendNameError("Letters, numbers, spaces, periods, apostrophes, and hyphens only.");
                  return;
                }
                const startSubmitGen = submitGenRef.current;
                const saved = await commitUnnamedPlayerName(nextName, {
                  onError: (msg) => setSendNameError(msg),
                });
                if (
                  !saved ||
                  startSubmitGen !== submitGenRef.current ||
                  packChangedRef.current ||
                  restoreVersionMismatchRef.current
                ) {
                  return;
                }
                const nextUrl = buildChallengeShareUrl(nextName);
                const nextText = buildChallengeShareText();
                setSendNamePromptOpen(false);
                setSendNameError(null);
                trackGuessResultsTap({
                  guess_day: pack.id,
                  tap_target: "send_name_save",
                  has_group: Boolean(groupCode),
                  is_legacy_pack: isLegacyPack,
                });
                shareWith(nextUrl, nextText);
              };
              return (
                <div
                  className="mt-2 rounded-2xl border-2 border-surface-border bg-surface-elevated p-3"
                  data-testid="send-name-ask"
                >
                  <p className="text-sm font-black text-text-primary" data-testid="send-name-heading">
                    What should we call you?
                  </p>
                  <p className="mt-0.5 text-xs text-text-secondary">
                    {boardVisibilityNotice
                      ? `Your friend sees this on the invite. ${boardVisibilityNotice}`
                      : "Your friend sees this on the invite and the group board."}
                  </p>
                  <input
                    value={sendNameDraft}
                    onChange={(e) => {
                      setSendNameDraft(e.target.value);
                      if (sendNameError) setSendNameError(null);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") void submitSendName();
                    }}
                    maxLength={12}
                    autoComplete="given-name"
                    aria-label="Your name"
                    aria-busy={renameBusy || undefined}
                    placeholder="Your name"
                    data-testid="send-name-input"
                    className="mt-2 min-h-[44px] w-full rounded-2xl border-2 border-surface-border bg-surface-card px-3 text-sm font-bold text-text-primary placeholder:text-text-muted"
                  />
                  {(sendNameDraft.trim().length > 0 && !isAllowedNicknameChars(sendNameDraft)) || sendNameError ? (
                    <p className="mt-1 text-xs font-semibold text-accent-danger" role="alert" data-testid="send-name-error">
                      {sendNameError ?? "Letters, numbers, spaces, periods, apostrophes, and hyphens only."}
                    </p>
                  ) : null}
                  {renameBusy && sendNameBusyHint ? (
                    <p className="mt-1 text-xs font-semibold text-text-secondary" role="status" data-testid="send-name-busy">
                      Saving…
                    </p>
                  ) : null}
                  <div className="mt-2 flex gap-2">
                    <button
                      type="button"
                      data-testid="send-name-save"
                      disabled={
                        renameBusy ||
                        !cleanDraftName(sendNameDraft) ||
                        cleanDraftName(sendNameDraft).toLowerCase() === "you" ||
                        (!isLegacyPack && !isAllowedNicknameChars(sendNameDraft))
                      }
                      onClick={() => void submitSendName()}
                      className="min-h-[44px] flex-1 rounded-2xl bg-text-primary px-4 text-sm font-black text-surface-deep disabled:opacity-40"
                    >
                      {renameBusy ? "Saving…" : "Save and send"}
                    </button>
                    <button
                      type="button"
                      data-testid="send-name-skip"
                      onClick={() => {
                        if (packChangedRef.current || restoreVersionMismatchRef.current) return;
                        renameReqGenRef.current += 1;
                        setRenameBusy(false);
                        markSendNameAskAnswered();
                        setSendNameAsked(true);
                        setSendNamePromptOpen(false);
                        setSendNameError(null);
                        trackGuessResultsTap({
                          guess_day: pack.id,
                          tap_target: "send_name_skip",
                          has_group: Boolean(groupCode),
                          is_legacy_pack: isLegacyPack,
                        });
                        shareWith();
                      }}
                      className="min-h-[44px] rounded-2xl border-2 border-surface-border bg-surface-card px-4 text-sm font-bold text-text-primary hover:bg-surface-elevated active:opacity-80"
                    >
                      Skip
                    </button>
                  </div>
                </div>
              );
            }}
            onShared={(method) => {
              setChecklistDoneState(saveChecklistDone(pack.id, { challenge: true }));
              acceptReturnAsk("challenge");
              recordFunnelStep("G", "invite_sent", { flushImmediately: true });
              if (!isLegacyPack && isToday) {
                recordDailyFunnelStep("share", { roundKey: pack.id });
              }
              trackGuessLinkShare({
                guess_day: pack.id,
                share_method: method,
                share_surface: "results",
                has_group: Boolean(groupCode),
                is_legacy_pack: isLegacyPack,
              });
            }}
          />
          )}
        />

        {offersCall && me && (
          <LiveCallTonight key={`call-${pack.id}`} pack={pack} guesses={me.guesses} onShown={liveCall.onShown} />
        )}

        {(!isLegacyPack || boardContextLine) && (
          <div className="flex min-h-[20px] items-center px-1" data-testid="board-context-slot">
            {boardContextLine && (
              <p className="text-sm font-black text-text-primary" data-testid="results-board-context">
                {boardContextLine}
              </p>
            )}
          </div>
        )}
        {!isLegacyPack && (auth?.isLoading ? rememberedSignedIn : Boolean(auth?.isAuthenticated)) && (
          <div className="flex h-[20px] items-center px-1" data-testid="account-streak-slot">
            {auth?.isAuthenticated && accountStreak > 0 && (
              <p className="text-xs font-bold text-text-secondary" data-testid="account-daily-streak">
                {accountStreak === 1 ? "1-day streak on your account." : `${accountStreak}-day streak on your account.`}
              </p>
            )}
          </div>
        )}
        {!isLegacyPack && auth?.isAuthenticated && dailyAccountSyncPending && (
          <button
            type="button"
            onClick={() => void flushDailyAndForecastPending()}
            data-testid="daily-account-sync-retry"
            className="min-h-[44px] px-1 text-xs font-bold text-accent-danger underline underline-offset-2"
          >
            {ACCOUNT_SAVE_RETRY_COPY}
          </button>
        )}

        {!isSoloResults && (
          <StepTable
            pack={pack}
            rows={stepRows}
            shown={pack.steps.length}
            pureLuckPose={game.here.length > 0 ? pureLuckResultPose(challengeScore, coinPoints) : "idle"}
            adminModeration={boardAdminModeration}
            boardReport={boardReport}
            boardBlock={boardBlock}
            hiddenBlockedNames={hiddenGroupBlockedNames}
          />
        )}

        {!isLegacyPack && !(isSoloResults && showPublicBoardInline) && (
          <div className="flex min-h-[44px] items-center px-1" data-testid="day-rank-slot">
            {fullOverlapRankLine ? (
              <p className="text-sm font-semibold text-text-primary" data-testid="group-day-rank-line">
                {fullOverlapRankLine}
              </p>
            ) : firstToPlayLine ? (
              <p className="text-sm font-semibold text-text-primary" data-testid="first-to-play-today">
                {firstToPlayLine}
              </p>
            ) : everyoneTodayLinkLabel ? (
              <button
                type="button"
                data-testid="everyone-today-link"
                aria-expanded={inlineLeaderboardOpen}
                onClick={() => {
                  const nextOpen = !inlineLeaderboardOpen;
                  setInlineLeaderboardOpen(nextOpen);
                  trackGuessResultsTap({
                    guess_day: pack.id,
                    tap_target: "jump_everyone_today",
                    has_group: Boolean(groupCode),
                    is_legacy_pack: isLegacyPack,
                  });
                }}
                className="inline-flex min-h-[44px] items-center text-sm font-bold text-text-primary underline underline-offset-4 active:opacity-70"
              >
                {everyoneTodayLinkLabel}
              </button>
            ) : null}
          </div>
        )}

        {!isLegacyPack && !fullDayOverlap && showPublicBoardInline && (
          <div ref={everyoneTodayRef} id="everyone-today">
            <PublicBoardPanel
              pack={pack}
              isToday={isToday}
              board={publicBoard}
              loading={publicBoardLoading}
              error={publicBoardError}
              myEntryIds={myEntryIds}
              primaryEntryId={primaryEntryId}
              herePlayerCount={game.here.length}
              playerScoreForLuck={game.here.length > 0 ? challengeScore : null}
              onPageChange={(nextPage) => setPublicPage(nextPage)}
              onRetry={() => setPublicRefreshTick((t) => t + 1)}
              onSendChallenge={() => {
                void handleSendChallenge();
              }}
              challengeCopied={checklistLinkCopied}
              checklistOpen={
                effectiveReturnStage === "first_session" &&
                returnSelfForecast === "yes"
              }
              adminModeration={boardAdminModeration}
              boardReport={boardReport}
              boardBlock={boardBlock}
              groupEntryIds={groupHumanEntryIds}
            />
          </div>
        )}

        {!isLegacyPack && isUnnamedSolo && boardNickname && groupCode && boardEntryId && boardEntryKey && !foreignOrPendingJoinedOwner && (
          <section className={PANEL} data-testid="unnamed-board-rename">
            <p className="text-sm font-bold text-text-primary">
              You are on this group&apos;s board as {boardNickname}
            </p>
            <p className="mt-0.5 text-xs text-text-secondary">
              {boardVisibilityNotice
                ? `${boardVisibilityNotice} Up to 12 characters.`
                : `${dayPossessive} public board assigns a separate name.`}
            </p>
            <div className="mt-2 flex gap-2">
              <input
                value={boardNameDraft}
                onChange={(e) => {
                  setBoardNameDraft(e.target.value);
                  if (renameError) setRenameError(null);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void renameUnnamedBoardEntry();
                }}
                maxLength={12}
                autoComplete="given-name"
                placeholder="Your name"
                data-testid="board-name-input"
                className="min-h-[44px] min-w-0 flex-1 rounded-2xl border-2 border-surface-border bg-surface-card px-3 text-sm font-bold text-text-primary placeholder:text-text-muted"
              />
              <button
                type="button"
                onClick={() => void renameUnnamedBoardEntry()}
                disabled={
                  renameBusy ||
                  !cleanDraftName(boardNameDraft) ||
                  cleanDraftName(boardNameDraft).toLowerCase() === "you" ||
                  !isAllowedNicknameChars(boardNameDraft)
                }
                data-testid="board-save-button"
                className="min-h-[44px] rounded-2xl bg-text-primary px-4 text-sm font-black text-surface-deep disabled:opacity-40"
              >
                {renameBusy ? "Saving…" : "Save"}
              </button>
            </div>
            {boardNameDraft.trim().length > 0 && !isAllowedNicknameChars(boardNameDraft) && (
              <p className="mt-1 text-xs font-semibold text-accent-danger">
                Letters, numbers, spaces, periods, apostrophes, and hyphens only.
              </p>
            )}
            {renameError && (
              <p className="mt-1 text-xs font-semibold text-accent-danger" role="alert" data-testid="board-rename-error">
                {renameError}
              </p>
            )}
          </section>
        )}

        {!isLegacyPack && manualChallengeLink && returnSelfForecast !== "yes" && (
          <ManualChallengeLink url={manualChallengeLink} />
        )}

        <YourCardsPanel
          pack={pack}
          me={me}
          cardVotes={cardVotes}
          cardDownReasons={cardDownReasons}
          dismissedDownCards={dismissedDownCards}
          hasGroup={Boolean(groupCode)}
          isLegacyPack={isLegacyPack}
          footer={!isLegacyPack ? <RatingDeliveryStatus day={pack.id} /> : null}
          onRateCard={(cardId, cardIndex, vote) => {
            submitRating(cardId, "card", vote);
            if (vote === "up") {
              setGame((g) => ({
                ...g,
                here: g.here.map((p, idx) =>
                  idx === 0 ? { ...p, good: p.good.map((v, k) => (k === cardIndex ? true : v)) } : p,
                ),
              }));
            }
          }}
          onRateDownReason={(cardId, _cardIndex, reason) => {
            submitDownReason(cardId, reason);
          }}
        />

        {(() => {
          const signedOutAskBlockedByReminder = Boolean(
            !isLegacyPack &&
              showDailyEmailReminder &&
              effectiveReturnStage === "first_session" &&
              returnSelfForecast === "yes",
          );
          return (
            <div data-testid={isLegacyPack ? undefined : "you-over-time-slot"}>
              <SignedInStatsPanel
                isAuthenticated={Boolean(auth?.isAuthenticated)}
                authLoading={Boolean(
                  auth?.isAuthAvailable &&
                    auth.isLoading &&
                    !isLegacyPack &&
                    !signedOutAskBlockedByReminder,
                )}
                rememberedSignedIn={rememberedSignedIn}
                statsDisabled={isLegacyPack}
                stats={myStats}
                loading={myStatsLoading}
                error={myStatsError}
                todayRankLabel={formatTodayRankLabel(
                  publicBoard?.score_curve,
                  challengeScore,
                  publicBoard?.me?.points ?? null,
                )}
                onRetry={() => void refreshMyStats()}
                signedOutAsk={{
                  visible: Boolean(
                    auth &&
                      auth.isAuthAvailable &&
                      !auth.isAuthenticated &&
                      !signedOutAskBlockedByReminder &&
                      (!auth.isLoading || (!rememberedSignedIn && !isLegacyPack)),
                  ),
                  dayPossessive: isLegacyPack ? "this game's" : isToday ? "today's" : dayPossessive,
                  authError: auth?.authError ?? null,
                  onApple: () => {
                    acceptReturnAsk("account");
                    if (auth) void signInFromMoment("first_guess_finish", auth.signInWithApple);
                  },
                  onGoogle: () => {
                    acceptReturnAsk("account");
                    if (auth) void signInFromMoment("first_guess_finish", auth.signInWithGoogle);
                  },
                }}
              />
            </div>
          );
        })()}

        {/* On the day itself this says to come back tomorrow, and so does a call for tonight. */}
        {!isLegacyPack && (!offersCall || liveCall.shown === false) && <LiveCallsPulseCard key={pack.id} dayPt={pack.id} />}
        {!isLegacyPack && SHOW_WEBSITE_GET_APP_ROW && (
          <ComeBackAskCard
            done={
              Boolean(checklistDoneState.getApp) ||
              (notifyChannelState.status === "answered" &&
                notifyChannelState.answer === "app_notification" &&
                notifyChannelState.day === pack.id)
            }
            notifyAnswer={effectiveComeBackAskAnswer(notifyChannelState, pack.id)}
            onGetApp={() => {
              handleGetAppTap("results_card");
              answerNotifyChannel("app_notification");
            }}
            onEmailInstead={() => answerNotifyChannel("email")}
            onNoThanks={() => answerNotifyChannel("dont")}
          />
        )}

        {/* #16662: how far this game took the next edition of their radar. It waits
            until this day's game is in their saved record, so somebody who has just
            finished the Daily is never told to go and finish the Daily. */}
        {!isLegacyPack &&
          auth?.isAuthenticated &&
          myStats?.recent_plays?.some((play) => play.day === pack.id) && (
            <RadarProgressStrip surface="game" refreshKey={`${pack.id}:${myStats.days_played}`} />
          )}

        {!isLegacyPack && effectiveReturnStage === "first_session" && (
          <ReturnForecastCard
            forecast={liveReturnForecast}
            selfForecast={returnSelfForecast}
            onChooseSelf={chooseReturnSelfForecast}
            selfForecastPending={returnForecastSyncPending}
            onRetrySelfForecast={retryReturnForecastSync}
            showSelfForecast
            checklist={
              returnSelfForecast === "yes" ? (
                <BackTomorrowChecklist
                  isAuthenticated={Boolean(auth?.isAuthenticated)}
                  challengeDone={Boolean(checklistDoneState.challenge) || returnAsksAccepted.includes("challenge")}
                  challengeCopied={checklistLinkCopied}
                  manualLink={manualChallengeLink}
                  getAppDone={Boolean(checklistDoneState.getApp)}
                  showGetAppRow={false}
                  showDailyEmailReminder={showDailyEmailReminder}
                  reminderStatus={reminderStatus}
                  reminderError={reminderError}
                  signInError={auth?.authError ?? null}
                  onGetApp={() => handleGetAppTap("checklist")}
                  onSignInWithApple={() => {
                    acceptReturnAsk("account");
                    if (auth) void signInFromMoment("first_guess_finish", auth.signInWithApple);
                  }}
                  onSignInWithGoogle={() => {
                    acceptReturnAsk("account");
                    if (auth) void signInFromMoment("first_guess_finish", auth.signInWithGoogle);
                  }}
                  onSendChallenge={() => {
                    void handleSendChallenge();
                  }}
                  onRemindWithApple={() => {
                    void startReminderSignIn("apple");
                  }}
                  onRemindWithGoogle={() => {
                    void startReminderSignIn("google");
                  }}
                  onTurnOnReminder={() => {
                    void persistOddlyFunReminder(true);
                  }}
                  onTurnOffReminder={() => {
                    void persistOddlyFunReminder(false);
                  }}
                />
              ) : null
            }
          />
        )}

        {!isLegacyPack && adminToken && (
          <AdminHiddenPanel
            isToday={isToday}
            dayLabel={dayLabel}
            entries={hiddenEntries}
            busyId={unhideBusyId}
            error={moderationError}
            onUnhide={(entryId) => void handleUnhideEntry(entryId)}
          />
        )}

        <ResultsMoreWaysPanel />

        <section className={PANEL} data-testid="what-bain-luck-is">
          <div className="text-sm font-black text-text-primary">Every card was a live number</div>
          <p className="mt-1 text-sm text-text-primary">
            Bain Luck shows what the world thinks will happen, as one clear percentage. Nothing to bet, nothing to buy.
          </p>
          <a
            href="/discover"
            data-testid="results-discover-link"
            onClick={() =>
              trackGuessResultsTap({
                guess_day: pack.id,
                tap_target: "open_discover",
                has_group: Boolean(groupCode),
                is_legacy_pack: isLegacyPack,
              })
            }
            className="mt-2 inline-flex min-h-[44px] items-center text-sm font-bold text-text-primary underline underline-offset-4 active:opacity-70"
          >
            See what is moving today
          </a>
        </section>

        {checkInState.status !== "skipped" && (
          <section className={PANEL} data-testid="daily-check-in">
            <div className="flex items-start justify-between gap-2">
              <div className="text-sm font-black text-text-primary">{dailyCheckInPrompt(dailyCheckIn, isToday)}</div>
              {checkInState.status === "open" && (
                <button
                  type="button"
                  onClick={skipDailyCheckIn}
                  data-testid="daily-check-in-skip"
                  className="shrink-0 text-xs font-bold text-text-secondary hover:text-text-primary underline-offset-2 hover:underline"
                >
                  Skip
                </button>
              )}
            </div>
            <div className={`mt-2 grid gap-2 ${dailyCheckIn.options.length === 2 ? "grid-cols-2" : "grid-cols-3"}`}>
              {dailyCheckIn.options.map((opt) => {
                const selected = checkInState.status === "answered" && checkInState.answer === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    aria-pressed={selected}
                    disabled={checkInState.status !== "open"}
                    onClick={() => answerDailyCheckIn(opt.value)}
                    data-testid={`daily-check-in-${opt.value}`}
                    className={`flex min-h-[48px] items-center justify-center rounded-2xl border-2 px-2 text-center text-sm font-black transition-transform ${
                      selected
                        ? "border-text-primary bg-text-primary text-white"
                        : checkInState.status === "answered"
                          ? "border-surface-border bg-surface-card text-text-muted opacity-60"
                          : "border-surface-border bg-surface-card text-text-primary active:scale-95"
                    }`}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
            <p className="mt-2 text-sm text-text-secondary" data-testid="daily-check-in-note">
              {checkInState.status === "answered"
                ? isToday
                  ? "Thanks — noted for today."
                  : "Thanks — noted."
                : "One quick tap, optional."}
            </p>
          </section>
        )}

        {(isToday || isLegacyPack) && (
          <button type="button" className={QUIET} onClick={playAgain} data-testid="again-button">
            {isDesktop ? "Someone else's turn" : "Someone else's turn on this phone"}
          </button>
        )}

        <details
          open={detailsOpen}
          onToggle={(e) => setDetailsOpen(e.currentTarget.open)}
          className="space-y-4"
          data-testid="results-more-details"
        >
          <summary
            data-testid="results-more-details-toggle"
            onClick={() => {
              if (!detailsOpen) {
                trackGuessResultsTap({
                  guess_day: pack.id,
                  tap_target: "open_more_details",
                  has_group: Boolean(groupCode),
                  is_legacy_pack: isLegacyPack,
                });
              }
            }}
            className="flex min-h-[48px] cursor-pointer list-none items-center justify-between rounded-3xl border-2 border-surface-border bg-surface-card px-4 py-3 text-sm font-black text-text-primary active:scale-[0.99]"
          >
            <span>More details</span>
            <span className="text-xs font-bold text-text-secondary">
              {detailsOpen ? "Hide" : "Charts, curve, and everyone"}
            </span>
          </summary>
          <div className="space-y-4 pt-1">
            {isSoloResults && (
              <StepTable
                pack={pack}
                rows={stepRows}
                shown={pack.steps.length}
                pureLuckPose={game.here.length > 0 ? pureLuckResultPose(challengeScore, coinPoints) : "idle"}
                adminModeration={boardAdminModeration}
                boardReport={boardReport}
                boardBlock={boardBlock}
                hiddenBlockedNames={hiddenGroupBlockedNames}
              />
            )}

            {!isLegacyPack && !fullDayOverlap && !showPublicBoardInline && (
              <div ref={everyoneTodayRef} id="everyone-today">
                <PublicBoardPanel
                  pack={pack}
                  isToday={isToday}
                  board={publicBoard}
                  loading={publicBoardLoading}
                  error={publicBoardError}
                  myEntryIds={myEntryIds}
                  primaryEntryId={primaryEntryId}
                  herePlayerCount={game.here.length}
                  playerScoreForLuck={game.here.length > 0 ? challengeScore : null}
                  onPageChange={(nextPage) => setPublicPage(nextPage)}
                  onRetry={() => setPublicRefreshTick((t) => t + 1)}
                  onSendChallenge={() => {
                    void handleSendChallenge();
                  }}
                  challengeCopied={checklistLinkCopied}
                  checklistOpen={
                    effectiveReturnStage === "first_session" &&
                    returnSelfForecast === "yes"
                  }
                  adminModeration={boardAdminModeration}
                  boardReport={boardReport}
                  boardBlock={boardBlock}
                  groupEntryIds={groupHumanEntryIds}
                />
              </div>
            )}

            <section className={PANEL} data-testid="fun-vote">
              <div className="text-sm font-black text-text-primary">Which step was the most fun?</div>
              <div className="mt-2 grid grid-cols-3 gap-2">
                {pack.steps.map((info, i) => {
                  const on = me?.fun === i + 1;
                  return (
                    <button
                      key={info.name}
                      type="button"
                      aria-pressed={on}
                      onClick={() => voteFun(i + 1)}
                      data-testid={`fun-${i + 1}`}
                      className={`min-h-[48px] rounded-2xl border-2 px-2 text-sm font-black active:scale-95 ${
                        on ? "border-text-primary bg-text-primary text-white" : "border-surface-border bg-surface-card text-text-primary"
                      }`}
                    >
                      {info.name}
                    </button>
                  );
                })}
              </div>
              {Boolean(hashPart) && !(!isLegacyPack && groupCode && game.phase === "results") && (
                <p className="mt-2 text-sm text-text-secondary">Your pick travels with the link you send.</p>
              )}
            </section>

            {!solo && (
              <section className={PANEL} data-testid="step-wins">
                <div className="text-sm font-black text-text-primary">Who won each step</div>
                <ul className="mt-2 space-y-1.5">
                  {byStep.map((w) => (
                    <li key={w.step} className="flex items-start gap-2">
                      <span className="rounded-full bg-text-primary px-2.5 py-1 text-xs font-black uppercase tracking-wide text-white">
                        {pack.steps[w.step].name}
                      </span>
                      <span className="min-w-0 flex-1 text-sm font-bold leading-snug text-text-primary">
                        {w.names.length === 0 ? "Nobody scored" : joinNames(w.names)}
                      </span>
                      {w.names.length > 0 && <span className="shrink-0 text-sm tabular-nums text-text-secondary">{w.points} points</span>}
                    </li>
                  ))}
                </ul>
              </section>
            )}

            <section className={PANEL} data-testid="topic-wins">
              <div className="text-sm font-black text-text-primary">{solo ? "Where you did best" : "Who won what"}</div>
              <ul className="mt-2 space-y-1.5">
                {wins
                  .slice()
                  .sort((a, b) => b.average - a.average)
                  .map((w) => (
                    <li key={w.topic} className="flex items-start gap-2">
                      <span className={`rounded-full px-2.5 py-1 text-xs font-black uppercase tracking-wide ${tintFor(w.topic).chip}`}>{w.topic}</span>
                      <span className="min-w-0 flex-1 text-sm font-bold leading-snug text-text-primary">
                        {solo ? `${Math.round(Math.max(0, w.average))} a card` : w.names.length === 0 ? "Nobody scored" : joinNames(w.names)}
                      </span>
                      {!solo && w.names.length > 0 && (
                        <span className="shrink-0 text-sm tabular-nums text-text-secondary">{Math.round(w.average)} a card</span>
                      )}
                    </li>
                  ))}
              </ul>
            </section>

            {!solo && (
              <section className={PANEL} data-testid="together">
                <div className="text-sm font-black text-text-primary">All of you against Pure Luck</div>
                <p className="mt-1 text-sm text-text-primary">{togetherLine}</p>
                <p className="mt-1 text-sm text-text-primary">{coinLine}</p>
                {withoutLine && (
                  <p className="mt-1 text-sm font-bold text-text-primary" data-testid="without">
                    {withoutLine}
                  </p>
                )}
                <p className="mt-2 text-sm text-text-secondary">
                  &quot;Together&quot; is your most common tap and your average slider on every card, scored as one more player.
                </p>
              </section>
            )}

            <GameChartsPair
              pointSeries={pointSeries}
              chanceSeries={chanceSeries}
              topPoints={topPoints}
              roundAt={pack.perRound}
              showChance={board.length > 1}
            />

            {!isLegacyPack && (
              <ScoreCurveCard
                scoreCurve={publicBoard?.score_curve}
                dayPossessive={dayPossessive}
                playerScore={challengeScore}
                excludedOwnScore={publicBoard?.me?.points ?? null}
              />
            )}

            {!isLegacyPack && blockedNames.length > 0 && (
              <BlockedNamesUndoStrip
                names={blockedNames}
                onUnblock={handleUnblockName}
                testIdPrefix="device"
              />
            )}
          </div>
        </details>

        <p className="pb-6 text-center text-sm text-text-secondary">Numbers as of {pack.asOf}.</p>
      </div>
    </div>
  );
}
