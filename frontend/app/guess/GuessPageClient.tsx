"use client";

// /guess — GUESS THE CHANCE (425: C, 426: A, 430: A, 443: A, 445: A). An unlisted
// daily challenge: the server hands out each Pacific Time day's fifteen cards from
// open numbers frozen that morning, and finishers in a group link share one
// board kept open with no end date (470: A). Pre-existing `#g=...` links still open the set they
// were made on (`packs.ts`), and an unreachable daily edition degrades to the
// latest built-in set instead of dead-ending.

import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { useCallback, useContext, useEffect, useRef, useState } from "react";

import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import { fetchTodayPack, formatDayLabel, GuessApiError, isValidGroupCode } from "@/lib/guess/api";
import { captureDailyFunnelAttribution, recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";
import { noteGameOpened } from "@/lib/guess/firstDayGroup";
import type { GuessFirstScreenExample } from "@/lib/guess/examples";
import { LATEST_PACK, packForHash } from "@/lib/guess/packs";
import {
  hasSavedTodayGame,
  loadGame,
  loadPendingGroup,
  pacificTodayPackId,
  savePendingGroup,
} from "@/lib/guess/storage";
import type { GamePack, PackCard, VersusCard } from "@/lib/guess/types";
import { adPromisesBots, isPaidAdLink } from "@/lib/guess/adLink";
import {
  adOpenerAnswer,
  adOpenerFrom,
  askedOpenerFrom,
  fetchAdOpener,
  isCardOneToo,
  keepAdOpenerAnswered,
} from "@/lib/guess/adOpener";
import { adPickFor, adPickMarked, hasAdPick, inAdSearch, markAdPick } from "@/lib/guess/adPick";
import { keepBotsMet } from "@/lib/guess/bots";
import { hasTwoAnswers } from "@/lib/guess/engine";
import { loadFriendAnswers } from "@/lib/guess/friendAnswers";
import { alreadyAnsweredSearch, friendQuestionFrom, type FriendQuestion } from "@/lib/guess/oneQuestion";
import { noteOpenGame, offerRivalBoard } from "@/lib/guess/rivalBoard";
import { friendScoreFrom } from "@/lib/guess/scoreBack";
import {
  CARD_ONE_NUDGE_TEST,
  CARD_ONE_NUDGE_VERSIONS,
  CARD_ONE_TEST,
  CARD_ONE_DRAWN,
  CLOVER_FIRST_TEST,
  CLOVER_FIRST_VERSIONS,
  drawVersion,
  leaveTest,
  resumeVersions,
  showPromisedBots,
  SURPRISE_SEND_TEST,
  SURPRISE_SEND_VERSIONS,
  OPENER_SEND_TEST,
  OPENER_SEND_VERSIONS,
} from "@/lib/guess/versions";

import { AdOpenerCard } from "./AdOpenerCard";
import DailyGame from "./DailyGame";
import { FriendCard } from "./FriendCard";
import GameLoading from "./GameLoading";
import { AlreadyAnswered } from "./OneQuestion";
import { TwoScores } from "./ScoreBack";
import usePacificDay from "@/hooks/usePacificGuessDay";

const EDITION_TIMEOUT_MS = 8000;

interface ResolvedEdition {
  pack: GamePack;
  packVersion?: string | null;
  initialGroupCode: string | null;
  isLegacyPack: boolean;
  isToday: boolean;
  autoStartFromDoor: boolean;
  startedFromAd: boolean;
  /** The question this visitor's ad asked, answered before the day's cards. */
  adOpener?: {
    name: string;
    card: VersusCard;
    picked: number | null;
    theirs: number | null;
    answered: number | null;
  } | null;
  /** Their answer to card 1, given by the side of the ad they tapped. */
  adPick?: number | null;
  /** A friend sent that question, so this is a friend's game after it. */
  startedFromFriend?: boolean;
  friendPick?: number | null;
  /** One of cards 2 to 15 that a friend sent, answered by itself before the game. */
  friendCard?: (FriendQuestion & { answered: number | null }) | null;
  /** This visitor's own answer to that card, for the game to keep. */
  keptAnswer?: FriendQuestion | null;
  /** Both answers to a card, when this visitor had given theirs before a friend's link arrived. */
  alreadyAnswered?: { card: PackCard; mine: number; theirs: number } | null;
  /** What a friend got on that day's first five cards. */
  friendScore?: number | null;
  initialGroupError: string | null;
  earlierDayNotice: string | null;
  expiredDayNotice: string | null;
  fallbackNotice: string | null;
  fallbackKind: "failed" | "empty" | null;
  betCheckYesPct: number | null;
}

export default function GuessPage({
  initialExamples,
}: {
  initialExamples?: readonly GuessFirstScreenExample[];
} = {}) {
  usePageTracking({ pageType: "guess", pageTitle: "Oddly Fun" });
  useScrollDepth({ pageType: "guess" });
  useEngagementTime({ pageType: "guess" });

  const router = useContext(AppRouterContext);
  const currentDay = usePacificDay();
  const requestDay = useRef<string | null>(null);
  const [edition, setEdition] = useState<ResolvedEdition | null>(null);
  const activeRequest = useRef<AbortController | null>(null);

  const loadEdition = useCallback(async () => {
    activeRequest.current?.abort();
    if (
      !window.location.search &&
      !window.location.hash &&
      !hasSavedTodayGame() &&
      !loadPendingGroup(pacificTodayPackId())
    ) {
      if (router) {
        router.replace("/guess/start");
      } else if (typeof window !== "undefined" && typeof window.location?.replace === "function") {
        try {
          window.location.replace("/guess/start");
        } catch {
          // Non-browser test environments without router context ignore navigation.
        }
      }
      return;
    }
    requestDay.current = pacificTodayPackId();
    captureDailyFunnelAttribution(window.location.search);
    const request = new AbortController();
    activeRequest.current = request;
    setEdition(null);

    const params = new URLSearchParams(window.location.search);
    const rawGroup = params.get("group");
    const rawDay = params.get("day");
    const legacyPack = !rawGroup && !rawDay ? packForHash(window.location.hash) : null;
    const plainVisit = !rawGroup && !rawDay && !legacyPack;
    // An ad shows a card, so its link opens on one, and it is told there is no betting instead of asked.
    const fromPaidAd = plainVisit && isPaidAdLink(params);
    const fromStartDoor = plainVisit && (params.get("from") === "start" || fromPaidAd);

    // Counted before the game shows, which stores the first-open day that tells a new browser from an old one.
    const show = (next: ResolvedEdition) => {
      noteGameOpened();
      noteOpenGame(next.isLegacyPack ? null : next.pack.id);
      setEdition(next);
    };

    if (legacyPack) {
      show({
        pack: legacyPack,
        initialGroupCode: null,
        isLegacyPack: true,
        isToday: true,
        autoStartFromDoor: false,
        startedFromAd: false,
        initialGroupError: null,
        earlierDayNotice: null,
        expiredDayNotice: null,
        fallbackNotice: null,
        fallbackKind: null,
        betCheckYesPct: null,
      });
      return;
    }

    const validGroup = isValidGroupCode(rawGroup) ? rawGroup : null;
    const groupErr = rawGroup && !validGroup ? "That group link is incomplete, so no group board was loaded." : null;
    const deadline = setTimeout(() => request.abort(), EDITION_TIMEOUT_MS);
    // Asked for beside today's cards, so that waiting for one is waiting for both.
    const askedOpener = plainVisit ? askedOpenerFrom(params) : null;
    const openerName = fromPaidAd ? adOpenerFrom(params) : askedOpener?.name ?? null;
    const openerRequest = openerName ? fetchAdOpener(openerName) : null;

    try {
      const resp = await fetchTodayPack(rawDay, request.signal);
      if (activeRequest.current !== request) return;
      if (!isReadablePackResponse(resp)) {
        throw new Error("Today's cards were unreadable.");
      }
      const isToday = resp.is_today !== false;
      // One question from a friend opens on that question, also when it is read a day late.
      const asked = rawGroup ? null : friendQuestionFrom(params, resp.pack);
      // Someone who had answered it here before keeps their own game, and is not a new answer.
      const savedGame = asked === null ? null : loadGame(resp.pack);
      const kept = asked === null ? null : loadFriendAnswers(resp.pack).find((old) => old.index === asked.index)?.pick ?? null;
      const earlierPick = asked === null ? null : savedGame?.here[0]?.guesses[asked.index] ?? kept;
      // An ad visitor on a new game draws their versions. One already on their way isn't in the tests,
      // and one whose ad asks its own question first, or takes the answer itself, is in no test of
      // how card 1 looks.
      const newAdGame =
        fromPaidAd && isToday && asked === null && !loadGame(resp.pack) && !loadPendingGroup(resp.pack.id);
      const sideTapped = newAdGame && hasAdPick(params);
      // Some days the ad's question is card 1 itself. That visitor starts on card 1, and isn't asked twice.
      const firstCard = (read: VersusCard | null) =>
        newAdGame && read && isCardOneToo(read, resp.pack.cards[0]) ? null : read;
      // The side they tapped is an answer only to the very card they would see first.
      let openerCard = sideTapped && openerRequest ? firstCard(await openerRequest) : null;
      if (activeRequest.current !== request) return;
      const picked = sideTapped ? adPickFor(params, openerCard ?? resp.pack.cards[0]) : null;
      if (picked !== null) {
        markAdPick(resp.pack.id, window.location.search);
        if (openerCard && openerName) keepAdOpenerAnswered(openerName, picked);
      }
      // A saved game may hold the pick of another ad. This visit is then not that ad's.
      const answeredInAd = fromPaidAd && adPickMarked(resp.pack.id, window.location.search);
      if (newAdGame) drawVersion(SURPRISE_SEND_TEST, SURPRISE_SEND_VERSIONS, resp.pack.id);
      if (newAdGame && openerName) drawVersion(OPENER_SEND_TEST, OPENER_SEND_VERSIONS, resp.pack.id);
      // This tab may have waited on the ad's question before, on a link with no pick. That question is
      // answered now, so the day's card 1 is another card, and no part of the nudge's test. The same goes
      // for a later visit from that ad.
      if (picked !== null) leaveTest(CARD_ONE_NUDGE_TEST, resp.pack.id);
      if (newAdGame && !sideTapped && !answeredInAd && (openerName || (resp.pack.cards[0] && hasTwoAnswers(resp.pack.cards[0])))) {
        drawVersion(CARD_ONE_NUDGE_TEST, CARD_ONE_NUDGE_VERSIONS, resp.pack.id);
      }
      if (newAdGame && !params.has("opener") && !sideTapped && resp.pack.cards[0] && hasTwoAnswers(resp.pack.cards[0])) {
        drawVersion(CARD_ONE_TEST, CARD_ONE_DRAWN, resp.pack.id);
        drawVersion(CLOVER_FIRST_TEST, CLOVER_FIRST_VERSIONS, resp.pack.id);
      } else if (fromPaidAd) {
        resumeVersions();
      }
      // An ad that promised the bots shows them to everyone it brings, also in a game they had begun and
      // pick up in a new tab. Such a visit is in no test of what comes after card 5.
      if (fromPaidAd && isToday && adPromisesBots(params.get("utm_content"))) {
        keepBotsMet(resp.pack.id);
        showPromisedBots(resp.pack.id);
      }
      const openerAnswer = askedOpener ? adOpenerAnswer(askedOpener.name) : null;
      const search = answeredInAd
        ? inAdSearch(window.location.search)
        : earlierPick === null && openerAnswer === null
          ? window.location.search
          : alreadyAnsweredSearch(window.location.search);
      if (isToday || asked !== null) {
        // Also when this page has counted its landing already: the steps after it go to the same row.
        captureDailyFunnelAttribution(search);
        recordDailyFunnelStep("landing", { roundKey: resp.pack.id, search });
      }
      if (((newAdGame && !sideTapped) || (askedOpener && isToday)) && openerRequest) openerCard = firstCard(await openerRequest);
      if (activeRequest.current !== request) return;
      if (validGroup) {
        savePendingGroup(resp.pack.id, validGroup);
      }
      const restoredGroup = !rawGroup ? loadPendingGroup(resp.pack.id) : null;
      const effectiveGroup = validGroup ?? restoredGroup;
      const friendPick = asked?.index === 0 && !effectiveGroup && earlierPick === null ? asked.pick : null;
      // Left at the result, before the game began: they come back to that result. In a game several
      // people are playing on this phone, a later card is not shown to one of them early.
      const friendCard =
        asked !== null && asked.index > 0 && !effectiveGroup &&
        (savedGame === null || (savedGame.here.length === 1 && earlierPick === null))
          ? { ...asked, answered: kept }
          : null;
      // Today's card can come with a board for the two of them. Not for someone with a group already, or
      // on a game that began at an ad.
      if (asked !== null && isToday) {
        const rival = params.get("rival");
        const hasGroup = Boolean(effectiveGroup || savedGame?.groupCode || savedGame?.joinedGroups?.length);
        offerRivalBoard(
          resp.pack.id,
          isValidGroupCode(rival) && !hasGroup && !savedGame?.betCheckBeforeCardTwo ? { code: rival, ...asked } : null,
        );
      }
      // The same for an ad's question that a friend sent. Without it, theirs is an ordinary first visit.
      const theirs = askedOpener && openerCard && !effectiveGroup ? askedOpener.pick : null;
      const friendScore = effectiveGroup ? null : friendScoreFrom(params, resp.pack);
      const answeredMidGame = theirs !== null && openerAnswer !== null && loadGame(resp.pack) !== null;
      const sameCards =
        !savedGame?.packChanged &&
        !(savedGame?.packVersion && resp.pack_version && savedGame.packVersion !== resp.pack_version);
      if (typeof window !== "undefined" && window.history?.replaceState) {
        try {
          if (restoredGroup) {
            window.history.replaceState(
              null,
              "",
              isToday
                ? `/guess?group=${encodeURIComponent(restoredGroup)}${window.location.hash}`
                : `/guess?group=${encodeURIComponent(restoredGroup)}&day=${encodeURIComponent(resp.pack.id)}${window.location.hash}`,
            );
          } else if (isToday && rawDay && asked === null && friendScore === null) {
            const nextParams = new URLSearchParams(params);
            nextParams.delete("day");
            const nextQuery = nextParams.toString();
            window.history.replaceState(
              null,
              "",
              `${nextQuery ? `/guess?${nextQuery}` : "/guess"}${window.location.hash}`,
            );
          }
        } catch {
          // Restricted history environments still receive `initialGroupCode` cleanly.
        }
      }
      const earlierNotice =
        !isToday ? `You are viewing ${formatDayLabel(resp.day)}'s cards and board.` : null;
      show({
        pack: resp.pack,
        packVersion: typeof resp.pack_version === "string" && resp.pack_version.trim() ? resp.pack_version.trim() : null,
        initialGroupCode: effectiveGroup,
        isLegacyPack: false,
        isToday,
        autoStartFromDoor:
          (fromStartDoor && !effectiveGroup && isToday) || friendPick !== null || (theirs !== null && !answeredMidGame),
        startedFromAd: fromPaidAd && !effectiveGroup && isToday,
        startedFromFriend: theirs !== null && !answeredMidGame,
        adOpener:
          openerName && openerCard && !answeredMidGame && (newAdGame || theirs !== null)
            ? { name: openerName, card: openerCard, picked, theirs, answered: openerAnswer }
            : null,
        adPick: openerCard ? null : picked,
        friendPick,
        friendCard,
        alreadyAnswered:
          asked !== null && earlierPick !== null && sameCards && savedGame?.here.length === 1
            ? { card: resp.pack.cards[asked.index], mine: earlierPick, theirs: asked.pick }
            : answeredMidGame && openerCard && openerAnswer !== null && theirs !== null
              ? { card: openerCard, mine: openerAnswer, theirs }
              : null,
        friendScore,
        initialGroupError: groupErr,
        earlierDayNotice: earlierNotice,
        expiredDayNotice: null,
        fallbackNotice: null,
        fallbackKind: null,
        betCheckYesPct: resp.bet_check_yes_pct ?? null,
      });
    } catch (err) {
      if (activeRequest.current !== request) return;
      if (rawDay && err instanceof GuessApiError && err.status === 404) {
        try {
          const todayResp = await fetchTodayPack(null, request.signal);
          if (activeRequest.current !== request) return;
          if (!isReadablePackResponse(todayResp)) {
            throw new Error("Today's cards were unreadable.");
          }
          const openedLabel = formatDayLabel(todayResp.day || todayResp.pack.id);
          show({
            pack: todayResp.pack,
            packVersion: typeof todayResp.pack_version === "string" && todayResp.pack_version.trim() ? todayResp.pack_version.trim() : null,
            initialGroupCode: null,
            isLegacyPack: false,
            isToday: todayResp.is_today !== false,
            autoStartFromDoor: false,
            startedFromAd: false,
            initialGroupError: null,
            earlierDayNotice: null,
            expiredDayNotice: openedLabel
              ? `That day's cards and board are not available. Here are today's cards. Playing ${openedLabel} Oddly Fun.`
              : "That day's cards and board are not available. Here are today's cards.",
            fallbackNotice: null,
            fallbackKind: null,
            betCheckYesPct: todayResp.bet_check_yes_pct ?? null,
          });
          return;
        } catch {
          if (activeRequest.current !== request) return;
          show({
            pack: LATEST_PACK,
            initialGroupCode: null,
            isLegacyPack: true,
            isToday: true,
            autoStartFromDoor: false,
            startedFromAd: false,
            initialGroupError: null,
            earlierDayNotice: null,
            expiredDayNotice: null,
            fallbackNotice: "That day's cards are gone. We couldn't load today's cards. You can play the latest set.",
            fallbackKind: "failed",
            betCheckYesPct: null,
          });
          return;
        }
      }
      const unscheduled = err instanceof GuessApiError && err.reason === "unscheduled";
      show({
        pack: LATEST_PACK,
        initialGroupCode: null,
        isLegacyPack: true,
        isToday: true,
        autoStartFromDoor: fromStartDoor,
        startedFromAd: fromPaidAd,
        initialGroupError: null,
        earlierDayNotice: null,
        expiredDayNotice: null,
        fallbackNotice: unscheduled
          ? "No new cards today. Here is the latest set."
          : "We couldn't load today's cards. You can play the latest set.",
        fallbackKind: unscheduled ? "empty" : "failed",
        betCheckYesPct: null,
      });
    } finally {
      clearTimeout(deadline);
    }
  }, []);

  useEffect(() => {
    void loadEdition();
    const onHash = () => {
      void loadEdition();
    };
    window.addEventListener("hashchange", onHash);
    return () => {
      window.removeEventListener("hashchange", onHash);
      activeRequest.current?.abort();
      activeRequest.current = null;
    };
  }, [loadEdition]);

  const previousEdition = Boolean(
    currentDay && currentDay !== requestDay.current && edition?.isToday && !edition.isLegacyPack && edition.pack.id < currentDay,
  );
  const newDayHref = edition?.initialGroupCode
    ? `/guess?group=${encodeURIComponent(edition.initialGroupCode)}`
    : "/guess?from=start";

  return (
    // Two quick taps on a button are two taps, never a zoom.
    <div className="touch-manipulation" data-testid="guess-root">
      {previousEdition && edition && (
        <div className="mx-auto mb-4 max-w-md rounded-3xl border-2 border-surface-border bg-surface-card p-4">
          <p role="status">This is {formatDayLabel(edition.pack.id)}&apos;s game. A new Daily is ready.</p>
          <a className="inline-flex min-h-11 items-center font-bold underline" href={newDayHref} data-testid="new-day-link">
            Play today&apos;s cards
          </a>
        </div>
      )}
      {edition?.fallbackNotice && (
        <div
          className={
            edition.fallbackKind === "failed"
              ? "mx-auto mb-4 max-w-md rounded-3xl border-2 border-status-loss/40 bg-status-loss/5 p-4"
              : "mx-auto mb-4 max-w-md rounded-3xl border-2 border-surface-border bg-surface-card p-4"
          }
          role={edition.fallbackKind === "failed" ? "alert" : "status"}
          data-fallback-kind={edition.fallbackKind ?? undefined}
          data-testid="fallback-edition-banner"
        >
          <p className="text-sm font-semibold text-text-primary">{edition.fallbackNotice}</p>
          {edition.fallbackKind === "failed" && (
            <button
              type="button"
              className="mt-2 min-h-11 rounded-full border-2 border-surface-border bg-surface-card px-4 text-sm font-bold text-text-primary"
              onClick={() => void loadEdition()}
              data-testid="retry-live-button"
            >
              Try live cards again
            </button>
          )}
        </div>
      )}
      {edition?.alreadyAnswered && (
        <AlreadyAnswered
          card={edition.alreadyAnswered.card}
          mine={edition.alreadyAnswered.mine}
          theirs={edition.alreadyAnswered.theirs}
        />
      )}
      {edition && typeof edition.friendScore === "number" && (
        <TwoScores
          pack={edition.pack}
          packVersion={edition.packVersion ?? null}
          theirs={edition.friendScore}
          isToday={edition.isToday && !previousEdition}
        />
      )}
      {edition?.friendCard ? (
        <FriendCard
          key={`${edition.pack.id}:${edition.friendCard.index}`}
          pack={edition.pack}
          asked={edition.friendCard}
          answered={edition.friendCard.answered}
          isToday={edition.isToday && !previousEdition}
          onPlay={(mine) => {
            window.scrollTo(0, 0);
            setEdition((now) =>
              now?.friendCard
                ? { ...now, friendCard: null, keptAnswer: { index: now.friendCard.index, pick: mine }, autoStartFromDoor: true }
                : now,
            );
          }}
        />
      ) : edition?.adOpener ? (
        <AdOpenerCard
          key={edition.adOpener.name}
          name={edition.adOpener.name}
          card={edition.adOpener.card}
          pack={edition.pack}
          picked={edition.adOpener.picked}
          theirs={edition.adOpener.theirs}
          answered={edition.adOpener.answered}
          onAnswered={(mine) => keepAdOpenerAnswered(edition.adOpener?.name ?? "", mine)}
          onPlay={() => {
            window.scrollTo(0, 0);
            setEdition((now) => (now ? { ...now, adOpener: null } : now));
          }}
        />
      ) : edition ? (
        <DailyGame
          key={`${edition.pack.id}:${edition.packVersion ?? ""}:${edition.initialGroupCode ?? ""}:${edition.isLegacyPack ? "legacy" : "daily"}`}
          pack={edition.pack}
          packVersion={edition.packVersion ?? null}
          onPackChangedRestart={() => void loadEdition()}
          initialGroupCode={edition.initialGroupCode}
          isLegacyPack={edition.isLegacyPack}
          isToday={edition.isToday && !previousEdition}
          autoStartFromDoor={edition.autoStartFromDoor}
          startedFromAd={edition.startedFromAd}
          adPick={edition.adPick ?? null}
          startedFromFriend={edition.startedFromFriend}
          friendPick={edition.friendPick ?? null}
          keptAnswer={edition.keptAnswer ?? null}
          initialGroupError={edition.initialGroupError}
          earlierDayNotice={edition.earlierDayNotice}
          expiredDayNotice={edition.expiredDayNotice}
          betCheckYesPct={edition.betCheckYesPct}
          examples={initialExamples}
        />
      ) : (
        <div data-testid="edition-loading">
          <GameLoading message="Loading today's cards…" />
        </div>
      )}
    </div>
  );
}

function isReadablePackResponse(resp: unknown): boolean {
  if (!resp || typeof resp !== "object") return false;
  const pack = (resp as { pack?: unknown }).pack as { id?: unknown; cards?: unknown; steps?: unknown } | undefined;
  return Boolean(
    pack &&
      typeof pack.id === "string" &&
      pack.id.length > 0 &&
      (pack.cards === undefined || (Array.isArray(pack.cards) && pack.cards.length > 0)) &&
      (pack.steps === undefined || Array.isArray(pack.steps)),
  );
}
