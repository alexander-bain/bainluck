"use client";

// Everything the Daily knows and does: the game in play, saving it, the boards, the account
// and sending it. What it looks like is in `DailyGame.tsx`, which says where each screen is.

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import { useGuessSkillProfile } from "@/hooks/useGuessSkillProfile";
import { usePlayChances } from "@/hooks/usePlayChances";
import { dailyFunnelStepCounted, recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";
import { isMetaAdVisit } from "@/lib/metaAdVisit";
import { isFirstDay, noteFirstDayStage, noteFirstDayTomorrow } from "@/lib/guess/firstDayGroup";
import { forgetAdPick, keepAdPickWithGame } from "@/lib/guess/adPick";
import { keepBotsMet, keepsBotsRecord, loadBots, metBotsOn, type BotGame } from "@/lib/guess/bots";
import { nextBotsLine, wasToldOfBots } from "@/lib/guess/nextBots";
import { dareMoment } from "@/lib/guess/surprise";
import { addToCrowd, loadCrowd, rightOfFirstTen, type Crowd } from "@/lib/guess/crowd";
import {
  AFTER_FIVE_TEST,
  AFTER_FIVE_VERSIONS,
  afterFiveVersion,
  countedVersion,
  drawVersion,
  hasPromisedBots,
  resumeVersions,
  RIVALS_TEST,
  RIVALS_VERSIONS,
  showPromisedBots,
  TOMORROW_TEST,
  TOMORROW_VERSIONS,
  versionOf,
  AD_DARE_TEST,
  AD_DARE_VERSIONS,
} from "@/lib/guess/versions";
import { SIGNED_IN_MARKER } from "@/hooks/useAuth";
import { hasStoredAccountSession } from "@/lib/adminAccountSession";
import { fetchUserPreferences, updateEmailPreferences } from "@/lib/api";
import { BACKEND_AUTH_KEY } from "@/lib/firebase";
import {
  cleanName,
  coinEntry,
  COIN_NAME,
  emptyEntry,
  isTap,
  isValidGuess,
  MAX_CARD_SECONDS,
  pointsFor,
  standings,
  startGuess,
  stepIsTaps,
  stepOf,
  stepScore,
  stepScoreLabel,
  TOGETHER_NAME,
  totalPoints,
} from "@/lib/guess/engine";
import {
  adminHideGuessEntry,
  adminUnhideGuessEntry,
  cleanDailyNickname,
  evaluateGroupVisitOnResults,
  fetchAdminHiddenEntries,
  fetchGroupBoard,
  fetchMyGuessStats,
  fetchPublicBoard,
  formatDayLabel,
  generateGroupCode,
  groupEntryToPlayerEntry,
  GuessApiError,
  DAILY_PACK_CHANGED_COPY,
  isAllowedNicknameChars,
  isDailyPackChangedError,
  loadCardDownReason,
  loadCardVote,
  mergeGroupPlayers,
  readerSafeBoardError,
  reportGuessBoardName,
  renameGroupEntry,
  saveCardDownReason,
  saveCardVote,
  submitCardRating,
  submitGroupEntry,
  typedNamesNoticeScope,
  typedNamesVisibilitySentence,
  type AdminHiddenEntry,
  type CardDownReason,
  type CardRatingTarget,
  type CardRatingVote,
  type GroupBoardEntry,
  type GuessUserStatsResponse,
  type PublicBoardResponse,
} from "@/lib/guess/api";
import { decodeGroup, encodeGroup, mergeFromLink, uniqueName } from "@/lib/guess/link";
import { clearFriendAnswers, loadFriendAnswers, withStoredAnswers } from "@/lib/guess/friendAnswers";
import type { FriendQuestion } from "@/lib/guess/oneQuestion";
import { clearFailedCardRating, enqueueFailedCardRating, flushPendingCardRatings } from "@/lib/guess/ratingRetry";
import { askAboutDay, chanceOnCard, type ShownChance } from "@/lib/guess/playChances";
import { roastHistory } from "@/lib/guess/roast";
import type { GuessFirstScreenExample } from "@/lib/guess/examples";
import { APP_STORE_CAMPAIGNS } from "@/lib/brandCopy";
import {
  trackGuessBoardOpen,
  trackGuessDailyPrompt,
  trackGuessGameFinish,
  trackGuessGameStart,
  trackGuessGetAppTap,
  trackGuessStepCardAnswer,
} from "@/lib/guess/analytics";
import {
  NOTIFY_CHANNEL_SPEC,
  dailyQuestionForPack,
  effectiveComeBackAskAnswer,
  isComeBackAskHiddenForPack,
  loadDailyCheckInState,
  loadNotifyChannelState,
  saveDailyCheckInState,
  saveNotifyChannelState,
  type DailyCheckInSpec,
  type DailyCheckInState,
  type NotifyChannelState,
} from "@/lib/guess/dailyCheckIn";
import { GUESS_FIRST_RESULT_EVENT } from "@/lib/analytics/consentBanner";
import { buildOutgoingShareUrl } from "@/lib/share";
import {
  attachConfirmedGroupToPendingDailySave,
  buildDailySyncPayload,
  carryInMyGuessGames,
  clearPendingDailyGroupLink,
  fetchMyGuessGames,
  flushPendingGuessSaves,
  hasCarriedInDay,
  hasCompleteDailyGroupLink,
  hydrateDailyFromSyncedGame,
  loadPendingDailyGroupLink,
  loadPendingGuessSaves,
  markCarriedInDay,
  saveFiveCardDay,
  saveOrQueueGuessGame,
  savePendingDailyGroupLink,
  type SyncedGuessGame,
} from "@/lib/guess/sync";
import {
  addBlockedBoardName,
  clearGame,
  clearLeftFailedGroup,
  clearPendingGroup,
  clearLastPlayerNameIfMatches,
  hasAnsweredBetCheck,
  hasAnsweredSendNameAsk,
  loadBlockedBoardNames,
  loadGame,
  loadGuessLastSignedIn,
  loadLastPlayerName,
  loadLeftFailedGroup,
  loadOrCreateDeviceDefaultPlayerName,
  loadOwnBoardEntryIds,
  loadSavedDailySubmission,
  markSendNameAskAnswered,
  normalizeBlockedBoardName,
  pickAvailableDefaultBoardName,
  removeBlockedBoardName,
  saveBetCheckAnswer,
  saveGame,
  saveGuessLastSignedIn,
  saveLastPlayerName,
  saveLeftFailedGroup,
  saveOwnBoardEntryId,
  saveSavedDailySubmission,
  buildDailySubmissionFingerprint,
  withSavedGroupBoardEntry,
  type Phase,
  type RefusedBoardName,
  type SavedGame,
  type SavedGroupBoardEntry,
} from "@/lib/guess/storage";
import {
  defaultReturnForecastConfig,
  evaluateReturnForecast,
  fetchReturnForecast,
  flushPendingReturnForecastSelection,
  loadPendingReturnForecastSelection,
  markLocalReturnGradeShown,
  readFirstSessionSelections,
  recordReturnForecastPlayActivity,
  recordReturnForecastSelection,
  resolveLocalReturnStage,
  saveFirstSessionAskAccepted,
  saveFirstSessionSelfForecast,
  updateFirstSessionReturnPct,
  type LocalReturnResolution,
  type ReturnAskKind,
  type ReturnForecastResponse,
  type ReturnForecastStage,
  type ReturnSelfForecast,
} from "@/lib/guess/returnForecast";
import type { GamePack, PackCard, PlayerEntry, RoastLine } from "@/lib/guess/types";
import { winChances } from "@/lib/guess/winChance";
import { checkAndRecordFunnelReturn, recordFunnelStep } from "@/lib/funnelCount";

import {
  BACK_TOMORROW_CHECKLIST_COPY,
  SHOW_WEBSITE_DAILY_EMAIL_REMINDER,
  loadChecklistDone,
  saveChecklistDone,
  type ChecklistDoneState,
  type ReminderEmailStatus,
} from "./BackTomorrowChecklist";
import {
  type BoardErrorState,
  describeGroupBoardError,
  describePublicBoardError,
  type PublicBoardErrorState,
  toInitialBoardError,
} from "./BoardErrors";
import type {
  AdminHideTarget,
  BoardAdminModerationProps,
  BoardBlockProps,
  BoardReportProps,
  BoardReportTarget,
} from "./BoardModeration";
import { cardMarkOutcome } from "./CardProgressMarks";
import { type BoardRow, DOTS, HOUSE_DOT } from "./DailyBoard";
import type { PureLuckPose } from "./PureLuckFace";
import type { StepRow } from "./StepTable";
import { useIsDesktopGuess } from "./useIsDesktopGuess";

const useIsomorphicLayoutEffect = typeof window !== "undefined" ? useLayoutEffect : useEffect;

function normalizePackVersion(value?: string | null): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function packVersionsConflict(expected: string | null, actual: string | null): boolean {
  return Boolean(expected && actual && expected !== actual);
}

function boardEntryDisagrees(
  pack: GamePack,
  row: GroupBoardEntry,
  expectedAnswers: number[],
  expectedScore: number,
  expectedStepPoints?: number[],
): boolean {
  if (
    !Array.isArray(row.answers) ||
    row.answers.length !== pack.cards.length ||
    row.answers.some((val, idx) => val !== expectedAnswers[idx])
  ) {
    return true;
  }
  if (typeof row.points === "number" && Number.isFinite(row.points) && row.points !== expectedScore) {
    return true;
  }
  if (Array.isArray(expectedStepPoints)) {
    if (
      !Array.isArray(row.step_points) ||
      row.step_points.length !== pack.steps.length ||
      row.step_points.some(
        (val, idx) => typeof val !== "number" || !Number.isFinite(val) || val !== expectedStepPoints[idx],
      )
    ) {
      return true;
    }
  }
  return false;
}

export const MAX_HERE = 6;

interface Game {
  phase: Phase;
  index: number;
  turn: number;
  here: PlayerEntry[];
  link: PlayerEntry[];
}

const FRESH: Game = { phase: "home", index: 0, turn: 0, here: [], link: [] };

function replaceGroupShareAddress(group: string, day: string, includeDay: boolean): void {
  if (typeof window === "undefined") return;
  const { pathname, search, hash } = new URL(buildOutgoingShareUrl({
    path: "/guess",
    surface: "game",
    contentType: "game",
    itemId: day,
    params: includeDay ? { group, day } : { group },
    hash: window.location.hash,
  }));
  window.history.replaceState(null, "", `${pathname}${search}${hash}`);
}

/** Two taps closer together than this are one double tap. */
const DOUBLE_TAP_MS = 500;

/** What the page hands the game. */
export interface DailyGameProps {
  pack: GamePack;
  packVersion?: string | null;
  onPackChangedRestart?: () => void;
  initialGroupCode?: string | null;
  isLegacyPack?: boolean;
  isToday?: boolean;
  autoStartFromDoor?: boolean;
  /** Ad visitors open on card 1 and are told there is no betting, with no bet check (#15273). */
  startedFromAd?: boolean;
  /** This visitor's own answer to card 1, given by the side of the ad they tapped (#15273). */
  adPick?: number | null;
  /** A friend sent this visitor an ad's own question, answered before the day's cards (#15273). */
  startedFromFriend?: boolean;
  /** The answer to card 1 that a friend sent with it. This visitor opens on that card (#15273). */
  friendPick?: number | null;
  /** Their own answer to one of cards 2 to 5, given from a friend's link before the game (#15273). */
  keptAnswer?: FriendQuestion | null;
  initialGroupError?: string | null;
  earlierDayNotice?: string | null;
  expiredDayNotice?: string | null;
  betCheckYesPct?: number | null;
  examples?: readonly GuessFirstScreenExample[] | null;
  showDailyEmailReminder?: boolean;
}

const NO_BOTS: BotGame[] = [];
const NO_NAMES: string[] = [];

export function useDailyGame({
  pack,
  packVersion = null,
  onPackChangedRestart,
  initialGroupCode = null,
  isLegacyPack = false,
  isToday = true,
  autoStartFromDoor = false,
  startedFromAd = false,
  adPick = null,
  startedFromFriend = false,
  friendPick = null,
  keptAnswer = null,
  initialGroupError = null,
  earlierDayNotice = null,
  expiredDayNotice = null,
  betCheckYesPct = null,
  examples,
  showDailyEmailReminder = SHOW_WEBSITE_DAILY_EMAIL_REMINDER,
}: DailyGameProps) {
  const fromFriend = startedFromFriend || friendPick !== null || keptAnswer !== null;
  const isDesktop = useIsDesktopGuess();
  const boardVisibilityNotice = isLegacyPack
    ? null
    : typedNamesVisibilitySentence(typedNamesNoticeScope(pack.id, isToday));
  const [hydrated, setHydrated] = useState(!autoStartFromDoor);
  const autoStartedRef = useRef(false);
  const [game, setGame] = useState<Game>(FRESH);
  const [saved, setSaved] = useState<SavedGame | null>(null);
  const [linkNote, setLinkNote] = useState<"" | "other-edition" | "unreadable">("");
  const [names, setNames] = useState<string[]>([]);
  const [nameDraft, setNameDraft] = useState("");
  const [draftState, setDraftState] = useState<{ at: string; value: number | null }>({ at: "", value: null });
  const [canShare, setCanShare] = useState(false);
  const [groupCode, setGroupCode] = useState<string | null>(initialGroupCode);
  const [suppressAutoSubmitAfterExit, setSuppressAutoSubmitAfterExit] = useState(false);
  const suppressAutoSubmitAfterExitRef = useRef(false);
  suppressAutoSubmitAfterExitRef.current = suppressAutoSubmitAfterExit;
  const [joinedGroups, setJoinedGroups] = useState<string[]>([]);
  const [groupEntries, setGroupEntries] = useState<Record<string, SavedGroupBoardEntry>>({});
  const [pendingJoinBoard, setPendingJoinBoard] = useState<boolean>(false);
  const pendingJoinBoardRef = useRef<boolean>(false);
  pendingJoinBoardRef.current = pendingJoinBoard;
  const [storedEntries, setStoredEntries] = useState<PlayerEntry[]>([]);
  const storedServerRowsRef = useRef<
    Map<number, { points: number; stepPoints: number[] | null; packVersion: string | null }>
  >(new Map());
  const lastLoadedGroupBoardRef = useRef<{
    groupCode: string;
    entries: GroupBoardEntry[];
    packVersion: string | null;
  } | null>(null);
  const [savedEntryIds, setSavedEntryIds] = useState<Record<string, number>>({});
  const [boardLoading, setBoardLoading] = useState<boolean>(Boolean(initialGroupCode && !isLegacyPack));
  const [boardError, setBoardError] = useState<BoardErrorState | null>(() => toInitialBoardError(initialGroupError));
  const [saveStatus, setSaveStatus] = useState<"idle" | "saving" | "saved" | "conflict" | "pack_changed" | "error">("idle");
  const saveStatusRef = useRef(saveStatus);
  saveStatusRef.current = saveStatus;
  const [packChanged, setPackChanged] = useState(false);
  const packChangedRef = useRef(false);
  const [restoreVersionMismatch, setRestoreVersionMismatch] = useState(false);
  const restoreVersionMismatchRef = useRef(false);
  const playedPackVersionRef = useRef<string | null>(normalizePackVersion(packVersion));
  const submitGenRef = useRef(0);
  const renameReqGenRef = useRef(0);
  const inFlightRenameOwnerRef = useRef<string | null>(null);
  const boardReqGenRef = useRef(0);
  const localInteractionGenRef = useRef(0);
  useEffect(() => () => {
    submitGenRef.current += 1;
    renameReqGenRef.current += 1;
    boardReqGenRef.current += 1;
    localInteractionGenRef.current += 1;
  }, []);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [conflictName, setConflictName] = useState("");
  const [conflictOldName, setConflictOldName] = useState("");
  const [refusedBoardName, setRefusedBoardName] = useState<RefusedBoardName | null>(null);
  const refusedBoardNameRef = useRef<RefusedBoardName | null>(null);
  refusedBoardNameRef.current = refusedBoardName;
  const ownerRefusedBoardNameRef = useRef<Record<string, RefusedBoardName>>({});
  const ownerLocalGameSnapshotRef = useRef<
    Record<string, { here: PlayerEntry[]; refusedBoardName: RefusedBoardName | null; groupCode: string | null }>
  >({});
  const hydratedAuthUserKeyRef = useRef<string | null>(null);
  const [boardNameDraft, setBoardNameDraft] = useState("");
  const [boardNickname, setBoardNickname] = useState<string | null>(null);
  const [boardEntryId, setBoardEntryId] = useState<number | null>(null);
  const [accountPublicEntryId, setAccountPublicEntryId] = useState<number | null>(null);
  const accountPublicEntryIdRef = useRef<number | null>(null);
  accountPublicEntryIdRef.current = accountPublicEntryId;
  const [boardEntryKey, setBoardEntryKey] = useState<string | null>(null);
  const [linkSenderName, setLinkSenderName] = useState<string | null>(null);
  const linkSenderNameRef = useRef<string | null>(null);
  linkSenderNameRef.current = linkSenderName;
  const [linkSenderEntryId, setLinkSenderEntryId] = useState<number | null>(null);
  const linkSenderEntryIdRef = useRef<number | null>(null);
  linkSenderEntryIdRef.current = linkSenderEntryId;
  const [renameBusy, setRenameBusy] = useState(false);
  const [renameError, setRenameError] = useState<string | null>(null);
  const [sendNameAsked, setSendNameAsked] = useState(false);
  const [sendNamePromptOpen, setSendNamePromptOpen] = useState(false);
  const [sendNameDraft, setSendNameDraft] = useState("");
  const [sendNameError, setSendNameError] = useState<string | null>(null);
  const [sendNameBusyHint, setSendNameBusyHint] = useState(false);
  useEffect(() => {
    if (!renameBusy || !sendNamePromptOpen) setSendNameBusyHint(false);
  }, [renameBusy, sendNamePromptOpen]);
  const [publicBoard, setPublicBoard] = useState<PublicBoardResponse | null>(null);
  const publicBoardContextRef = useRef<{
    day: string;
    authUid: string | null;
    resultOwnerUid: string | null;
    entryId: number | null;
  } | null>(null);
  const [publicBoardLoading, setPublicBoardLoading] = useState(false);
  const [publicBoardError, setPublicBoardError] = useState<PublicBoardErrorState | null>(null);
  const [publicPage, setPublicPage] = useState(1);
  const [publicRefreshTick, setPublicRefreshTick] = useState(0);
  const [showStartBoard, setShowStartBoard] = useState(false);

  const [inviteSenderFromUrl, setInviteSenderFromUrl] = useState<string | null>(null);
  const [adminToken, setAdminToken] = useState<string | null>(null);
  const [hiddenEntries, setHiddenEntries] = useState<AdminHiddenEntry[]>([]);
  const [pendingHide, setPendingHide] = useState<AdminHideTarget | null>(null);
  const [hideBusy, setHideBusy] = useState(false);
  const [unhideBusyId, setUnhideBusyId] = useState<number | null>(null);
  const [moderationError, setModerationError] = useState<string | null>(null);
  const [reportedEntryIds, setReportedEntryIds] = useState<number[]>([]);
  const [ownBoardEntryIds, setOwnBoardEntryIds] = useState<number[]>(() =>
    isLegacyPack ? [] : loadOwnBoardEntryIds(pack.id),
  );
  const [pendingReport, setPendingReport] = useState<BoardReportTarget | null>(null);
  const [reportConfirmedBoard, setReportConfirmedBoard] = useState<"group" | "public" | null>(null);
  const [reportBusy, setReportBusy] = useState(false);
  const [reportError, setReportError] = useState<string | null>(null);
  const [blockedNames, setBlockedNames] = useState<string[]>(() =>
    isLegacyPack ? [] : loadBlockedBoardNames(),
  );
  const blockedNameKeySet = useMemo(
    () => new Set(blockedNames.map((n) => normalizeBlockedBoardName(n)).filter(Boolean)),
    [blockedNames],
  );
  const [cardVotes, setCardVotes] = useState<Record<string, CardRatingVote>>({});
  const [cardDownReasons, setCardDownReasons] = useState<Record<string, CardDownReason>>({});
  const [dismissedDownCards, setDismissedDownCards] = useState<Record<string, boolean>>({});
  const [returnConfig, setReturnConfig] = useState<ReturnForecastResponse>(() => defaultReturnForecastConfig(pack.id));
  const [localReturnState, setLocalReturnState] = useState<LocalReturnResolution>({
    stage: "first_session",
    line: null,
  });
  const [returnSelfForecast, setReturnSelfForecast] = useState<ReturnSelfForecast | null>(null);
  const [returnAsksAccepted, setReturnAsksAccepted] = useState<ReturnAskKind[]>([]);
  const [checklistDoneState, setChecklistDoneState] = useState<ChecklistDoneState>({});
  const [manualChallengeLink, setManualChallengeLink] = useState<string | undefined>();
  const [checklistLinkCopied, setChecklistLinkCopied] = useState(false);
  const [reminderStatus, setReminderStatus] = useState<ReminderEmailStatus>("unknown");
  const [reminderError, setReminderError] = useState<string | null>(null);
  const pendingRemindOptInRef = useRef(false);
  const reminderBusyRef = useRef(false);
  const [settledOnHomeThisVisit, setSettledOnHomeThisVisit] = useState(false);
  const resolvedPackRef = useRef<string | null>(null);
  const returnActivityRef = useRef<Set<string>>(new Set());
  // When the card in front of the current player was shown, to time the decision.
  const shownAt = useRef<{ at: string; time: number }>({ at: "", time: 0 });
  // Seconds a card was in front of the player before they looked at their score and came back.
  const beforeLook = useRef<{ at: string; seconds: number }>({ at: "", seconds: 0 });
  const oneTapAnsweredAt = useRef(0);
  const savedKeysRef = useRef<Set<string>>(new Set());
  const boardRecoveryGenRef = useRef(0);
  const autoSubmittedRef = useRef<string | null>(null);
  const resultsBoardTrackedRef = useRef(false);
  const justFinishedRef = useRef(false);
  const resultAnnouncedRef = useRef(false);
  const groupCodeRef = useRef<string | null>(initialGroupCode);
  groupCodeRef.current = groupCode;
  const joinedGroupsRef = useRef<string[]>([]);
  joinedGroupsRef.current = joinedGroups;
  const groupEntriesRef = useRef<Record<string, SavedGroupBoardEntry>>({});
  groupEntriesRef.current = groupEntries;
  const isTodayRef = useRef(isToday);
  isTodayRef.current = isToday;

  const rememberOwnEntryIds = useCallback(
    (ids: Array<number | null | undefined>) => {
      const valid = ids.filter((id): id is number => typeof id === "number" && Number.isInteger(id) && id > 0);
      if (valid.length === 0) return;
      if (!isLegacyPack) {
        for (const id of valid) {
          saveOwnBoardEntryId(pack.id, id);
        }
      }
      setOwnBoardEntryIds((prev) => {
        let changed = false;
        const next = [...prev];
        for (const id of valid) {
          if (!next.includes(id)) {
            next.push(id);
            changed = true;
          }
        }
        return changed ? next : prev;
      });
    },
    [isLegacyPack, pack.id],
  );
  const rememberOwnEntryIdsRef = useRef(rememberOwnEntryIds);
  rememberOwnEntryIdsRef.current = rememberOwnEntryIds;

  const dayLabel = useMemo(() => formatDayLabel(pack.id), [pack.id]);
  const dayPossessive = isToday ? "today's" : `${dayLabel}'s`;
  const cleanDraftName = useCallback(
    (raw: string) => (isLegacyPack ? cleanName(raw) : cleanDailyNickname(raw)),
    [isLegacyPack],
  );
  const total = pack.cards.length;
  const coin = useMemo(() => coinEntry(pack), [pack]);
  const [dailyCheckIn, setDailyCheckIn] = useState<DailyCheckInSpec>(() => dailyQuestionForPack(pack.id));
  const [checkInState, setCheckInState] = useState<DailyCheckInState>({ status: "open" });
  const [notifyChannelState, setNotifyChannelState] = useState<NotifyChannelState>({ status: "open" });
  const auth = useOptionalAuthContext();
  const latestAuthRef = useRef(auth);
  latestAuthRef.current = auth;
  const authUserKey = auth?.isAuthenticated ? (auth.user?.uid || "signed-in") : null;
  const [rememberedSignedIn, setRememberedSignedIn] = useState<boolean>(false);
  useIsomorphicLayoutEffect(() => {
    setRememberedSignedIn(loadGuessLastSignedIn());
  }, []);
  useEffect(() => {
    if (!auth || !auth.isAuthAvailable || auth.isLoading) return;
    const signedIn = Boolean(auth.isAuthenticated);
    saveGuessLastSignedIn(signedIn);
    setRememberedSignedIn(signedIn);
  }, [auth, auth?.isAuthAvailable, auth?.isLoading, auth?.isAuthenticated]);
  const [hydratedFromAccount, setHydratedFromAccount] = useState(false);
  const hydratedFromAccountRef = useRef(false);
  hydratedFromAccountRef.current = hydratedFromAccount;
  const [resultOwnerUid, setResultOwnerUid] = useState<string | null>(null);
  const resultOwnerUidRef = useRef<string | null>(null);
  const ownerGroupEntriesRef = useRef<Record<string, Record<string, SavedGroupBoardEntry>>>({});
  const inFlightSaveOwnerRef = useRef<string | null>(null);
  const [accountSyncError, setAccountSyncError] = useState<string | null>(null);
  const [accountHydrateTick, setAccountHydrateTick] = useState(0);
  const rememberOwnedGroupReceipt = useCallback(
    (ownerUid: string, code: string, entry: SavedGroupBoardEntry) => {
      if (!ownerUid || !code || ownerUid === "__proto__" || ownerUid === "constructor" || ownerUid === "prototype") return;
      const prevMap = new Map(Object.entries(ownerGroupEntriesRef.current));
      const prevBucket = prevMap.get(ownerUid) ?? {};
      prevMap.set(ownerUid, withSavedGroupBoardEntry(prevBucket, code, { ...entry, ownerUid }));
      ownerGroupEntriesRef.current = Object.fromEntries(prevMap);
    },
    [],
  );
  const [accountHydrateDone, setAccountHydrateDone] = useState(false);
  const [accountStreak, setAccountStreak] = useState<number>(0);
  const [myStats, setMyStats] = useState<GuessUserStatsResponse | null>(null);
  const [myStatsLoading, setMyStatsLoading] = useState(false);
  const [myStatsError, setMyStatsError] = useState<string | null>(null);
  const myStatsReqRef = useRef(0);
  const skillProfile = useGuessSkillProfile({
    excludeDay: isLegacyPack ? null : pack.id,
  });
  // Theirs alone, so not when the phone is passed around, and only while there are cards to play.
  const myChances = usePlayChances(
    isLegacyPack || game.here.length > 1 || game.phase === "results" ? null : askAboutDay(pack.id),
  );
  const refreshAccountStreak = useCallback(async () => {
    if (!auth?.isAuthenticated || !authUserKey) return;
    try {
      const current = await fetchMyGuessGames(pack.id, { includeAnswers: false, getToken: auth.getToken });
      const latest = latestAuthRef.current;
      if (current && latest?.isAuthenticated && (latest.user?.uid || "signed-in") === authUserKey) {
        setAccountStreak(current.daily_streak ?? 0);
      }
    } catch {
      // The game is already saved. Keep the last confirmed streak if this read fails.
    }
  }, [auth, authUserKey, pack.id]);
  const refreshMyStats = useCallback(async () => {
    if (isLegacyPack || !auth?.isAuthenticated || !authUserKey) return;
    const reqId = ++myStatsReqRef.current;
    const targetUser = authUserKey;
    setMyStatsLoading(true);
    setMyStatsError(null);
    try {
      const token = await auth.getToken();
      const latest = latestAuthRef.current;
      if (!token || reqId !== myStatsReqRef.current || !latest?.isAuthenticated || (latest.user?.uid || "signed-in") !== targetUser) {
        return;
      }
      const res = await fetchMyGuessStats(token);
      const after = latestAuthRef.current;
      if (reqId !== myStatsReqRef.current || !after?.isAuthenticated || (after.user?.uid || "signed-in") !== targetUser) {
        return;
      }
      setMyStats(res);
      setMyStatsError(res.available ? null : "Could not load your saved stats right now.");
    } catch {
      const after = latestAuthRef.current;
      if (reqId === myStatsReqRef.current && after?.isAuthenticated && (after.user?.uid || "signed-in") === targetUser) {
        setMyStatsError("Could not load your saved stats right now.");
      }
    } finally {
      if (reqId === myStatsReqRef.current) {
        setMyStatsLoading(false);
      }
    }
  }, [auth, authUserKey, isLegacyPack]);
  const prevSettledAuthUserKeyRef = useRef<string | null | undefined>(undefined);
  const authLoadingForDraftReset = Boolean(auth?.isLoading);
  useEffect(() => {
    if (inFlightRenameOwnerRef.current !== null && inFlightRenameOwnerRef.current !== authUserKey) {
      renameReqGenRef.current += 1;
      inFlightRenameOwnerRef.current = null;
      setRenameBusy(false);
      setRenameError(null);
    }
    if (authLoadingForDraftReset) return;
    if (
      prevSettledAuthUserKeyRef.current !== undefined &&
      prevSettledAuthUserKeyRef.current !== authUserKey
    ) {
      setBoardNameDraft("");
      setSendNameDraft("");
      setSendNameError(null);
      setSendNamePromptOpen(false);
      setRenameError(null);
    }
    prevSettledAuthUserKeyRef.current = authUserKey;
  }, [authUserKey, authLoadingForDraftReset]);
  const [dailyAccountSyncPending, setDailyAccountSyncPending] = useState(false);
  const [returnForecastSyncPending, setReturnForecastSyncPending] = useState(false);
  const syncedDailyKeyRef = useRef<string | null>(null);
  const confirmedPrimaryGroupSubmissionRef = useRef<{
    day: string;
    ownerUid: string | null;
    groupCode: string;
    entryId: number;
    nickname: string;
    answers: number[];
    stepTimes: number[];
    packVersion: string | null;
  } | null>(null);
  const replayedGroupLinkKeysRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    confirmedPrimaryGroupSubmissionRef.current = null;
    replayedGroupLinkKeysRef.current.clear();
  }, [pack.id, authUserKey]);

  const recordConfirmedPrimaryGroupSubmission = useCallback(
    (entry: {
      ownerUid: string | null;
      groupCode: string;
      entryId: number | null;
      nickname: string;
      answers: number[];
      stepTimes: number[];
      packVersion: string | null;
    }) => {
      if (!entry.entryId || !Number.isInteger(entry.entryId) || entry.entryId <= 0) return;
      const cleanGroup = entry.groupCode.trim();
      if (!cleanGroup) return;
      const prev = confirmedPrimaryGroupSubmissionRef.current;
      // Preserve the first confirmed submission for this day + owner so a later second group never overwrites it.
      if (!prev || prev.day !== pack.id || prev.ownerUid !== entry.ownerUid) {
        confirmedPrimaryGroupSubmissionRef.current = {
          day: pack.id,
          ownerUid: entry.ownerUid,
          groupCode: cleanGroup,
          entryId: entry.entryId,
          nickname: entry.nickname,
          answers: entry.answers,
          stepTimes: entry.stepTimes,
          packVersion: entry.packVersion,
        };
      }
      if (entry.ownerUid) {
        attachConfirmedGroupToPendingDailySave(entry.ownerUid, pack.id, entry.entryId, cleanGroup);
        savePendingDailyGroupLink(entry.ownerUid, {
          day: pack.id,
          groupCode: cleanGroup,
          entryId: entry.entryId,
          nickname: entry.nickname,
          answers: entry.answers,
          stepTimes: entry.stepTimes,
          packVersion: entry.packVersion,
        });
      }
    },
    [pack.id],
  );

  const replayConfirmedGroupLinkAfterAccountWrite = useCallback(
    async (targetUid: string, savedGame: SyncedGuessGame | null | undefined) => {
      if (!targetUid || !savedGame) return;
      if (hasCompleteDailyGroupLink(savedGame)) {
        clearPendingDailyGroupLink(targetUid, pack.id);
        return;
      }
      const memSub = confirmedPrimaryGroupSubmissionRef.current;
      const persistedSub = loadPendingDailyGroupLink(targetUid, pack.id);
      const sub =
        memSub && memSub.day === pack.id && (memSub.ownerUid === null || memSub.ownerUid === targetUid)
          ? memSub
          : persistedSub;
      if (!sub || sub.day !== pack.id) return;
      const live = latestAuthRef.current;
      if (!live?.isAuthenticated) return;
      if ((live.user?.uid || "signed-in") !== targetUid) return;
      if (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== targetUid) return;
      const replayKey = `${targetUid}:${sub.day}:${sub.groupCode}:${sub.entryId}`;
      if (replayedGroupLinkKeysRef.current.has(replayKey)) return;
      replayedGroupLinkKeysRef.current.add(replayKey);
      const getGuardedToken = async (): Promise<string | null> => {
        const before = latestAuthRef.current;
        if (!before?.isAuthenticated) return null;
        if ((before.user?.uid || "signed-in") !== targetUid) return null;
        if (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== targetUid) return null;
        const tok = await before.getToken().catch(() => null);
        const after = latestAuthRef.current;
        if (!after?.isAuthenticated) return null;
        if ((after.user?.uid || "signed-in") !== targetUid) return null;
        if (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== targetUid) return null;
        const trimmed = typeof tok === "string" ? tok.trim() : "";
        return trimmed || null;
      };
      try {
        await submitGroupEntry(
          sub.groupCode,
          {
            day: sub.day,
            nickname: sub.nickname,
            answers: sub.answers,
            step_times: sub.stepTimes,
            ...(sub.packVersion ? { pack_version: sub.packVersion } : {}),
          },
          { getToken: getGuardedToken },
        );
        const verified = await fetchMyGuessGames(pack.id, {
          includeAnswers: false,
          getToken: getGuardedToken,
        });
        if (hasCompleteDailyGroupLink(verified?.daily_game)) {
          clearPendingDailyGroupLink(targetUid, pack.id);
        }
      } catch {
        // Keep persisted pending link so the next online event or reload retries.
      } finally {
        replayedGroupLinkKeysRef.current.delete(replayKey);
      }
    },
    [pack.id],
  );
  const gameRef = useRef(game);
  gameRef.current = game;
  const boardEntryIdRef = useRef(boardEntryId);
  boardEntryIdRef.current = boardEntryId;
  const boardEntryKeyRef = useRef(boardEntryKey);
  boardEntryKeyRef.current = boardEntryKey;
  const boardNicknameRef = useRef(boardNickname);
  boardNicknameRef.current = boardNickname;
  const initialGroupCodeRef = useRef(initialGroupCode);
  initialGroupCodeRef.current = initialGroupCode;
  const [betCheckStage, setBetCheckStage] = useState<"hidden" | "ask">("hidden");
  const [betCheckAnswer, setBetCheckAnswer] = useState<"yes" | "no" | null>(null);
  const betCheckUp = betCheckStage === "ask" && game.phase === "play" && game.index === 0;
  // This game was started from an ad. It stays an ad visitor's game when it is reopened another way.
  const [adGame, setAdGame] = useState(false);
  useEffect(() => {
    if (adGame) resumeVersions();
  }, [adGame]);
  // The same for a game started from one question a friend sent. It is never counted as a paid visit.
  const [friendGame, setFriendGame] = useState(false);
  // Answers they gave to a friend's card before the game got to it. The game uses each one there.
  // They belong to this player, so the next one on this phone starts with none.
  const [kept, setKept] = useState<FriendQuestion[]>(() => {
    const stored = loadFriendAnswers(pack);
    // A browser that refuses storage still has the one just given.
    const given = keptAnswer ?? (adPick !== null ? { index: 0, pick: adPick } : null);
    return given && !stored.some((k) => k.index === given.index) ? [...stored, given] : stored;
  });
  // Card 1 was answered in the ad, so the first answer given on the page is card 2's.
  const [pickedInAd, setPickedInAd] = useState(false);
  const [boardGraphsOpen, setBoardGraphsOpen] = useState(false);

  useEffect(() => {
    setBoardGraphsOpen(false);
  }, [game.index]);

  const handleBetCheck = useCallback((answer: "yes" | "no") => {
    saveBetCheckAnswer(answer);
    setBetCheckAnswer(answer);
    setBetCheckStage("hidden");
    recordFunnelStep("G", answer === "yes" ? "bet_check_yes" : "bet_check_no", { flushImmediately: true });
  }, []);

  useEffect(() => {
    const resolved = dailyQuestionForPack(pack.id);
    setDailyCheckIn(resolved);
    setCheckInState(loadDailyCheckInState(pack.id, resolved));
    setNotifyChannelState(loadNotifyChannelState());
  }, [pack.id]);

  useEffect(() => {
    if (isLegacyPack || !isToday) return;
    let cancelled = false;
    const localSel = readFirstSessionSelections(pack.id);
    setReturnSelfForecast(localSel.selfForecast);
    setReturnAsksAccepted(localSel.asksAccepted);
    setReturnForecastSyncPending(Boolean(loadPendingReturnForecastSelection(pack.id)));
    setChecklistDoneState(loadChecklistDone(pack.id));
    if (auth?.isAuthenticated) {
      void flushPendingReturnForecastSelection(pack.id, {
        isAuthenticated: true,
        getToken: auth.getToken,
      }).then((res) => {
        if (!cancelled) setReturnForecastSyncPending(res.pending);
      });
    }
    void fetchReturnForecast(pack.id).then((cfg) => {
      if (cancelled) return;
      setReturnConfig(cfg);
      if (cfg.self_forecast) setReturnSelfForecast(cfg.self_forecast);
      if (Array.isArray(cfg.asks_accepted) && cfg.asks_accepted.length > 0) {
        setReturnAsksAccepted((prev) => {
          const merged = [...prev];
          for (const ask of cfg.asks_accepted ?? []) {
            if (!merged.includes(ask)) merged.push(ask);
          }
          return merged;
        });
      }
    });
    return () => {
      cancelled = true;
    };
  }, [pack.id, isToday, isLegacyPack, auth?.isAuthenticated, auth?.getToken]);

  useEffect(() => {
    recordFunnelStep("G", "arrived");
    checkAndRecordFunnelReturn("G");
  }, [pack.id]);

  const saveInFlightRef = useRef(false);
  const [browserSaved, setBrowserSaved] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [inlineLeaderboardOpen, setInlineLeaderboardOpen] = useState(false);
  const everyoneTodayRef = useRef<HTMLDivElement | null>(null);

  const doneCardsCount = game.here[0]?.guesses.filter((g) => g !== null).length ?? 0;
  const liveReturnForecast = useMemo(
    () =>
      evaluateReturnForecast(returnConfig, {
        easy_finished: doneCardsCount >= pack.perRound || game.phase === "round" || game.phase === "results",
        all_finished: game.phase === "results" || doneCardsCount >= total,
        self_forecast: returnSelfForecast,
        asks_accepted: returnAsksAccepted,
      }),
    [returnConfig, doneCardsCount, pack.perRound, game.phase, total, returnSelfForecast, returnAsksAccepted],
  );

  useEffect(() => {
    if (isLegacyPack || !isToday) return;
    if (resolvedPackRef.current !== pack.id) {
      resolvedPackRef.current = pack.id;
      setSettledOnHomeThisVisit(false);
      setLocalReturnState(resolveLocalReturnStage(pack.id, liveReturnForecast.pct));
    } else if (localReturnState.stage === "first_session") {
      updateFirstSessionReturnPct(pack.id, liveReturnForecast.pct);
    }
  }, [isLegacyPack, isToday, pack.id, liveReturnForecast.pct, localReturnState.stage]);

  const effectiveReturnStage: ReturnForecastStage =
    !isToday
      ? "done"
      : returnConfig.mode === "account" && returnConfig.stage === "first_return"
        ? "first_return"
        : localReturnState.stage === "done"
          ? "done"
          : returnConfig.mode === "account"
            ? (returnConfig.stage ?? "first_session")
            : localReturnState.stage;

  useEffect(() => {
    if (isLegacyPack || !isToday) return;
    if (effectiveReturnStage !== "first_session") return;
    const stages: Array<"started" | "easy_finished" | "all_finished"> = [];
    if (doneCardsCount >= 1) stages.push("started");
    if (doneCardsCount >= pack.perRound || game.phase === "round" || game.phase === "results") stages.push("easy_finished");
    if (game.phase === "results" || doneCardsCount >= total) stages.push("all_finished");
    for (const stage of stages) {
      const key = `${pack.id}:${stage}`;
      if (!returnActivityRef.current.has(key)) {
        returnActivityRef.current.add(key);
        void recordReturnForecastPlayActivity(pack.id, stage);
      }
    }
  }, [
    isLegacyPack,
    isToday,
    pack.id,
    pack.perRound,
    total,
    doneCardsCount,
    game.phase,
    returnConfig.mode,
    returnConfig.stage,
    effectiveReturnStage,
  ]);

  const returnSettlementLine =
    effectiveReturnStage !== "first_return"
      ? null
      : returnConfig.mode === "account"
        ? (returnConfig.yesterday?.line ?? null)
        : localReturnState.line;

  const showingReturnLine =
    hydrated &&
    Boolean(returnSettlementLine) &&
    !isLegacyPack &&
    (game.phase === "home" || (game.phase === "results" && !settledOnHomeThisVisit));
  useEffect(() => {
    if (!showingReturnLine) return;
    const acknowledge = () => {
      if (document.visibilityState === "hidden") return;
      markLocalReturnGradeShown(pack.id);
      const key = `${pack.id}:grade_shown`;
      if (returnConfig.mode === "account" && !returnActivityRef.current.has(key)) {
        returnActivityRef.current.add(key);
        void recordReturnForecastPlayActivity(pack.id, "grade_shown");
      }
    };
    acknowledge();
    document.addEventListener("visibilitychange", acknowledge);
    return () => document.removeEventListener("visibilitychange", acknowledge);
  }, [showingReturnLine, pack.id, returnConfig.mode]);

  const chooseReturnSelfForecast = useCallback(
    (choice: ReturnSelfForecast) => {
      if (isLegacyPack || effectiveReturnStage !== "first_session") return;
      setReturnSelfForecast(choice);
      saveFirstSessionSelfForecast(pack.id, choice);
      void recordReturnForecastSelection(
        pack.id,
        { self_forecast: choice },
        { isAuthenticated: Boolean(auth?.isAuthenticated), getToken: auth?.getToken },
      ).then((res) => {
        if (res.mode === "account") {
          setReturnForecastSyncPending(!res.ok);
        }
      });
    },
    [isLegacyPack, effectiveReturnStage, pack.id, auth],
  );

  const retryReturnForecastSync = useCallback(() => {
    if (isLegacyPack) return;
    void flushPendingReturnForecastSelection(pack.id, {
      isAuthenticated: Boolean(auth?.isAuthenticated),
      getToken: auth?.getToken,
    }).then((res) => {
      setReturnForecastSyncPending(res.pending);
    });
  }, [isLegacyPack, pack.id, auth]);

  const acceptReturnAsk = useCallback(
    (ask: ReturnAskKind) => {
      if (isLegacyPack || effectiveReturnStage !== "first_session") return;
      setReturnAsksAccepted((prev) => (prev.includes(ask) ? prev : [...prev, ask]));
      saveFirstSessionAskAccepted(pack.id, ask);
      void recordReturnForecastSelection(pack.id, { ask_accepted: ask });
    },
    [isLegacyPack, effectiveReturnStage, pack.id],
  );

  const answerNotifyChannel = useCallback(
    (answerValue: "app_notification" | "email" | "dont") => {
      if (isComeBackAskHiddenForPack(notifyChannelState, pack.id)) return;
      const effectiveAnswer = effectiveComeBackAskAnswer(notifyChannelState, pack.id);
      if (
        effectiveAnswer !== null &&
        notifyChannelState.status === "answered" &&
        effectiveAnswer === answerValue &&
        notifyChannelState.day === pack.id
      ) {
        return;
      }
      const alreadyCountedApp =
        notifyChannelState.status === "answered" &&
        (Boolean(notifyChannelState.appCounted) || notifyChannelState.answer === "app_notification");
      const nextState = {
        status: "answered" as const,
        answer: answerValue,
        day: pack.id,
        ...(alreadyCountedApp || answerValue === "app_notification" ? { appCounted: true } : {}),
      };
      setNotifyChannelState(nextState);
      saveNotifyChannelState(nextState);
      if (answerValue === "app_notification" && alreadyCountedApp) {
        return;
      }
      if (answerValue !== "dont" && effectiveAnswer === answerValue) {
        return;
      }
      const tellStep =
        answerValue === "app_notification"
          ? "tell_app"
          : answerValue === "email"
            ? "tell_email"
            : "tell_none";
      recordFunnelStep("G", tellStep, { flushImmediately: true });
      trackGuessDailyPrompt({
        guess_day: pack.id,
        prompt_topic: NOTIFY_CHANNEL_SPEC.topic,
        prompt_answer: answerValue,
        has_group: Boolean(groupCode),
        is_legacy_pack: isLegacyPack,
      });
    },
    [notifyChannelState, pack.id, groupCode, isLegacyPack],
  );

  const answerDailyCheckIn = useCallback(
    (answerValue: string) => {
      if (checkInState.status !== "open") return;
      const nextState: DailyCheckInState = { status: "answered", answer: answerValue };
      setCheckInState(nextState);
      saveDailyCheckInState(pack.id, dailyCheckIn, nextState);
      trackGuessDailyPrompt({
        guess_day: pack.id,
        prompt_topic: dailyCheckIn.topic,
        prompt_answer: answerValue,
        has_group: Boolean(groupCode),
        is_legacy_pack: isLegacyPack,
      });
    },
    [checkInState.status, pack.id, dailyCheckIn, groupCode, isLegacyPack],
  );

  const skipDailyCheckIn = useCallback(() => {
    if (checkInState.status !== "open") return;
    const nextState: DailyCheckInState = { status: "skipped" };
    setCheckInState(nextState);
    saveDailyCheckInState(pack.id, dailyCheckIn, nextState);
  }, [checkInState.status, pack.id, dailyCheckIn]);

  const handleGetAppTap = useCallback(
    (surface: "checklist" | "results_card") => {
      setChecklistDoneState(saveChecklistDone(pack.id, { getApp: true }));
      recordFunnelStep("G", "get_app_tap", { flushImmediately: true });
      trackGuessGetAppTap({
        guess_day: pack.id,
        surface,
        campaign: APP_STORE_CAMPAIGNS.gameGetTheApp,
        has_group: Boolean(groupCode),
        is_legacy_pack: isLegacyPack,
      });
    },
    [pack.id, groupCode, isLegacyPack],
  );

  const markPackChanged = useCallback(
    (_options?: { hideScores?: boolean }) => {
      submitGenRef.current += 1;
      renameReqGenRef.current += 1;
      setRenameBusy(false);
      saveStatusRef.current = "pack_changed";
      setSaveStatus("pack_changed");
      setSaveError(DAILY_PACK_CHANGED_COPY);
      packChangedRef.current = true;
      setPackChanged(true);
      setPendingJoinBoard(false);
      restoreVersionMismatchRef.current = true;
      setRestoreVersionMismatch(true);
      if (!isLegacyPack && gameRef.current.phase !== "home") {
        saveGame({
          packId: pack.id,
          ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
          packChanged: true,
          groupCode: groupCodeRef.current,
          joinedGroups: joinedGroupsRef.current,
          groupEntries: groupEntriesRef.current,
          ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
          ...(resultOwnerUidRef.current ? { resultOwnerUid: resultOwnerUidRef.current } : {}),
          boardNickname: boardNicknameRef.current,
          boardEntryId: boardEntryIdRef.current,
          boardEntryKey: boardEntryKeyRef.current,
          linkSenderName: linkSenderNameRef.current,
          linkSenderEntryId: linkSenderEntryIdRef.current,
          ...gameRef.current,
        });
      }
    },
    [isLegacyPack, pack.id],
  );

  const applyStoredBoardResponse = useCallback(
    (entries: GroupBoardEntry[], respPackVersion?: string | null) => {
      const normalizedVersion = normalizePackVersion(respPackVersion);
      const nextMeta = new Map<
        number,
        { points: number; stepPoints: number[] | null; packVersion: string | null }
      >();
      for (const entry of entries) {
        if (
          typeof entry.entry_id === "number" &&
          entry.entry_id > 0 &&
          typeof entry.points === "number" &&
          Number.isFinite(entry.points)
        ) {
          const stepPoints =
            Array.isArray(entry.step_points) &&
            entry.step_points.length === pack.steps.length &&
            entry.step_points.every((v) => typeof v === "number" && Number.isFinite(v))
              ? entry.step_points.slice()
              : null;
          nextMeta.set(entry.entry_id, { points: entry.points, stepPoints, packVersion: normalizedVersion });
        }
      }
      storedServerRowsRef.current = nextMeta;
      setStoredEntries(entries.map((entry) => groupEntryToPlayerEntry(pack, entry)));
    },
    [pack],
  );

  const storedEntryConflictsWithLocal = useCallback(
    (entry: PlayerEntry, localPlayer: PlayerEntry): boolean => {
      const meta = typeof entry.entryId === "number" && entry.entryId > 0 ? storedServerRowsRef.current.get(entry.entryId) : undefined;
      if (!meta) return Boolean(playedPackVersionRef.current);
      if (packVersionsConflict(playedPackVersionRef.current, meta.packVersion)) return true;
      if (playedPackVersionRef.current && !meta.packVersion) return true;
      if (Boolean(playedPackVersionRef.current || meta.packVersion)) {
        if (meta.points !== totalPoints(pack, localPlayer)) return true;
        if (
          !meta.stepPoints ||
          meta.stepPoints.length !== pack.steps.length ||
          meta.stepPoints.some((val, idx) => val !== stepScore(pack, localPlayer, idx).points)
        ) {
          return true;
        }
      }
      return false;
    },
    [pack],
  );

  const hasGroupBoardDisagreement = useCallback(
    (
      entries: GroupBoardEntry[],
      respVersion: string | null,
      herePlayers: PlayerEntry[],
      codeMeta: SavedGroupBoardEntry | undefined,
      fallbackEntryId: number | null,
    ): boolean => {
      if (packVersionsConflict(playedPackVersionRef.current, respVersion)) {
        return true;
      }
      const checkEntryDisagreement = Boolean(playedPackVersionRef.current || respVersion);
      if (!checkEntryDisagreement || herePlayers.length === 0) return false;
      for (const player of herePlayers) {
        const pComplete =
          player.guesses.length === pack.cards.length &&
          player.guesses.every((g) => typeof g === "number");
        if (!pComplete) continue;
        const isUnnamed = player.name.trim().toLowerCase() === "you";
        const targetEntryId = isUnnamed
          ? (codeMeta?.entryId ?? fallbackEntryId ?? player.entryId ?? null)
          : (player.entryId ?? null);
        if (!targetEntryId) continue;
        const ownRow = entries.find((e) => e.entry_id === targetEntryId);
        if (!ownRow) continue;
        const pAnswers = player.guesses.map((g) => (typeof g === "number" ? g : 0));
        const pScore = totalPoints(pack, player);
        const pStepPoints = pack.steps.map((_, s) => stepScore(pack, player, s).points);
        if (boardEntryDisagrees(pack, ownRow, pAnswers, pScore, pStepPoints)) {
          return true;
        }
      }
      return false;
    },
    [pack],
  );

  const loadBoard = useCallback(
    async (code: string) => {
      if (isLegacyPack) return;
      const reqGen = ++boardReqGenRef.current;
      setBoardLoading(true);
      setBoardError(null);
      try {
        const resp = await fetchGroupBoard(code, pack.id);
        if (reqGen !== boardReqGenRef.current) return;
        const respVersion = normalizePackVersion(resp.pack_version);
        lastLoadedGroupBoardRef.current = {
          groupCode: code,
          entries: resp.entries,
          packVersion: respVersion,
        };
        if (packVersionsConflict(playedPackVersionRef.current, respVersion)) {
          markPackChanged({ hideScores: true });
          return;
        }
        const currentGame = gameRef.current;
        const activeMeta = groupEntriesRef.current[code];
        const currentOwnerUid = latestAuthRef.current?.isAuthenticated
          ? (latestAuthRef.current.user?.uid || "signed-in")
          : null;
        const foreignOrPendingAuthReceipt = Boolean(
          activeMeta?.ownerUid &&
            (activeMeta.ownerUid !== currentOwnerUid ||
              (resultOwnerUidRef.current !== null && activeMeta.ownerUid !== resultOwnerUidRef.current)),
        );
        if (
          !foreignOrPendingAuthReceipt &&
          currentGame.phase === "results" &&
          hasGroupBoardDisagreement(
            resp.entries,
            respVersion,
            currentGame.here,
            activeMeta,
            boardEntryIdRef.current,
          )
        ) {
          markPackChanged({ hideScores: true });
          return;
        }
        applyStoredBoardResponse(resp.entries, resp.pack_version);
      } catch (err) {
        if (reqGen !== boardReqGenRef.current) return;
        setBoardError(describeGroupBoardError(err));
      } finally {
        if (reqGen === boardReqGenRef.current) setBoardLoading(false);
      }
    },
    [pack, isLegacyPack, applyStoredBoardResponse, markPackChanged, hasGroupBoardDisagreement],
  );

  const leaveFailedGroup = useCallback(() => {
    const leavingCode = groupCodeRef.current ?? initialGroupCode ?? "__left__";
    const suppress = gameRef.current.phase === "results";
    clearPendingGroup(pack.id);
    if (!isLegacyPack) {
      saveLeftFailedGroup(pack.id, leavingCode, suppress);
    }
    suppressAutoSubmitAfterExitRef.current = suppress;
    setSuppressAutoSubmitAfterExit(suppress);
    groupCodeRef.current = null;
    setGroupCode(null);
    setPendingJoinBoard(false);
    storedServerRowsRef.current.clear();
    lastLoadedGroupBoardRef.current = null;
    setStoredEntries([]);
    setBoardError(null);
    setBoardLoading(false);
    if (typeof window !== "undefined" && window.history?.replaceState) {
      try {
        const nextParams = new URLSearchParams(window.location.search);
        nextParams.delete("group");
        const nextSearch = nextParams.toString();
        window.history.replaceState(
          null,
          "",
          `${window.location.pathname}${nextSearch ? `?${nextSearch}` : ""}${window.location.hash}`,
        );
      } catch {
        // Restricted history environments still exit the failed group cleanly in state.
      }
    }
  }, [initialGroupCode, isLegacyPack, pack.id]);

  // Read the link, the group board, and anything kept on this phone synchronously before first paint.
  useIsomorphicLayoutEffect(() => {
    const decoded = decodeGroup(pack, window.location.hash);
    const fromLink = decoded.ok ? decoded.players : [];
    const searchParams = new URLSearchParams(window.location.search);
    const rawSender = searchParams.get("n");
    const cleanedSender = rawSender ? cleanDailyNickname(rawSender) : "";
    const validSender =
      cleanedSender && cleanedSender.toLowerCase() !== "you" ? cleanedSender : null;
    setInviteSenderFromUrl(validSender);
    const rawSenderEntry = searchParams.get("e");
    const parsedSenderEntry =
      rawSenderEntry && /^\d+$/.test(rawSenderEntry.trim()) ? Number(rawSenderEntry.trim()) : null;
    const validSenderEntryId =
      parsedSenderEntry !== null && Number.isSafeInteger(parsedSenderEntry) && parsedSenderEntry > 0
        ? parsedSenderEntry
        : null;
    if (!decoded.ok && decoded.reason !== "none") setLinkNote(decoded.reason);
    const urlSender = initialGroupCode ? validSender : null;
    const urlSenderEntryId = initialGroupCode ? validSenderEntryId : null;
    const local = loadGame(pack);
    const leftFailed = !isLegacyPack ? loadLeftFailedGroup(pack.id) : null;
    const effectiveLocalGroupCode =
      local?.groupCode && leftFailed?.code && local.groupCode === leftFailed.code
        ? null
        : (local?.groupCode ?? null);
    const effectiveLocal = local ? { ...local, groupCode: effectiveLocalGroupCode } : null;
    const suppressAfterExit = Boolean(
      !initialGroupCode && leftFailed?.suppressAutoSubmit && effectiveLocal?.phase === "results",
    );
    suppressAutoSubmitAfterExitRef.current = suppressAfterExit;
    setSuppressAutoSubmitAfterExit(suppressAfterExit);
    const rawRestoredGroupEntries = effectiveLocal?.groupEntries ?? {};
    const restoredGroupEntries: Record<string, SavedGroupBoardEntry> = {};
    const confirmedGroupCodes = new Set<string>();
    const confirmedGroupEntries: Record<string, SavedGroupBoardEntry> = {};
    const localHere = effectiveLocal?.here ?? [];
    const completeLocalHere = localHere.filter(
      (p) => p.guesses.length === pack.cards.length && p.guesses.every((g) => typeof g === "number"),
    );
    const isPositiveIntId = (value: unknown): value is number =>
      typeof value === "number" && Number.isInteger(value) && value > 0;
    const sanitizeGroupEntryForHere = (rawEntry: SavedGroupBoardEntry): SavedGroupBoardEntry => {
      if (completeLocalHere.length <= 1 || !rawEntry.playerEntryIds) {
        return rawEntry;
      }
      const nextPlayerEntryIds: Record<string, number> = {};
      const seenIds = new Set<number>();
      let changed = false;
      const orderedKeys: string[] = [];
      for (const p of localHere) {
        const k = p.name.trim().toLowerCase();
        if (k && !orderedKeys.includes(k)) orderedKeys.push(k);
      }
      for (const k of Object.keys(rawEntry.playerEntryIds)) {
        if (!orderedKeys.includes(k)) orderedKeys.push(k);
      }
      const firstPlayer = localHere[0];
      const firstKey = firstPlayer?.name.trim().toLowerCase() ?? "";
      const firstHasExplicit = Boolean(firstKey && isPositiveIntId(rawEntry.playerEntryIds[firstKey]));
      if (
        !firstHasExplicit &&
        firstPlayer &&
        completeLocalHere.includes(firstPlayer) &&
        isPositiveIntId(rawEntry.entryId) &&
        (firstKey === "you" || !rawEntry.nickname || rawEntry.nickname.trim().toLowerCase() === firstKey)
      ) {
        seenIds.add(rawEntry.entryId);
      }
      for (const k of orderedKeys) {
        if (!(k in rawEntry.playerEntryIds)) continue;
        const val = rawEntry.playerEntryIds[k];
        if (!isPositiveIntId(val) || seenIds.has(val)) {
          changed = true;
          continue;
        }
        seenIds.add(val);
        nextPlayerEntryIds[k] = val;
      }
      return changed ? { ...rawEntry, playerEntryIds: nextPlayerEntryIds } : rawEntry;
    };
    for (const [code, rawEntry] of Object.entries(rawRestoredGroupEntries)) {
      restoredGroupEntries[code] = sanitizeGroupEntryForHere(rawEntry);
    }
    const hasConfirmedHereEntryId =
      completeLocalHere.length > 1
        ? completeLocalHere.every((p) => isPositiveIntId(p.entryId)) &&
          new Set(completeLocalHere.map((p) => p.entryId)).size === completeLocalHere.length
        : localHere.some((p) => isPositiveIntId(p.entryId));
    const playerEntryIdInEntry = (
      player: PlayerEntry,
      idx: number,
      entry: SavedGroupBoardEntry,
    ): number | null => {
      const pKey = player.name.trim().toLowerCase();
      const mapped = entry.playerEntryIds?.[pKey];
      if (isPositiveIntId(mapped)) return mapped;
      if (
        idx === 0 &&
        isPositiveIntId(entry.entryId) &&
        (pKey === "you" || !entry.nickname || entry.nickname.trim().toLowerCase() === pKey)
      ) {
        return entry.entryId;
      }
      return null;
    };
    const entryHasConfirmedReceipt = (entry: SavedGroupBoardEntry | undefined): boolean => {
      if (!entry) return false;
      if (completeLocalHere.length > 1) {
        const usedIds = new Set<number>();
        for (const p of completeLocalHere) {
          const id = playerEntryIdInEntry(p, localHere.indexOf(p), entry);
          if (!isPositiveIntId(id) || usedIds.has(id)) return false;
          usedIds.add(id);
        }
        return true;
      }
      if (isPositiveIntId(entry.entryId)) return true;
      if (entry.playerEntryIds && Object.values(entry.playerEntryIds).some(isPositiveIntId)) {
        return true;
      }
      return false;
    };
    for (const [code, entry] of Object.entries(restoredGroupEntries)) {
      if (entryHasConfirmedReceipt(entry)) {
        confirmedGroupCodes.add(code);
        confirmedGroupEntries[code] = entry;
      }
    }
    if (
      effectiveLocalGroupCode &&
      (completeLocalHere.length > 1
        ? hasConfirmedHereEntryId
        : isPositiveIntId(effectiveLocal?.boardEntryId) || hasConfirmedHereEntryId)
    ) {
      confirmedGroupCodes.add(effectiveLocalGroupCode);
    }
    const priorJoined = Array.from(confirmedGroupCodes);
    setJoinedGroups(priorJoined);
    joinedGroupsRef.current = priorJoined;
    setGroupEntries(restoredGroupEntries);
    groupEntriesRef.current = restoredGroupEntries;
    const restoredByOwner = new Map<string, Record<string, SavedGroupBoardEntry>>(
      Object.entries(effectiveLocal?.groupEntriesByOwner ?? {}),
    );
    for (const [gCode, entry] of Object.entries(restoredGroupEntries)) {
      if (entry.ownerUid) {
        const prevBucket = restoredByOwner.get(entry.ownerUid) ?? {};
        restoredByOwner.set(entry.ownerUid, withSavedGroupBoardEntry(prevBucket, gCode, entry));
      }
    }
    ownerGroupEntriesRef.current = Object.fromEntries(restoredByOwner);
    const fallbackOwnedEntry = effectiveLocalGroupCode
      ? restoredGroupEntries[effectiveLocalGroupCode]
      : Object.values(restoredGroupEntries).find(
          (e) =>
            Boolean(e.ownerUid) &&
            (e.entryId === effectiveLocal?.boardEntryId ||
              (effectiveLocal?.here[0]?.entryId && e.entryId === effectiveLocal.here[0].entryId)),
        );
    const restoredResultOwner = effectiveLocal?.resultOwnerUid ?? fallbackOwnedEntry?.ownerUid ?? null;
    resultOwnerUidRef.current = restoredResultOwner;
    setResultOwnerUid(restoredResultOwner);
    setShowStartBoard(false);
    setSendNameAsked(hasAnsweredSendNameAsk());

    if (effectiveLocal) {
      rememberOwnEntryIdsRef.current([
        effectiveLocal.boardEntryId,
        ...Object.values(restoredGroupEntries).flatMap((e) => [
          e.entryId,
          ...Object.values(e.playerEntryIds ?? {}),
        ]),
        ...effectiveLocal.here.map((p) => p.entryId),
        ...effectiveLocal.link.map((p) => p.entryId),
      ]);
    }
    if (effectiveLocal && effectiveLocal.phase !== "home") {
      const savedVersion = normalizePackVersion(effectiveLocal.packVersion);
      const currentVersion = normalizePackVersion(packVersion);
      const versionMismatch = !isLegacyPack && packVersionsConflict(savedVersion, currentVersion);
      playedPackVersionRef.current = savedVersion;
      if (versionMismatch || effectiveLocal.packChanged) {
        saveStatusRef.current = "pack_changed";
        setSaveStatus("pack_changed");
        setSaveError(DAILY_PACK_CHANGED_COPY);
        packChangedRef.current = true;
        setPackChanged(true);
        setPendingJoinBoard(false);
        restoreVersionMismatchRef.current = true;
        setRestoreVersionMismatch(true);
      }
      if (versionMismatch && effectiveLocal.phase !== "results") {
        setSaved(null);
        setLinkSenderName(urlSender ?? (urlSenderEntryId ? null : (effectiveLocal.linkSenderName ?? null)));
        setLinkSenderEntryId(
          urlSenderEntryId ??
            (urlSender && urlSender !== effectiveLocal.linkSenderName ? null : (effectiveLocal.linkSenderEntryId ?? null)),
        );
        setGame((g) => ({ ...g, link: fromLink }));
      } else {
        const extra = mergeFromLink([...effectiveLocal.here, ...effectiveLocal.link], fromLink);
        const localLinks = [...effectiveLocal.link, ...extra];
        const isPartialGroupReceipt = Boolean(
          initialGroupCode &&
            restoredGroupEntries[initialGroupCode] &&
            !confirmedGroupCodes.has(initialGroupCode),
        );
        const preserveUnconfirmedForVisit = Boolean(
          initialGroupCode &&
            !isPartialGroupReceipt &&
            (effectiveLocal.refusedBoardName?.groupCode === initialGroupCode ||
              ((effectiveLocal.joinedGroups ?? []).length === 0 &&
                effectiveLocalGroupCode === initialGroupCode &&
                effectiveLocal.here.some((p) => p.name.trim().toLowerCase() !== "you"))),
        );
        const effectiveLocalForVisit = preserveUnconfirmedForVisit
          ? effectiveLocal
          : {
              ...effectiveLocal,
              groupCode:
                effectiveLocalGroupCode && confirmedGroupCodes.has(effectiveLocalGroupCode)
                  ? effectiveLocalGroupCode
                  : null,
              joinedGroups: priorJoined,
              groupEntries: confirmedGroupEntries,
            };
        const visit = evaluateGroupVisitOnResults(isLegacyPack, effectiveLocalForVisit, initialGroupCode);
        if (visit.restoreResults) {
          const targetGroupCode = initialGroupCode ?? effectiveLocalGroupCode ?? null;
          const targetGroupMeta = targetGroupCode ? restoredGroupEntries[targetGroupCode] : undefined;
          const matchesSameGroup =
            Boolean(targetGroupCode) &&
            (!effectiveLocalGroupCode || effectiveLocalGroupCode === targetGroupCode);
          const matchesSingleGroupFallback = !visit.needsAddTap
            ? matchesSameGroup
            : Boolean(targetGroupCode && effectiveLocalGroupCode && effectiveLocalGroupCode === targetGroupCode);
          const restoredNick =
            targetGroupMeta?.nickname ?? (matchesSingleGroupFallback ? (effectiveLocal.boardNickname ?? null) : null);
          const restoredEntryId =
            targetGroupMeta?.entryId ?? (matchesSingleGroupFallback ? (effectiveLocal.boardEntryId ?? null) : null);
          const restoredEntryKey =
            targetGroupMeta?.entryKey ?? (matchesSingleGroupFallback ? (effectiveLocal.boardEntryKey ?? null) : null);
          const seenHereIds = new Set<number>();
          const restoredHere = effectiveLocal.here.map((p, idx) => {
            const pKey = p.name.trim().toLowerCase();
            let resolvedId: number | undefined;
            if (idx === 0 && pKey === "you") {
              resolvedId = restoredEntryId ?? undefined;
            } else {
              const groupPlayerId = targetGroupMeta?.playerEntryIds?.[pKey];
              if (typeof groupPlayerId === "number" && Number.isInteger(groupPlayerId) && groupPlayerId > 0) {
                resolvedId = groupPlayerId;
              } else if (
                idx === 0 &&
                targetGroupMeta?.entryId &&
                targetGroupMeta.nickname?.trim().toLowerCase() === pKey
              ) {
                resolvedId = targetGroupMeta.entryId;
              } else {
                resolvedId = matchesSingleGroupFallback ? p.entryId : undefined;
              }
            }
            if (typeof resolvedId === "number" && Number.isInteger(resolvedId) && resolvedId > 0) {
              if (seenHereIds.has(resolvedId)) {
                return { ...p, entryId: undefined };
              }
              seenHereIds.add(resolvedId);
              return { ...p, entryId: resolvedId };
            }
            return { ...p, entryId: undefined };
          });
          const restoredResultsGame: Game = {
            phase: "results",
            index: effectiveLocal.index,
            turn: effectiveLocal.turn,
            here: restoredHere,
            link: localLinks,
          };
          gameRef.current = restoredResultsGame;
          setGame(restoredResultsGame);
          // Still an ad visitor's game after a reload, or its next save would forget that.
          setAdGame(effectiveLocal.betCheckBeforeCardTwo === true);
          setRefusedBoardName(effectiveLocal.refusedBoardName ?? null);
          const nextPendingJoin = versionMismatch || effectiveLocal.packChanged ? false : visit.needsAddTap;
          pendingJoinBoardRef.current = nextPendingJoin;
          setPendingJoinBoard(nextPendingJoin);
          setBoardNickname(restoredNick);
          boardNicknameRef.current = restoredNick;
          setBoardEntryId(restoredEntryId);
          boardEntryIdRef.current = restoredEntryId;
          setBoardEntryKey(restoredEntryKey);
          boardEntryKeyRef.current = restoredEntryKey;
          if (restoredEntryId) {
            const nickKey = restoredNick?.trim().toLowerCase();
            setSavedEntryIds((prev) => ({
              ...prev,
              you: restoredEntryId,
              ...(nickKey ? { [nickKey]: restoredEntryId } : {}),
            }));
          }
          const nextSenderName = urlSender ?? (urlSenderEntryId ? null : (effectiveLocal.linkSenderName ?? null));
          const nextSenderEntryId =
            urlSenderEntryId ??
            (urlSender && urlSender !== effectiveLocal.linkSenderName ? null : (effectiveLocal.linkSenderEntryId ?? null));
          setLinkSenderName(nextSenderName);
          setLinkSenderEntryId(nextSenderEntryId);
          if (!versionMismatch && !effectiveLocal.packChanged && !initialGroupCode && effectiveLocalGroupCode) {
            setGroupCode(effectiveLocalGroupCode);
            replaceGroupShareAddress(effectiveLocalGroupCode, pack.id, !isTodayRef.current);
            void loadBoard(effectiveLocalGroupCode);
          }
        } else {
          setSaved({ ...effectiveLocal, link: localLinks });
          const nextSenderName = urlSender ?? (urlSenderEntryId ? null : (effectiveLocal.linkSenderName ?? null));
          const nextSenderEntryId =
            urlSenderEntryId ??
            (urlSender && urlSender !== effectiveLocal.linkSenderName ? null : (effectiveLocal.linkSenderEntryId ?? null));
          setLinkSenderName(nextSenderName);
          setLinkSenderEntryId(nextSenderEntryId);
          setGame((g) => ({ ...g, link: fromLink }));
        }
      }
    } else {
      resultOwnerUidRef.current = null;
      setResultOwnerUid(null);
      playedPackVersionRef.current = normalizePackVersion(packVersion);
      setLinkSenderName(urlSender);
      setLinkSenderEntryId(urlSenderEntryId);
      if (autoStartFromDoor && !initialGroupCode && fromLink.length === 0) {
        if (!isLegacyPack) clearLeftFailedGroup(pack.id);
        suppressAutoSubmitAfterExitRef.current = false;
        setSuppressAutoSubmitAfterExit(false);
        setBetCheckAnswer(null);
        setBetCheckStage(startedFromAd || fromFriend || hasAnsweredBetCheck() ? "hidden" : "ask");
        setAdGame(startedFromAd);
        setFriendGame(fromFriend);
        setPickedInAd(adPick !== null);
        if (!autoStartedRef.current) {
          autoStartedRef.current = true;
          trackGuessGameStart({
            guess_day: pack.id,
            player_count: 1,
            has_group: false,
            is_legacy_pack: isLegacyPack,
          });
        }
        setGame({ phase: "play", index: 0, turn: 0, here: [emptyEntry(pack, "You", "here")], link: fromLink });
      } else {
        setGame((g) => ({ ...g, link: fromLink }));
      }
    }
    if (initialGroupCode && !isLegacyPack) {
      void loadBoard(initialGroupCode);
    }
    const rememberedName = loadLastPlayerName();
    if (rememberedName) {
      setNameDraft((prev) => prev || rememberedName);
    }
    setCanShare(typeof navigator !== "undefined" && typeof navigator.share === "function");
    setHydrated(true);
  }, [pack, packVersion, initialGroupCode, isLegacyPack, loadBoard, autoStartFromDoor, startedFromAd, fromFriend, adPick]);

  useEffect(() => {
    if (
      !resultAnnouncedRef.current &&
      (game.phase === "reveal" || game.phase === "round" || game.phase === "results")
    ) {
      resultAnnouncedRef.current = true;
      if (typeof window !== "undefined") {
        window.dispatchEvent(new Event(GUESS_FIRST_RESULT_EVENT));
      }
    }
  }, [game.phase]);

  useEffect(() => {
    if (game.phase !== "home") {
      const unconfirmedResultsGroup =
        game.phase === "results" &&
        Boolean(groupCode) &&
        !joinedGroups.includes(groupCode as string) &&
        !groupEntries[groupCode as string]?.entryId &&
        refusedBoardName?.groupCode !== groupCode;
      setBrowserSaved(
        saveGame({
          packId: pack.id,
          ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
          ...(packChanged ? { packChanged: true } : {}),
          ...(adGame ? { betCheckBeforeCardTwo: true } : {}),
          ...(friendGame ? { fromFriendQuestion: true } : {}),
          ...(pickedInAd ? { cardOnePickedInAd: true } : {}),
          groupCode: pendingJoinBoard || unconfirmedResultsGroup ? (joinedGroups[0] ?? null) : groupCode,
          joinedGroups,
          groupEntries,
          ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
          ...(resultOwnerUid ? { resultOwnerUid } : {}),
          ...(refusedBoardName ? { refusedBoardName } : {}),
          boardNickname,
          boardEntryId,
          boardEntryKey,
          linkSenderName,
          linkSenderEntryId,
          ...game,
        }),
      );
      // Also after an ad's own question, whose pick is no part of this game.
      if (adGame) keepAdPickWithGame();
    } else {
      setBrowserSaved(false);
    }
  }, [game, pack.id, packChanged, groupCode, joinedGroups, groupEntries, resultOwnerUid, refusedBoardName, pendingJoinBoard, boardNickname, boardEntryId, boardEntryKey, linkSenderName, linkSenderEntryId, adGame, friendGame, pickedInAd]);

  const card: PackCard = pack.cards[Math.min(game.index, total - 1)];
  const step = stepOf(pack, Math.min(game.index, total - 1));
  const isUnnamedSolo = !isLegacyPack && game.here.length === 1 && game.here[0]?.name === "You";
  // One person who came from a paid ad: the first five cards are a whole game, with a score (#15273).
  const adScoreAfterFive =
    adGame &&
    !isLegacyPack &&
    !groupCode &&
    game.here.length === 1 &&
    total > pack.perRound &&
    stepIsTaps(pack, 0);
  const adFiveCards = adScoreAfterFive && game.index + 1 === pack.perRound;
  // Half of them get that score in a bar above card 6 and play straight on (`lib/guess/versions.ts`).
  const adScoreInBar = adScoreAfterFive && isToday && afterFiveVersion(pack.id) === "b";
  const adScoreBarUp = adScoreInBar && game.phase === "play" && game.index === pack.perRound;
  // The version with rivals. The crowd is asked for with card 5, so it is there with the score.
  const hasRivals =
    adGame &&
    isToday &&
    !isLegacyPack &&
    game.here.length === 1 &&
    (game.phase === "results" || game.index + 1 >= pack.perRound) &&
    versionOf(RIVALS_TEST, RIVALS_VERSIONS, pack.id) === "b";
  // A finished game is saved in a group of its own, so only the crowd, which comes before that, asks for none.
  const wantsCrowd = hasRivals && adScoreAfterFive;
  // Someone who keeps a record against the bots has them in the results every day, whatever the version.
  const keepsRecord = useMemo(() => isToday && !isLegacyPack && keepsBotsRecord(), [isToday, isLegacyPack]);
  // Someone whose results showed them today keeps them in a new tab, where no version is drawn.
  const metBots = useMemo(() => isToday && !isLegacyPack && metBotsOn(pack.id), [isToday, isLegacyPack, pack.id]);
  const [loadedCrowd, setLoadedCrowd] = useState<{ day: string; crowd: Crowd | null } | null>(null);
  const crowd = wantsCrowd && loadedCrowd?.day === pack.id ? loadedCrowd.crowd : null;
  const [loadedBots, setLoadedBots] = useState<{ pack: GamePack; bots: BotGame[] } | null>(null);
  const knownBots = loadedBots?.pack === pack ? loadedBots.bots : NO_BOTS;
  // Someone told yesterday that the bots would play these cards gets their scores, whatever the version.
  const toldOfBots = useMemo(() => isToday && !isLegacyPack && wasToldOfBots(pack.id), [isToday, isLegacyPack, pack.id]);
  const bots = hasRivals || toldOfBots || keepsRecord || metBots ? knownBots : NO_BOTS;
  // From card 4 on for every ad visitor: their five-card score can say that the bots play the next cards.
  const wantsBots =
    hasRivals ||
    toldOfBots ||
    ((keepsRecord || metBots) && game.here.length === 1 && game.phase === "results") ||
    (adScoreAfterFive && isToday && game.index + 2 >= pack.perRound);
  const nextBots = useMemo(() => (adScoreAfterFive ? knownBots.map((bot) => bot.name) : []), [adScoreAfterFive, knownBots]);
  // Named on the five-card score for someone an ad promised them to. Everyone else meets them after card 10.
  const promisedBots = adScoreAfterFive && isToday && (metBots || hasPromisedBots(pack.id)) ? nextBots : NO_NAMES;
  useEffect(() => {
    if (!wantsCrowd) return;
    let current = true;
    void loadCrowd(pack.id).then((found) => {
      if (current) setLoadedCrowd({ day: pack.id, crowd: found });
    });
    return () => {
      current = false;
    };
  }, [wantsCrowd, pack.id]);
  // Asked for again with the results: a game begun around midnight Pacific can be open before every bot
  // has played. A reply with fewer of them never takes away one that is known.
  const atResults = game.phase === "results";
  useEffect(() => {
    if (!wantsBots) return;
    let current = true;
    void loadBots(pack, atResults).then((found) => {
      if (!current) return;
      setLoadedBots((known) => (known?.pack === pack && known.bots.length > found.length ? known : { pack, bots: found }));
    });
    return () => {
      current = false;
    };
  }, [wantsBots, pack, atResults]);
  const showsBots = atResults && bots.length > 0;
  useEffect(() => {
    if (showsBots) keepBotsMet(pack.id);
  }, [showsBots, pack.id]);
  // From then on, today counts for the streak of whoever is signed in, now or later on (570: A).
  // All fifteen are saved as a finished game instead.
  const adFiveCardsDone =
    adGame &&
    isToday &&
    !isLegacyPack &&
    !groupCode &&
    game.here.length === 1 &&
    (game.phase === "round" || (game.phase !== "home" && game.phase !== "results" && game.index >= pack.perRound));
  const [fiveCardDay, setFiveCardDay] = useState<{ uid: string; streak: number } | null>(null);
  const fiveCardStreak = fiveCardDay !== null && fiveCardDay.uid === authUserKey ? fiveCardDay.streak : 0;
  const fiveCardDayBusyRef = useRef(false);
  // A save that fails is tried again on the next card.
  useEffect(() => {
    if (!adFiveCardsDone || !authUserKey || fiveCardDay?.uid === authUserKey || fiveCardDayBusyRef.current) return;
    fiveCardDayBusyRef.current = true;
    void saveFiveCardDay(authUserKey, pack.id, { getToken: latestAuthRef.current?.getToken }).then((streak) => {
      fiveCardDayBusyRef.current = false;
      if (streak !== null) setFiveCardDay({ uid: authUserKey, streak });
    });
  }, [adFiveCardsDone, authUserKey, fiveCardDay, game.index, pack.id]);
  const hiddenIdSet = useMemo(() => new Set(hiddenEntries.map((e) => e.entry_id)), [hiddenEntries]);
  const entriesShareAllGuesses = useCallback(
    (a: PlayerEntry | undefined, b: PlayerEntry): boolean =>
      Boolean(
        a &&
          a.guesses.length > 0 &&
          a.guesses.length === b.guesses.length &&
          a.guesses.every((g, idx) => typeof g === "number" && g === b.guesses[idx]),
      ),
    [],
  );
  const legacyMatchedOwnServerIds = useMemo(() => {
    const ids = new Set<number>();
    for (const l of game.link) {
      if (l.from !== "link" || l.name.trim().toLowerCase() !== "you") continue;
      for (const s of storedEntries) {
        if (typeof s.entryId === "number" && s.entryId > 0 && entriesShareAllGuesses(l, s)) {
          ids.add(s.entryId);
        }
      }
    }
    return ids;
  }, [game.link, storedEntries, entriesShareAllGuesses]);
  const { accountMatchedOwnServerIds, accountMatchedOwnNames } = useMemo(() => {
    const ids = new Set<number>();
    const names = new Set<string>();
    const primary = game.here[0];
    if (!primary) return { accountMatchedOwnServerIds: ids, accountMatchedOwnNames: names };
    const knownPrimaryId =
      primary.entryId ?? (isUnnamedSolo && typeof boardEntryId === "number" && boardEntryId > 0 ? boardEntryId : null);
    const storedHasKnownPrimaryId =
      typeof knownPrimaryId === "number" &&
      knownPrimaryId > 0 &&
      storedEntries.some((s) => s.entryId === knownPrimaryId);
    // Only fall back to exact-answer matching when the restored ID is absent from this group board,
    // and require a unique match so another player with identical guesses is never absorbed.
    // Never recover while a group join is pending or after a name refusal.
    const currentAttributionUid = auth?.isAuthenticated ? (auth.user?.uid || "signed-in") : null;
    const isAuthBusy = Boolean(auth?.isLoading);
    const explicitOwnSubForAttr =
      !hydratedFromAccount && groupCode && !isAuthBusy && primary.guesses.length === pack.cards.length && primary.guesses.every((g) => typeof g === "number")
        ? (() => {
            const ans = primary.guesses.map((g) => (typeof g === "number" ? g : 0));
            const rTimes = pack.steps.map((_, s) =>
              Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(primary.times[s] ?? 0))),
            );
            const sub = loadSavedDailySubmission(
              pack.id,
              buildDailySubmissionFingerprint(ans, rTimes, playedPackVersionRef.current),
              currentAttributionUid,
            );
            return sub?.groupCode === groupCode ? sub : null;
          })()
        : null;
    const canGuessMatch =
      hydratedFromAccount ||
      (isUnnamedSolo &&
        !boardNickname &&
        !isAuthBusy &&
        saveStatus !== "saving" &&
        saveStatus !== "error" &&
        !saveInFlightRef.current &&
        (Boolean(explicitOwnSubForAttr) ||
          (currentAttributionUid === null && groupCode !== null && joinedGroups.includes(groupCode))));
    const shouldRecoverByGuesses =
      (!knownPrimaryId || !storedHasKnownPrimaryId) &&
      !pendingJoinBoard &&
      !refusedBoardName &&
      canGuessMatch;
    const exactGuessMatches = shouldRecoverByGuesses
      ? storedEntries.filter((s) => {
          if (
            !hydratedFromAccount &&
            explicitOwnSubForAttr?.entryId &&
            s.entryId !== explicitOwnSubForAttr.entryId
          ) {
            return false;
          }
          if (!entriesShareAllGuesses(primary, s)) return false;
          if (storedEntryConflictsWithLocal(s, primary)) return false;
          return pack.steps.every((_, idx) => {
            const localT = Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(primary.times[idx] ?? 0)));
            const rowT = Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(s.times[idx] ?? 0)));
            return localT === rowT;
          });
        })
      : [];
    const uniqueGuessMatch = exactGuessMatches.length === 1 ? exactGuessMatches[0] : null;

    for (const s of storedEntries) {
      const idMatch = typeof s.entryId === "number" && typeof knownPrimaryId === "number" && s.entryId === knownPrimaryId;
      const nickMatch =
        isUnnamedSolo && Boolean(boardNickname) && s.name.trim().toLowerCase() === boardNickname!.trim().toLowerCase();
      const guessMatch = uniqueGuessMatch !== null && s === uniqueGuessMatch;
      if (idMatch || nickMatch || guessMatch) {
        if (typeof s.entryId === "number" && s.entryId > 0) ids.add(s.entryId);
        const cleanName = s.name.trim().toLowerCase();
        if (cleanName) names.add(cleanName);
      }
    }
    return { accountMatchedOwnServerIds: ids, accountMatchedOwnNames: names };
  }, [game.here, storedEntries, hydratedFromAccount, isUnnamedSolo, boardEntryId, boardNickname, refusedBoardName, pendingJoinBoard, pack, storedEntryConflictsWithLocal, entriesShareAllGuesses, auth?.isAuthenticated, auth?.isLoading, auth?.user?.uid, groupCode, joinedGroups, saveStatus]);
  const ownEntryIdSet = useMemo(() => {
    const ids = new Set<number>(ownBoardEntryIds);
    for (const id of legacyMatchedOwnServerIds) ids.add(id);
    for (const id of accountMatchedOwnServerIds) ids.add(id);
    if (typeof boardEntryId === "number" && boardEntryId > 0) ids.add(boardEntryId);
    for (const p of game.here) {
      const key = p.name.trim().toLowerCase();
      const id = key === "you" && boardEntryId ? boardEntryId : (p.entryId ?? savedEntryIds[key]);
      if (typeof id === "number" && id > 0) ids.add(id);
    }
    return ids;
  }, [ownBoardEntryIds, legacyMatchedOwnServerIds, accountMatchedOwnServerIds, boardEntryId, game.here, savedEntryIds]);
  const people = useMemo(() => {
    const hereIds = new Set<number>(accountMatchedOwnServerIds);
    for (const p of game.here) {
      if (typeof p.entryId === "number" && p.entryId > 0) hereIds.add(p.entryId);
    }
    if (isUnnamedSolo && typeof boardEntryId === "number" && boardEntryId > 0) {
      hereIds.add(boardEntryId);
    }
    const priorFilteredStored = storedEntries.filter((s) => {
      if (typeof s.entryId === "number" && hereIds.has(s.entryId)) return false;
      if (isUnnamedSolo && boardNickname && s.name.trim().toLowerCase() === boardNickname.trim().toLowerCase()) {
        return false;
      }
      return true;
    });
    const orderedStored =
      linkSenderEntryId !== null
        ? [
            ...priorFilteredStored.filter((s) => s.entryId === linkSenderEntryId),
            ...priorFilteredStored.filter((s) => s.entryId !== linkSenderEntryId),
          ]
        : priorFilteredStored;
    const storedIds = new Set(
      orderedStored.map((s) => s.entryId).filter((id): id is number => typeof id === "number" && id > 0),
    );
    const filteredLink = game.link.filter((l) => {
      if (typeof l.entryId === "number" && (hereIds.has(l.entryId) || storedIds.has(l.entryId))) {
        return false;
      }
      if (l.from === "link" && l.name.trim().toLowerCase() === "you") {
        const sameGuessesOnServer = orderedStored.some((s) => entriesShareAllGuesses(s, l));
        if (sameGuessesOnServer) return false;
      }
      if (
        (hydratedFromAccount || isUnnamedSolo) &&
        accountMatchedOwnNames.has(l.name.trim().toLowerCase()) &&
        entriesShareAllGuesses(game.here[0], l)
      ) {
        return false;
      }
      return true;
    });
    // When a board loads late, do not let an earlier stored entry with the same nickname
    // replace a `#g=` link entry unless it matches the sender's `entry_id` or answered picks.
    const shadowedNickKeys = new Set<string>();
    for (const l of filteredLink) {
      const lKey = l.name.trim().toLowerCase();
      if (!lKey) continue;
      const sameNickStored = orderedStored.find((s) => s.name.trim().toLowerCase() === lKey);
      if (!sameNickStored) continue;
      const storedMatchesLinkByEntry =
        linkSenderEntryId !== null && sameNickStored.entryId === linkSenderEntryId;
      const storedMatchesLinkByPicks =
        linkSenderEntryId === null &&
        l.guesses.every((val, idx) => typeof val !== "number" || val === sameNickStored.guesses[idx]);
      if (!storedMatchesLinkByEntry && !storedMatchesLinkByPicks) {
        shadowedNickKeys.add(lKey);
      }
    }
    const filteredStored =
      shadowedNickKeys.size > 0
        ? orderedStored.filter((s) => !shadowedNickKeys.has(s.name.trim().toLowerCase()))
        : orderedStored;
    const merged = mergeGroupPlayers(game.here, filteredStored, filteredLink);
    if (!adminToken || hiddenIdSet.size === 0) return merged;
    return merged.filter((p) => {
      if (p.from === "house") return true;
      const eid = p.entryId ?? savedEntryIds[p.name.trim().toLowerCase()];
      return !(typeof eid === "number" && hiddenIdSet.has(eid));
    });
  }, [
    game.here,
    storedEntries,
    game.link,
    isUnnamedSolo,
    boardEntryId,
    boardNickname,
    linkSenderEntryId,
    hydratedFromAccount,
    accountMatchedOwnServerIds,
    accountMatchedOwnNames,
    entriesShareAllGuesses,
    adminToken,
    hiddenIdSet,
    savedEntryIds,
  ]);
  const { visiblePeople, hiddenGroupBlockedNames } = useMemo(() => {
    if (isLegacyPack || blockedNameKeySet.size === 0) {
      return { visiblePeople: people, hiddenGroupBlockedNames: [] as string[] };
    }
    const kept: PlayerEntry[] = [];
    const hiddenNames: string[] = [];
    const hiddenKeys = new Set<string>();
    for (const p of people) {
      const nameKey = normalizeBlockedBoardName(p.name);
      if (p.from !== "here" && p.from !== "house" && nameKey && blockedNameKeySet.has(nameKey)) {
        if (!hiddenKeys.has(nameKey)) {
          hiddenKeys.add(nameKey);
          hiddenNames.push(p.name.trim());
        }
        continue;
      }
      kept.push(p);
    }
    return { visiblePeople: kept, hiddenGroupBlockedNames: hiddenNames };
  }, [people, isLegacyPack, blockedNameKeySet]);
  const coinOn = visiblePeople.length <= 2;
  const board = useMemo(() => (coinOn ? [...visiblePeople, coin] : visiblePeople), [coinOn, visiblePeople, coin]);
  const done = game.phase === "play" || game.phase === "home" ? game.index : game.phase === "results" ? total : game.index + 1;

  const dotOf = useCallback(
    (name: string) => {
      const i = visiblePeople.findIndex((p) => p.name === name);
      return i < 0 ? HOUSE_DOT : DOTS[i % DOTS.length];
    },
    [visiblePeople],
  );

  const boardSkills = useMemo(() => {
    if (!skillProfile || game.here.length > 1) return undefined;
    return board.map((entry) => {
      if (entry.from === "house") return null;
      if (entry.from === "here") return skillProfile;
      if (entry.entryId !== undefined && ownEntryIdSet.has(entry.entryId)) return skillProfile;
      return null;
    });
  }, [board, game.here.length, ownEntryIdSet, skillProfile]);

  const chances = useMemo(() => winChances(pack, board, done, boardSkills), [pack, board, done, boardSkills]);

  const rows: BoardRow[] = useMemo(() => {
    const chanceOf = new Map(board.map((entry, i) => [entry.name, chances[i]]));
    return standings(pack, board, done).map((s) => {
      const pureLuckPose: PureLuckPose | undefined =
        s.entry.from === "house"
          ? game.phase === "play"
            ? "picking"
            : game.phase === "reveal"
              ? cardMarkOutcome(card, s.entry.guesses[game.index] ?? null) === "right"
                ? "right"
                : "wrong"
              : "idle"
          : undefined;
      return {
        name: s.entry.name,
        points: s.points,
        chance: done > 0 && board.length > 1 && done < total ? (chanceOf.get(s.entry.name) ?? null) : null,
        dot: s.entry.from === "house" ? HOUSE_DOT : dotOf(s.entry.name),
        pureLuckPose,
        turn: game.phase === "play" && game.here.length > 1 && game.here[game.turn]?.name === s.entry.name,
      };
    });
  }, [pack, board, chances, done, dotOf, total, game.phase, game.here, game.turn, card, game.index]);

  // Every player's score step by step, in the order of the board.
  const stepRows: StepRow[] = useMemo(() => {
    const chanceOf = new Map(rows.map((row) => [row.name, row.chance]));
    return standings(pack, board, done).map((s) => {
      const isMeUnnamed = s.entry.from === "here" && s.entry.name === "You" && Boolean(boardNickname);
      const resolvedId =
        s.entry.from === "house"
          ? null
          : isMeUnnamed && boardEntryId
            ? boardEntryId
            : (s.entry.entryId ?? savedEntryIds[s.entry.name.trim().toLowerCase()] ?? null);
      const isMine =
        s.entry.from === "here" ||
        (resolvedId !== null && ownEntryIdSet.has(resolvedId));
      const rawName = isMeUnnamed ? (boardNickname as string) : s.entry.name;
      const displayName =
        s.entry.from !== "house" && isMine && (rawName === "You" || /^Player\s+\d+$/i.test(rawName.trim()))
          ? "You"
          : rawName;
      const isEarlier = s.entry.from === "link" || s.entry.from === "server";
      const isSender = Boolean(
        isEarlier &&
          (linkSenderEntryId !== null
            ? resolvedId === linkSenderEntryId ||
              (s.entry.from === "link" &&
                Boolean(linkSenderName) &&
                displayName.trim().toLowerCase() === linkSenderName!.trim().toLowerCase())
            : linkSenderName &&
              displayName.trim().toLowerCase() === linkSenderName.trim().toLowerCase()),
      );
      return {
        entryId: resolvedId,
        isMine,
        isHouse: s.entry.from === "house",
        name: displayName,
        dot: s.entry.from === "house" ? HOUSE_DOT : dotOf(s.entry.name),
        earlier: isEarlier,
        isSender,
        labels: pack.steps.map((_, i) => stepScoreLabel(pack, s.entry, i)),
        stepPoints: pack.steps.map((_, i) => {
          const sc = stepScore(pack, s.entry, i);
          return sc.answered === 0 ? null : sc.points;
        }),
        times: pack.steps.map((_, i) => s.entry.times[i] ?? 0),
        total: s.points,
        chance: chanceOf.get(s.entry.name) ?? null,
      };
    });
  }, [pack, board, done, dotOf, rows, savedEntryIds, ownEntryIdSet, boardNickname, boardEntryId, linkSenderName, linkSenderEntryId]);

  const line: RoastLine | null = useMemo(() => {
    if (game.phase !== "reveal") return null;
    const history = roastHistory(pack, game.index, visiblePeople, coinOn ? coin : null);
    return history[game.index] ?? null;
  }, [pack, game.phase, game.index, visiblePeople, coinOn, coin]);

  // A slider starts in the middle and a tap card with nothing tapped. The guess
  // being made belongs to one card and one turn, so a new card or a new player
  // never inherits the last one.
  const draftAt = `${card.id}:${game.turn}`;
  const draft = draftState.at === draftAt ? draftState.value : startGuess(card);
  const setDraft = useCallback((value: number) => {
    if (game.index === 0 && !isLegacyPack && (isToday || friendPick !== null)) {
      recordDailyFunnelStep("card_1_tap", { roundKey: pack.id });
    }
    setDraftState({ at: draftAt, value });
  }, [draftAt, game.index, isLegacyPack, isToday, friendPick, pack.id]);
  const ready = isValidGuess(card, draft);
  // There while a card is up to be answered. One that arrives after the card did waits for the
  // next card, so no answer moves under a finger. Signing in or out is a new start.
  const chanceUp = useRef<{ at: string; chance: ShownChance | null }>({ at: "", chance: null });
  const cardUp = game.phase === "play" && !betCheckUp ? `${authUserKey ?? ""}:${draftAt}` : "";
  if (chanceUp.current.at !== cardUp) {
    chanceUp.current = { at: cardUp, chance: cardUp ? chanceOnCard(myChances, card.id) : null };
  }
  const myChance = chanceUp.current.chance;

  // The clock for a decision starts when the card is in front of the player.
  useEffect(() => {
    if (game.phase === "play" && !betCheckUp && shownAt.current.at !== draftAt) {
      shownAt.current = { at: draftAt, time: Date.now() };
    }
  }, [game.phase, betCheckUp, draftAt]);

  // ---- actions -------------------------------------------------------------

  const addName = useCallback(() => {
    const clean = cleanDraftName(nameDraft);
    if (!clean || (!isLegacyPack && !isAllowedNicknameChars(nameDraft)) || names.length >= MAX_HERE) return;
    const taken = new Set(
      [...names, ...storedEntries.map((p) => p.name), ...game.link.map((p) => p.name), COIN_NAME, TOGETHER_NAME].map((n) => n.toLowerCase()),
    );
    // Compute before calling setNames so React StrictMode double-invoking the updater
    // never sees `taken` already mutated and appends a spurious "Ann 2".
    const nextName = uniqueName(clean, taken);
    setNames((all) =>
      all.length >= MAX_HERE || all.some((n) => n.toLowerCase() === nextName.toLowerCase())
        ? all
        : [...all, nextName],
    );
    setNameDraft("");
  }, [cleanDraftName, isLegacyPack, nameDraft, names, storedEntries, game.link]);

  const firstNameSuggestion = useMemo(() => {
    if (!auth?.isAuthenticated || !auth.user?.displayName || names.length >= MAX_HERE) {
      return null;
    }
    const firstToken = auth.user.displayName.trim().split(/\s+/)[0] ?? "";
    const candidate = cleanDraftName(firstToken);
    if (!candidate || candidate.toLowerCase() === "you") {
      return null;
    }
    if (names.some((n) => n.toLowerCase() === candidate.toLowerCase())) {
      return null;
    }
    if (cleanDraftName(nameDraft).toLowerCase() === candidate.toLowerCase()) {
      return null;
    }
    return candidate;
  }, [auth?.isAuthenticated, auth?.user?.displayName, cleanDraftName, nameDraft, names]);

  const acceptFirstNameSuggestion = useCallback(() => {
    if (!firstNameSuggestion || names.length >= MAX_HERE) return;
    const taken = new Set(
      [...names, ...storedEntries.map((p) => p.name), ...game.link.map((p) => p.name), COIN_NAME, TOGETHER_NAME].map((n) => n.toLowerCase()),
    );
    const nextName = uniqueName(firstNameSuggestion, taken);
    setNames((all) =>
      all.length >= MAX_HERE || all.some((n) => n.toLowerCase() === nextName.toLowerCase())
        ? all
        : [...all, nextName],
    );
  }, [firstNameSuggestion, names, storedEntries, game.link]);

  const start = useCallback(() => {
    if (packChangedRef.current) return;
    localInteractionGenRef.current += 1;
    const pending = cleanDraftName(nameDraft);
    if (!isLegacyPack && nameDraft.trim().length > 0 && (!pending || !isAllowedNicknameChars(nameDraft))) return;
    const taken = new Set(
      [...names, ...storedEntries.map((p) => p.name), ...game.link.map((p) => p.name), COIN_NAME, TOGETHER_NAME, "you"].map((n) => n.toLowerCase()),
    );
    const named = pending && names.length < MAX_HERE ? [...names, uniqueName(pending, taken)] : names;
    const all = named.length > 0 ? named : ["You"];
    if (named.length > 0 && named[0].toLowerCase() !== "you") {
      saveLastPlayerName(named[0]);
    }
    if (effectiveReturnStage === "first_return") setSettledOnHomeThisVisit(true);
    setNameDraft("");
    setRefusedBoardName(null);
    setBoardNameDraft("");
    setBoardNickname(null);
    boardNicknameRef.current = null;
    setBoardEntryId(null);
    boardEntryIdRef.current = null;
    setAccountPublicEntryId(null);
    accountPublicEntryIdRef.current = null;
    publicBoardContextRef.current = null;
    setPublicBoard(null);
    setBoardEntryKey(null);
    boardEntryKeyRef.current = null;
    for (const [gCode, entry] of Object.entries(groupEntriesRef.current)) {
      if (entry.ownerUid) {
        rememberOwnedGroupReceipt(entry.ownerUid, gCode, entry);
      }
    }
    setGroupEntries({});
    groupEntriesRef.current = {};
    setJoinedGroups([]);
    joinedGroupsRef.current = [];
    setSavedEntryIds({});
    const starterUid = latestAuthRef.current?.isAuthenticated
      ? (latestAuthRef.current.user?.uid || "signed-in")
      : null;
    resultOwnerUidRef.current = starterUid;
    setResultOwnerUid(starterUid);
    setRenameBusy(false);
    setRenameError(null);
    savedKeysRef.current.clear();
    autoSubmittedRef.current = null;
    setShowStartBoard(false);
    setPublicPage(1);
    setPendingJoinBoard(false);
    if (!isLegacyPack) clearLeftFailedGroup(pack.id);
    suppressAutoSubmitAfterExitRef.current = false;
    setSuppressAutoSubmitAfterExit(false);
    setSaveStatus("idle");
    setSaveError(null);
    setAdGame(startedFromAd);
    setFriendGame(fromFriend);
    setPickedInAd(false);
    if (!startedFromAd && !fromFriend && !hasAnsweredBetCheck()) {
      setBetCheckAnswer(null);
      setBetCheckStage("ask");
    } else {
      setBetCheckStage("hidden");
    }
    trackGuessGameStart({
      guess_day: pack.id,
      player_count: all.length,
      has_group: Boolean(groupCode),
      is_legacy_pack: isLegacyPack,
    });
    setGame((g) => ({ phase: "play", index: 0, turn: 0, here: all.map((n) => emptyEntry(pack, n, "here")), link: g.link }));
  }, [cleanDraftName, nameDraft, names, storedEntries, game.link, pack, groupCode, isLegacyPack, effectiveReturnStage, rememberOwnedGroupReceipt, startedFromAd, fromFriend]);

  const carryOn = useCallback(() => {
    if (!saved) return;
    const savedVersion = normalizePackVersion(saved.packVersion);
    const currentVersion = normalizePackVersion(packVersion);
    if (
      saved.packChanged ||
      (!isLegacyPack && packVersionsConflict(savedVersion, currentVersion))
    ) {
      setSaved(null);
      markPackChanged({ hideScores: true });
      return;
    }
    localInteractionGenRef.current += 1;
    playedPackVersionRef.current = savedVersion;
    if (effectiveReturnStage === "first_return") setSettledOnHomeThisVisit(true);
    if (!isLegacyPack && saved.groupCode && !groupCode) {
      setGroupCode(saved.groupCode);
      void loadBoard(saved.groupCode);
    }
    setShowStartBoard(false);
    setPublicPage(1);
    setPendingJoinBoard(false);
    if (saved.phase !== "results") {
      if (!isLegacyPack) clearLeftFailedGroup(pack.id);
      suppressAutoSubmitAfterExitRef.current = false;
      setSuppressAutoSubmitAfterExit(false);
    }
    // The saved game decides whether it is an ad visitor's, not the link it was reopened from.
    const savedAdGame = saved.betCheckBeforeCardTwo === true;
    setAdGame(savedAdGame);
    setPickedInAd(savedAdGame && saved.cardOnePickedInAd === true);
    // A game begun from the ad that promised the bots keeps the promise in a new tab, on any link and from
    // any card, and stays out of the tests. Here, because it can be left between card 5 and its score.
    if (savedAdGame && metBots && saved.phase !== "results") showPromisedBots(pack.id);
    const savedFriendGame = saved.fromFriendQuestion === true || (fromFriend && !savedAdGame);
    setFriendGame(savedFriendGame);
    if (!savedAdGame && !savedFriendGame && saved.phase === "play" && saved.index === 0 && !hasAnsweredBetCheck()) {
      setBetCheckAnswer(null);
      setBetCheckStage("ask");
    } else {
      setBetCheckStage("hidden");
    }
    setGame({ phase: saved.phase, index: saved.index, turn: saved.turn, here: saved.here, link: saved.link });
    setSaved(null);
  }, [saved, packVersion, isLegacyPack, groupCode, loadBoard, effectiveReturnStage, markPackChanged, fromFriend, metBots, pack.id]);

  const startOver = useCallback(() => {
    submitGenRef.current += 1;
    renameReqGenRef.current += 1;
    boardReqGenRef.current += 1;
    localInteractionGenRef.current += 1;
    saveInFlightRef.current = false;
    packChangedRef.current = false;
    setPackChanged(false);
    restoreVersionMismatchRef.current = false;
    setRestoreVersionMismatch(false);
    saveStatusRef.current = "idle";
    playedPackVersionRef.current = normalizePackVersion(packVersion);
    clearGame(pack.id);
    forgetAdPick();
    setPickedInAd(false);
    setSaved(null);
    setNames([]);
    setJoinedGroups([]);
    joinedGroupsRef.current = [];
    for (const [gCode, entry] of Object.entries(groupEntriesRef.current)) {
      if (entry.ownerUid) {
        rememberOwnedGroupReceipt(entry.ownerUid, gCode, entry);
      }
    }
    setGroupEntries({});
    groupEntriesRef.current = {};
    const starterUid = latestAuthRef.current?.isAuthenticated
      ? (latestAuthRef.current.user?.uid || "signed-in")
      : null;
    resultOwnerUidRef.current = starterUid;
    setResultOwnerUid(starterUid);
    setSavedEntryIds({});
    publicBoardContextRef.current = null;
    setPublicBoard(null);
    setShowStartBoard(false);
    setPublicPage(1);
    setPendingJoinBoard(false);
    savedKeysRef.current.clear();
    storedServerRowsRef.current.clear();
    lastLoadedGroupBoardRef.current = null;
    setStoredEntries([]);
    autoSubmittedRef.current = null;
    setBoardNickname(null);
    setBoardEntryId(null);
    setAccountPublicEntryId(null);
    accountPublicEntryIdRef.current = null;
    setBoardEntryKey(null);
    setRenameBusy(false);
    setRenameError(null);
    setSaveStatus("idle");
    setSaveError(null);
    setBetCheckStage("hidden");
    setBetCheckAnswer(null);
    clearFriendAnswers(pack.id);
    setKept([]);
    setGame((g) => ({ ...FRESH, link: g.link }));
  }, [pack.id, packVersion, rememberOwnedGroupReceipt]);

  const restartAfterPackChange = useCallback(() => {
    startOver();
    onPackChangedRestart?.();
  }, [startOver, onPackChangedRestart]);

  // From the results: the people who just played become "played earlier", so a
  // second group at the same table plays against the first.
  const playAgain = useCallback(() => {
    if (!isToday && !isLegacyPack) return;
    if (packChangedRef.current || restoreVersionMismatchRef.current) {
      restartAfterPackChange();
      return;
    }
    submitGenRef.current += 1;
    renameReqGenRef.current += 1;
    boardReqGenRef.current += 1;
    localInteractionGenRef.current += 1;
    saveInFlightRef.current = false;
    packChangedRef.current = false;
    setPackChanged(false);
    restoreVersionMismatchRef.current = false;
    setRestoreVersionMismatch(false);
    saveStatusRef.current = "idle";
    playedPackVersionRef.current = normalizePackVersion(packVersion);
    const prevNickname = boardNickname;
    const prevEntryId = boardEntryId;
    rememberOwnEntryIds([prevEntryId, ...game.here.map((p) => p.entryId)]);
    clearGame(pack.id);
    forgetAdPick();
    setPickedInAd(false);
    setSaved(null);
    setNames([]);
    setJoinedGroups([]);
    joinedGroupsRef.current = [];
    for (const [gCode, entry] of Object.entries(groupEntriesRef.current)) {
      if (entry.ownerUid) {
        rememberOwnedGroupReceipt(entry.ownerUid, gCode, entry);
      }
    }
    setGroupEntries({});
    groupEntriesRef.current = {};
    const starterUid = latestAuthRef.current?.isAuthenticated
      ? (latestAuthRef.current.user?.uid || "signed-in")
      : null;
    resultOwnerUidRef.current = starterUid;
    setResultOwnerUid(starterUid);
    setSavedEntryIds({});
    publicBoardContextRef.current = null;
    setPublicBoard(null);
    setShowStartBoard(false);
    setPublicPage(1);
    setPendingJoinBoard(false);
    savedKeysRef.current.clear();
    storedServerRowsRef.current.clear();
    lastLoadedGroupBoardRef.current = null;
    setStoredEntries([]);
    autoSubmittedRef.current = null;
    setBoardNickname(null);
    setBoardEntryId(null);
    setAccountPublicEntryId(null);
    accountPublicEntryIdRef.current = null;
    setBoardEntryKey(null);
    setRenameBusy(false);
    setRenameError(null);
    setSaveStatus("idle");
    setSaveError(null);
    clearFriendAnswers(pack.id);
    setKept([]);
    setGame((g) => ({
      ...FRESH,
      link: [
        ...g.link,
        ...g.here
          .filter((p) => p.guesses.some((v) => v !== null))
          .map((p) => {
            const isUnnamed = p.name.trim().toLowerCase() === "you";
            return {
              ...p,
              name: isUnnamed && prevNickname ? prevNickname : p.name,
              entryId: p.entryId ?? (isUnnamed ? (prevEntryId ?? undefined) : undefined),
              from: "link" as const,
            };
          }),
      ],
    }));
    window.scrollTo(0, 0);
  }, [isToday, isLegacyPack, boardNickname, boardEntryId, game.here, rememberOwnEntryIds, rememberOwnedGroupReceipt, pack.id, packVersion, restartAfterPackChange]);

  const answerCard = useCallback((tapped: number | null) => {
    if (tapped === null || !isValidGuess(card, tapped)) return;
    // The first answer to a friend's card stands, also when it was given in another tab while this
    // card was up. Its result has been on screen since.
    const known = game.turn === 0 ? withStoredAnswers(pack, kept) : kept;
    if (known !== kept) setKept(known);
    const guess = (game.turn === 0 ? known.find((k) => k.index === game.index)?.pick : undefined) ?? tapped;
    localInteractionGenRef.current += 1;
    const waited =
      (shownAt.current.at === draftAt ? (Date.now() - shownAt.current.time) / 1000 : 0) +
      (beforeLook.current.at === draftAt ? beforeLook.current.seconds : 0);
    const seconds = Math.max(0, Math.min(MAX_CARD_SECONDS, Math.round(waited * 10) / 10));
    if (game.turn === game.here.length - 1) {
      // One tapped in the ad was not given on this page, so it is counted as no answer here. The
      // first one that is given here is card 2's.
      const answeredInAd = pickedInAd && game.index === 0;
      if (game.index === (pickedInAd ? 1 : 0)) {
        noteFirstDayStage("card_1");
        recordFunnelStep("G", "first_card_answered");
      }
      if (game.index === 4) noteFirstDayStage("card_5");
      if (game.index === 0) {
        // A friend who opens the question a day late still answered the question they were sent.
        if (!answeredInAd && !isLegacyPack && (isToday || friendPick !== null)) {
          recordDailyFunnelStep("card_1", { roundKey: pack.id });
        }
      } else if (game.index === 1 && !isLegacyPack && isToday) {
        recordDailyFunnelStep("card_2", { roundKey: pack.id });
      } else if (game.index === 2 && !isLegacyPack && isToday) {
        recordDailyFunnelStep("card_3", { roundKey: pack.id });
      } else if (game.index === 3 && !isLegacyPack && isToday) {
        recordDailyFunnelStep("card_4", { roundKey: pack.id });
      } else if (game.index === 4 && !isLegacyPack && isToday) {
        const firstTime = recordDailyFunnelStep("card_5", { roundKey: pack.id });
        // Ruling 924: only an ad visitor who has not declined, and only then is Meta's code fetched.
        if (firstTime && isMetaAdVisit()) {
          void import("@/lib/metaSignal").then((m) => m.tellMetaCardFivePlayed()).catch(() => {});
        }
        // Drawn here, because the button under this card's result already says where it leads.
        // Someone the bots were shown to today is named them here, so they are in no test either.
        if (adFiveCards && metBots) showPromisedBots(pack.id);
        if (adFiveCards) drawVersion(AFTER_FIVE_TEST, AFTER_FIVE_VERSIONS, pack.id);
        if (adFiveCards && !toldOfBots && !keepsRecord) drawVersion(RIVALS_TEST, RIVALS_VERSIONS, pack.id);
      } else if (game.index === 5 && !isLegacyPack && isToday) {
        recordDailyFunnelStep("card_6", { roundKey: pack.id });
        if (dailyFunnelStepCounted("five_card_result", pack.id)) {
          recordDailyFunnelStep("five_card_continue", { roundKey: pack.id });
        }
      } else if (game.index === 9 && !isLegacyPack && isToday) {
        recordDailyFunnelStep("card_10", { roundKey: pack.id });
        const right =
          game.here.length === 1
            ? rightOfFirstTen(pack, game.here[0].guesses.map((v, c) => (c === game.index ? guess : v)))
            : null;
        if (right !== null) addToCrowd(pack.id, right);
      }
      // Drawn after this card's own step is counted, so every later step is one they went on to with the
      // button, or without it. Never on the first five cards.
      if (
        adGame && isToday && !isLegacyPack && !groupCode && game.here.length === 1 &&
        game.index >= pack.perRound && dareMoment(card, guess) !== null
      ) {
        drawVersion(AD_DARE_TEST, AD_DARE_VERSIONS, pack.id);
      }
      if (!answeredInAd) {
        trackGuessStepCardAnswer({
          guess_day: pack.id,
          card_index: game.index + 1,
          step_index: stepOf(pack, game.index) + 1,
          card_kind: card.kind,
          seconds_spent: seconds,
          player_count: game.here.length,
          is_legacy_pack: isLegacyPack,
        });
      }
    }
    if (game.turn >= game.here.length - 1) {
      setBetCheckAnswer(null);
    }
    setGame((g) => {
      const inStep = stepOf(pack, g.index);
      const here = g.here.map((p, i) =>
        i === g.turn
          ? {
              ...p,
              guesses: p.guesses.map((v, c) => (c === g.index ? guess : v)),
              times: p.times.map((t, s) => (s === inStep ? t + seconds : t)),
            }
          : p,
      );
      if (g.turn < g.here.length - 1) return { ...g, here, turn: g.turn + 1 };
      return { ...g, here, turn: 0, phase: "reveal" };
    });
  }, [card, draftAt, pack, kept, game.turn, game.here, game.index, isLegacyPack, isToday, friendPick, adGame, groupCode, adFiveCards, pickedInAd, toldOfBots, keepsRecord, metBots]);

  const lockIn = useCallback(() => answerCard(draft), [answerCard, draft]);

  // For an ad visitor the tap is the answer, and so it is on the one card a friend sent. A slider
  // still needs its button, and so does a phone being passed around.
  const answersInOneTap =
    (adGame || (friendGame && game.index === 0)) && isTap(card) && game.here.length === 1;
  const answerInOneTap = useCallback((value: number) => {
    // The second half of a double tap on "Next card" must not answer the card it brought up.
    const justUp = shownAt.current.at !== draftAt || Math.abs(Date.now() - shownAt.current.time) < DOUBLE_TAP_MS;
    if (game.index > 0 && justUp) return;
    setDraft(value);
    oneTapAnsweredAt.current = Date.now();
    answerCard(value);
  }, [answerCard, draftAt, game.index, setDraft]);

  // One may have been answered in another tab since this game was opened.
  useEffect(() => {
    if (game.phase === "play") setKept((now) => withStoredAnswers(pack, now));
  }, [game.phase, game.index, pack]);

  // The card a friend sent, already answered: its result comes up without asking again. With more
  // people on the phone the answer is the first one's, and the others still take their turns.
  const keptPick =
    game.phase === "play" && game.turn === 0 && game.here[0]?.guesses[game.index] === null
      ? kept.find((answer) => answer.index === game.index)?.pick ?? null
      : null;
  useEffect(() => {
    if (keptPick === null) return;
    // The second half of a double tap on "Next card" must not skip past the result.
    oneTapAnsweredAt.current = Date.now();
    answerCard(keptPick);
  }, [keptPick, answerCard]);
  // The ad's visitor has tapped already. Their card 1 is never drawn with nothing tapped on it.
  const openingOnAdResult = pickedInAd && keptPick !== null;

  const voteKey = useCallback((cardId: string, target: CardRatingTarget) => `${pack.id}:${cardId}:${target}`, [pack.id]);

  useEffect(() => {
    if (isLegacyPack) return;
    void flushPendingCardRatings(pack.id);
  }, [isLegacyPack, pack.id]);

  const submitRating = useCallback(
    (cardId: string, target: CardRatingTarget, vote: CardRatingVote) => {
      const k = voteKey(cardId, target);
      if (cardVotes[k] || loadCardVote(pack.id, cardId, target)) return;
      setCardVotes((prev) => ({ ...prev, [k]: vote }));
      if (isLegacyPack) {
        saveCardVote(pack.id, cardId, target, vote);
        return;
      }
      void submitCardRating({ day: pack.id, cardId, target, vote })
        .then(() => {
          saveCardVote(pack.id, cardId, target, vote);
          clearFailedCardRating(pack.id, cardId, target);
        })
        .catch(() => {
          enqueueFailedCardRating({ day: pack.id, cardId, target, vote });
        });
    },
    [cardVotes, isLegacyPack, pack.id, voteKey],
  );

  const submitDownReason = useCallback(
    (cardId: string, reason: CardDownReason) => {
      const k = voteKey(cardId, "card");
      if (cardDownReasons[k] || loadCardDownReason(pack.id, cardId) || dismissedDownCards[k]) return;
      saveCardVote(pack.id, cardId, "card", "down");
      saveCardDownReason(pack.id, cardId, reason);
      setDismissedDownCards((prev) => ({ ...prev, [k]: true }));
      setCardDownReasons((prev) => ({ ...prev, [k]: reason }));
      if (isLegacyPack) {
        return;
      }
      void submitCardRating({ day: pack.id, cardId, target: "card", vote: "down", reason })
        .then(() => {
          clearFailedCardRating(pack.id, cardId, "card");
        })
        .catch(() => {
          enqueueFailedCardRating({ day: pack.id, cardId, target: "card", vote: "down", reason });
        });
    },
    [cardDownReasons, dismissedDownCards, isLegacyPack, pack.id, voteKey],
  );

  const recordAllFifteenFinished = useCallback(() => {
    const primary = game.here[0];
    const scorePoints = primary ? totalPoints(pack, primary) : 0;
    const totalSeconds = primary ? Math.round(primary.times.reduce((sum, t) => sum + t, 0)) : 0;
    justFinishedRef.current = true;
    recordFunnelStep("G", "all_fifteen_finished", { flushImmediately: true });
    noteFirstDayStage("finish");
    if (!isLegacyPack && isToday) {
      recordDailyFunnelStep("card_15_finish", { roundKey: pack.id });
    }
    trackGuessGameFinish({
      guess_day: pack.id,
      total_cards: total,
      total_seconds: totalSeconds,
      score_points: scorePoints,
      player_count: game.here.length,
      has_group: Boolean(groupCode),
      is_legacy_pack: isLegacyPack,
    });
  }, [total, game.here, pack, groupCode, isLegacyPack, isToday]);

  const next = useCallback(
    (rating: number) => {
      // The second half of a double tap on the answer must not skip past the result.
      if (Math.abs(Date.now() - oneTapAnsweredAt.current) < DOUBLE_TAP_MS) return;
      localInteractionGenRef.current += 1;
      if (game.index + 1 === pack.perRound) {
        recordFunnelStep("G", "easy_finished", { flushImmediately: true });
      }
      if (adFiveCards && isToday) {
        // The line about tomorrow is on the score's own screen. Someone who gets the bar may never open
        // that, so they stay out. Only when there is something to say, so that both halves could have seen
        // it, and only on a browser's first day, the one day whose return is counted. So each version's
        // score screens are what its returns are divided by.
        if (!adScoreInBar && isFirstDay() && nextBotsLine(pack.id, nextBots, total) !== null) {
          drawVersion(TOMORROW_TEST, TOMORROW_VERSIONS, pack.id);
          const shown = countedVersion(TOMORROW_TEST, pack.id);
          if (shown !== null) noteFirstDayTomorrow(pack.id, shown);
        }
        recordDailyFunnelStep("five_card_result", { roundKey: pack.id });
      }
      if (game.index + 1 >= total) {
        if (!isLegacyPack) clearLeftFailedGroup(pack.id);
        suppressAutoSubmitAfterExitRef.current = false;
        setSuppressAutoSubmitAfterExit(false);
        recordAllFifteenFinished();
      }
      setGame((g) => {
        const here = g.here.map((p, i) => (i === 0 && rating > 0 ? { ...p, ratings: p.ratings.map((v, c) => (c === g.index ? rating : v)) } : p));
        if (g.index + 1 >= total) return { ...g, here, phase: "results" };
        if ((g.index + 1) % pack.perRound === 0 && !(adFiveCards && adScoreInBar)) return { ...g, here, phase: "round" };
        return { ...g, here, index: g.index + 1, phase: "play", turn: 0 };
      });
      window.scrollTo(0, 0);
    },
    [game.index, pack.perRound, total, recordAllFifteenFinished, adFiveCards, adScoreInBar, isToday, nextBots],
  );

  /** From the bar above card 6 to the five-card score's own screen. Its button leads back to card 6. */
  const openFiveCardScore = useCallback(() => {
    if (!adScoreBarUp) return;
    localInteractionGenRef.current += 1;
    // Only the time spent on the score is not time spent on card 6.
    beforeLook.current = {
      at: draftAt,
      seconds:
        (beforeLook.current.at === draftAt ? beforeLook.current.seconds : 0) +
        (shownAt.current.at === draftAt ? Math.max(0, (Date.now() - shownAt.current.time) / 1000) : 0),
    };
    shownAt.current = { at: "", time: 0 };
    setGame((g) => ({ ...g, index: pack.perRound - 1, phase: "round", turn: 0 }));
    window.scrollTo(0, 0);
  }, [adScoreBarUp, draftAt, pack.perRound]);

  const leaveRound = useCallback(() => {
    localInteractionGenRef.current += 1;
    if (game.index + 1 >= total) {
      if (!isLegacyPack) clearLeftFailedGroup(pack.id);
      suppressAutoSubmitAfterExitRef.current = false;
      setSuppressAutoSubmitAfterExit(false);
      recordAllFifteenFinished();
    }
    setGame((g) => {
      if (g.index + 1 >= total) return { ...g, phase: "results" };
      return { ...g, index: g.index + 1, phase: "play", turn: 0 };
    });
    window.scrollTo(0, 0);
  }, [total, game.index, recordAllFifteenFinished]);

  useEffect(() => {
    if (game.phase !== "results") {
      resultsBoardTrackedRef.current = false;
      return;
    }
    if (resultsBoardTrackedRef.current) return;
    resultsBoardTrackedRef.current = true;
    const boardTrigger = justFinishedRef.current ? "after_finish" : "revisit";
    justFinishedRef.current = false;
    trackGuessBoardOpen({
      guess_day: pack.id,
      board_surface: "results",
      board_trigger: boardTrigger,
      has_group: Boolean(groupCodeRef.current),
      is_legacy_pack: isLegacyPack,
    });
  }, [game.phase, pack.id, isLegacyPack]);

  const isResultOwnerMismatchForCurrentAuth = useCallback((): boolean => {
    const currentAuth = latestAuthRef.current;
    if (currentAuth?.isLoading && resultOwnerUidRef.current !== null) return true;
    const currentOwnerUid = currentAuth?.isAuthenticated
      ? (currentAuth.user?.uid || "signed-in")
      : null;
    return (
      resultOwnerUidRef.current !== null &&
      resultOwnerUidRef.current !== currentOwnerUid &&
      (currentOwnerUid !== null || hydratedFromAccountRef.current)
    );
  }, []);

  const submitFinishedPlayers = useCallback(
    async (
      code: string,
      herePlayers: PlayerEntry[],
      conflictReplacement?: { oldName: string; newName: string },
    ) => {
      if (saveInFlightRef.current || saveStatusRef.current === "pack_changed") return;
      if (isResultOwnerMismatchForCurrentAuth()) {
        return;
      }
      const startOwnerUid = latestAuthRef.current?.isAuthenticated
        ? (latestAuthRef.current.user?.uid || "signed-in")
        : null;
      const reqGen = ++submitGenRef.current;
      const complete = herePlayers.filter(
        (p) => p.guesses.length === pack.cards.length && p.guesses.every((g) => typeof g === "number"),
      );
      if (complete.length === 0) return;

      const codeSavedEntry = groupEntriesRef.current[code];
      const codeAlreadyJoined = joinedGroupsRef.current.includes(code);
      const answersMatch = (guessesA: (number | null)[], guessesB?: (number | null)[]): boolean =>
        Boolean(
          guessesB &&
            guessesA.length === guessesB.length &&
            guessesA.every((val, idx) => typeof val === "number" && val === guessesB[idx]),
        );
      const playerAnswers = (entry: PlayerEntry): number[] =>
        entry.guesses.map((g) => (typeof g === "number" ? g : 0));
      const playerRoundedTimes = (entry: PlayerEntry): number[] =>
        pack.steps.map((_, s) =>
          Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(entry.times[s] ?? 0))),
        );
      const timesMatch = (entry: PlayerEntry, targetTimes: number[]): boolean =>
        pack.steps.every(
          (_, s) =>
            Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(entry.times[s] ?? 0))) ===
            targetTimes[s],
        );

      let adoptedUnnamed: { entry: PlayerEntry; answers: number[]; roundedTimes: number[] } | null = null;

      const unsaved = complete.filter((p) => {
        const isConflictTarget = Boolean(conflictReplacement && p.name === conflictReplacement.oldName);
        const targetName = isConflictTarget ? conflictReplacement!.newName : p.name;
        const key = targetName.toLowerCase();
        const perGroupKey = `${code}:${key}`;
        if (savedKeysRef.current.has(perGroupKey)) return false;
        const isUnnamed = !isConflictTarget && p.name.trim().toLowerCase() === "you";
        const isPrimary = p === gameRef.current.here[0];
        const effectiveEntryId = isUnnamed
          ? isPrimary
            ? (codeSavedEntry?.entryId ?? (groupCodeRef.current === code ? boardEntryIdRef.current : null))
            : null
          : p.entryId;
        const effectiveNickname = isUnnamed
          ? isPrimary
            ? (codeSavedEntry?.nickname ?? (groupCodeRef.current === code ? boardNicknameRef.current : null))
            : null
          : p.name;
        if (
          isUnnamed &&
          isPrimary &&
          (codeAlreadyJoined || Boolean(codeSavedEntry?.entryId)) &&
          (!codeSavedEntry?.answers || answersMatch(p.guesses, codeSavedEntry.answers))
        ) {
          savedKeysRef.current.add(perGroupKey);
          return false;
        }
        const savedPlayerEntryId =
          !isUnnamed && !isConflictTarget ? codeSavedEntry?.playerEntryIds?.[key] : undefined;
        if (
          typeof savedPlayerEntryId === "number" &&
          Number.isInteger(savedPlayerEntryId) &&
          savedPlayerEntryId > 0 &&
          (!codeSavedEntry?.answers ||
            key !== gameRef.current.here[0]?.name.trim().toLowerCase() ||
            answersMatch(p.guesses, codeSavedEntry.answers))
        ) {
          savedKeysRef.current.add(perGroupKey);
          return false;
        }
        const pAnswers = playerAnswers(p);
        const pTimes = playerRoundedTimes(p);
        const alreadyStored = storedEntries.find((s) => {
          if (effectiveEntryId) {
            return s.entryId === effectiveEntryId;
          }
          const targetNick = isUnnamed ? effectiveNickname : key;
          if (!targetNick) return false;
          return s.name.toLowerCase() === targetNick.toLowerCase() && timesMatch(s, pTimes);
        });
        if (
          !isConflictTarget &&
          alreadyStored &&
          alreadyStored.guesses.every((val, idx) => val === p.guesses[idx]) &&
          !storedEntryConflictsWithLocal(alreadyStored, p)
        ) {
          const matchedStoredId =
            typeof alreadyStored.entryId === "number" && alreadyStored.entryId > 0
              ? alreadyStored.entryId
              : null;
          if (matchedStoredId) {
            const prevGroupMeta = groupEntriesRef.current[code];
            const firstHere = gameRef.current.here[0];
            const primaryNameKey = firstHere?.name.trim().toLowerCase() ?? "";
            const isPrimaryMatch =
              p === firstHere || (primaryNameKey.length > 0 && key === primaryNameKey);
            const nextPlayerEntryIds: Record<string, number> = {
              ...(prevGroupMeta?.playerEntryIds ?? {}),
              [key]: matchedStoredId,
            };
            const nextGroupMeta: SavedGroupBoardEntry = {
              entryId: isPrimaryMatch ? matchedStoredId : (prevGroupMeta?.entryId ?? null),
              entryKey: prevGroupMeta?.entryKey ?? (isPrimaryMatch ? boardEntryKeyRef.current : null),
              nickname: isPrimaryMatch ? alreadyStored.name : (prevGroupMeta?.nickname ?? ""),
              ...(isPrimaryMatch
                ? { answers: pAnswers }
                : prevGroupMeta?.answers
                  ? { answers: prevGroupMeta.answers }
                  : {}),
              playerEntryIds: nextPlayerEntryIds,
              ...(startOwnerUid ? { ownerUid: startOwnerUid } : {}),
            };
            const nextGroupEntries = withSavedGroupBoardEntry(groupEntriesRef.current, code, nextGroupMeta);
            groupEntriesRef.current = nextGroupEntries;
            setGroupEntries(nextGroupEntries);
            if (isPrimaryMatch) {
              setBoardEntryId(matchedStoredId);
              boardEntryIdRef.current = matchedStoredId;
              setBoardNickname(alreadyStored.name);
              boardNicknameRef.current = alreadyStored.name;
            }
            rememberOwnEntryIds([matchedStoredId]);
            setSavedEntryIds((prev) =>
              prev[key] === matchedStoredId ? prev : { ...prev, [key]: matchedStoredId },
            );
          }
          savedKeysRef.current.add(perGroupKey);
          return false;
        }
        if (
          isUnnamed &&
          !effectiveEntryId &&
          !effectiveNickname &&
          !hydratedFromAccountRef.current
        ) {
          const explicitOwnSub = loadSavedDailySubmission(
            pack.id,
            buildDailySubmissionFingerprint(pAnswers, pTimes, playedPackVersionRef.current),
            startOwnerUid ?? null,
          );
          const sameGameStored =
            explicitOwnSub?.groupCode === code
              ? storedEntries.find(
                  (s) =>
                    (explicitOwnSub.entryId ? s.entryId === explicitOwnSub.entryId : true) &&
                    answersMatch(p.guesses, s.guesses) &&
                    timesMatch(s, pTimes) &&
                    !storedEntryConflictsWithLocal(s, p),
                )
              : undefined;
          if (sameGameStored) {
            adoptedUnnamed = { entry: sameGameStored, answers: pAnswers, roundedTimes: pTimes };
            savedKeysRef.current.add(perGroupKey);
            return false;
          }
        }
        return true;
      });
      if (unsaved.length === 0) {
        if (adoptedUnnamed) {
          const { entry: matchedStored, answers, roundedTimes } = adoptedUnnamed as {
            entry: PlayerEntry;
            answers: number[];
            roundedTimes: number[];
          };
          const adoptedId = matchedStored.entryId ?? null;
          const adoptedNick = matchedStored.name;
          const prevGroupMeta = groupEntriesRef.current[code];
          const sameGroupStoredKey =
            prevGroupMeta && (prevGroupMeta.entryId === null || adoptedId === null || prevGroupMeta.entryId === adoptedId)
              ? prevGroupMeta.entryKey
              : null;
          const sameActiveGroupKey =
            groupCodeRef.current === code &&
            (boardEntryIdRef.current === null || adoptedId === null || boardEntryIdRef.current === adoptedId)
              ? boardEntryKeyRef.current
              : null;
          const preservedKey = sameGroupStoredKey ?? sameActiveGroupKey ?? null;
          const nextGroupEntries = withSavedGroupBoardEntry(groupEntriesRef.current, code, {
            entryId: adoptedId,
            entryKey: preservedKey,
            nickname: adoptedNick,
            answers,
          });
          groupEntriesRef.current = nextGroupEntries;
          setGroupEntries(nextGroupEntries);
          setBoardNickname(adoptedNick);
          boardNicknameRef.current = adoptedNick;
          setBoardEntryId(adoptedId);
          boardEntryIdRef.current = adoptedId;
          setBoardEntryKey(preservedKey);
          boardEntryKeyRef.current = preservedKey;
          if (adoptedId) {
            rememberOwnEntryIds([adoptedId]);
            setSavedEntryIds((prev) => ({
              ...prev,
              you: adoptedId,
              [adoptedNick.trim().toLowerCase()]: adoptedId,
            }));
          }
          saveSavedDailySubmission(pack.id, {
            fingerprint: buildDailySubmissionFingerprint(answers, roundedTimes, playedPackVersionRef.current),
            groupCode: code,
            entryId: adoptedId,
            nickname: adoptedNick,
            ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
            ownerUid: startOwnerUid ?? null,
          });
        }
        const nextJoined = joinedGroupsRef.current.includes(code)
          ? joinedGroupsRef.current
          : [...joinedGroupsRef.current, code];
        if (!joinedGroupsRef.current.includes(code)) {
          joinedGroupsRef.current = nextJoined;
          setJoinedGroups(nextJoined);
        }
        if (adoptedUnnamed && !isLegacyPack && gameRef.current.phase === "results") {
          saveGame({
            packId: pack.id,
            ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
            groupCode: code,
            joinedGroups: nextJoined,
            groupEntries: groupEntriesRef.current,
            ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
            ...(resultOwnerUidRef.current ? { resultOwnerUid: resultOwnerUidRef.current } : {}),
            boardNickname: boardNicknameRef.current,
            boardEntryId: boardEntryIdRef.current,
            boardEntryKey: boardEntryKeyRef.current,
            linkSenderName,
            linkSenderEntryId,
            ...gameRef.current,
          });
        }
        setPendingJoinBoard(false);
        setSaveStatus("saved");
        return;
      }

      const startRecoveryGen = boardRecoveryGenRef.current;
      const playerRecoveredByRead = (playerKey: string) =>
        boardRecoveryGenRef.current !== startRecoveryGen &&
        savedKeysRef.current.has(`${code}:${playerKey}`);
      saveInFlightRef.current = true;
      inFlightSaveOwnerRef.current = startOwnerUid;
      setSaveStatus("saving");
      setSaveError(null);
      const getPrimarySubmitToken = async (): Promise<string | null> => {
        if (!startOwnerUid) return null;
        const live = latestAuthRef.current;
        if (!live?.isAuthenticated) return null;
        if ((live.user?.uid || "signed-in") !== startOwnerUid) return null;
        if (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== startOwnerUid) return null;
        if (reqGen !== submitGenRef.current) return null;
        const tok = await live.getToken().catch(() => null);
        const after = latestAuthRef.current;
        if (!after?.isAuthenticated) return null;
        if ((after.user?.uid || "signed-in") !== startOwnerUid) return null;
        if (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== startOwnerUid) return null;
        if (reqGen !== submitGenRef.current) return null;
        const trimmed = typeof tok === "string" ? tok.trim() : "";
        return trimmed || null;
      };
      try {
        for (const player of unsaved) {
          const isReplacement = Boolean(conflictReplacement && player.name === conflictReplacement.oldName);
          const isPrimarySlot = herePlayers.indexOf(player) === 0;
          const isUnnamed = !isReplacement && isPrimarySlot && player.name.trim().toLowerCase() === "you";
          const roundedTimes = pack.steps.map((_, s) =>
            Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(player.times[s] ?? 0))),
          );
          const answers = player.guesses.map((g) => (typeof g === "number" ? g : 0));

          if (isUnnamed) {
            const existingGroupEntry = groupEntriesRef.current[code];
            const taken = new Set(
              [
                ...storedEntries.map((p) => p.name),
                ...game.link.map((p) => p.name),
                COIN_NAME,
                TOGETHER_NAME,
                "you",
              ].map((n) => n.toLowerCase()),
            );
            const liveAuth = latestAuthRef.current;
            const rawSignedInName =
              liveAuth?.isAuthenticated && liveAuth.user?.displayName
                ? liveAuth.user.displayName.trim()
                : "";
            const reservedNames = new Set(["you", COIN_NAME.toLowerCase(), TOGETHER_NAME.toLowerCase()]);
            const signedInDefaultName = (() => {
              if (!rawSignedInName || rawSignedInName.includes("@")) return null;
              const normalizedFull = rawSignedInName
                .replace(/[\x00-\x1f\x7f]+/g, " ")
                .normalize("NFC")
                .replace(/[’‘ʼ]/g, "'")
                .replace(/\s+/g, " ")
                .trim();
              if (!normalizedFull || reservedNames.has(normalizedFull.toLowerCase())) return null;
              const firstToken = normalizedFull.split(/\s+/)[0] ?? "";
              if (!firstToken) return null;
              const allCharsAllowed = Array.from(firstToken).every(
                (ch) => ch === " " || ch === "." || ch === "'" || ch === "-" || isAllowedNicknameChars(ch),
              );
              if (!allCharsAllowed) return null;
              const cleaned = cleanDailyNickname(firstToken);
              if (!cleaned || !isAllowedNicknameChars(cleaned)) return null;
              if (reservedNames.has(cleaned.toLowerCase())) return null;
              return cleaned;
            })();
            const priorExplicitNick = (existingGroupEntry?.nickname ?? boardNicknameRef.current ?? "").trim();
            let usingInferredSignedInName = false;
            let candidateNick: string;
            if (priorExplicitNick && !taken.has(priorExplicitNick.toLowerCase())) {
              candidateNick = priorExplicitNick;
            } else if (signedInDefaultName && !taken.has(signedInDefaultName.toLowerCase())) {
              candidateNick = signedInDefaultName;
              usingInferredSignedInName = true;
            } else {
              candidateNick = pickAvailableDefaultBoardName(
                priorExplicitNick || loadOrCreateDeviceDefaultPlayerName(),
                taken,
              );
            }
            let savedOk = false;
            for (let attempt = 0; attempt < 5; attempt += 1) {
              try {
                const resp = await submitGroupEntry(
                  code,
                  {
                    day: pack.id,
                    nickname: candidateNick,
                    answers,
                    step_times: roundedTimes,
                    ...(playedPackVersionRef.current ? { pack_version: playedPackVersionRef.current } : {}),
                  },
                  startOwnerUid ? { getToken: getPrimarySubmitToken } : undefined,
                );
                const completionOwnerUid = latestAuthRef.current?.isAuthenticated
                  ? (latestAuthRef.current.user?.uid || "signed-in")
                  : null;
                if (
                  reqGen !== submitGenRef.current ||
                  completionOwnerUid !== startOwnerUid
                ) {
                  return;
                }
                if (playerRecoveredByRead("you")) {
                  savedOk = true;
                  break;
                }
                const respVersion = normalizePackVersion(resp.pack_version);
                const matched =
                  resp.entries.find((e) => typeof resp.entry_id === "number" && e.entry_id === resp.entry_id) ??
                  resp.entries.find((e) => e.nickname.toLowerCase() === candidateNick.toLowerCase());
                if (
                  packVersionsConflict(playedPackVersionRef.current, respVersion) ||
                  (Boolean(playedPackVersionRef.current || respVersion) &&
                    matched &&
                    boardEntryDisagrees(
                      pack,
                      matched,
                      answers,
                      totalPoints(pack, player),
                      pack.steps.map((_, s) => stepScore(pack, player, s).points),
                    ))
                ) {
                  markPackChanged({ hideScores: true });
                  return;
                }
                lastLoadedGroupBoardRef.current = {
                  groupCode: code,
                  entries: resp.entries,
                  packVersion: respVersion,
                };
                applyStoredBoardResponse(resp.entries, resp.pack_version);
                const finalNick = matched?.nickname ?? candidateNick;
                const finalId = resp.entry_id ?? matched?.entry_id ?? null;
                const incomingKey =
                  typeof resp.entry_key === "string" && resp.entry_key.trim() ? resp.entry_key.trim() : null;
                const prevGroupMeta = groupEntriesRef.current[code];
                const alreadyOwnedId = Boolean(
                  finalId &&
                    (prevGroupMeta?.entryId === finalId ||
                      Object.values(prevGroupMeta?.playerEntryIds ?? {}).includes(finalId) ||
                      (groupCodeRef.current === code && boardEntryIdRef.current === finalId)),
                );
                const returnedDifferentNickname = Boolean(
                  matched?.nickname &&
                    matched.nickname.trim().toLowerCase() !== candidateNick.trim().toLowerCase(),
                );
                const unverifiedDuplicateReceipt = Boolean(
                  !incomingKey &&
                    finalId &&
                    !alreadyOwnedId &&
                    (returnedDifferentNickname || !matched),
                );
                if (unverifiedDuplicateReceipt) {
                  setSaveStatus("error");
                  setSaveError(
                    "Could not confirm a separate board row for your game with the exact same answers and timing. Try saving again.",
                  );
                  return;
                }
                const sameGroupStoredKey =
                  prevGroupMeta && (prevGroupMeta.entryId === null || finalId === null || prevGroupMeta.entryId === finalId)
                    ? prevGroupMeta.entryKey
                    : null;
                const sameActiveGroupKey =
                  groupCodeRef.current === code &&
                  (boardEntryIdRef.current === null || finalId === null || boardEntryIdRef.current === finalId)
                    ? boardEntryKeyRef.current
                    : null;
                const preservedKey = incomingKey ?? sameGroupStoredKey ?? sameActiveGroupKey ?? null;
                const nextPlayerEntryIds: Record<string, number> = {
                  ...(prevGroupMeta?.playerEntryIds ?? {}),
                  ...(finalId ? { you: finalId } : {}),
                };
                const nextGroupMeta: SavedGroupBoardEntry = {
                  entryId: finalId,
                  entryKey: preservedKey,
                  nickname: finalNick,
                  answers,
                  ...(Object.keys(nextPlayerEntryIds).length > 0 ? { playerEntryIds: nextPlayerEntryIds } : {}),
                  ...(startOwnerUid ? { ownerUid: startOwnerUid } : {}),
                };
                const nextGroupEntries = withSavedGroupBoardEntry(groupEntriesRef.current, code, nextGroupMeta);
                groupEntriesRef.current = nextGroupEntries;
                setGroupEntries(nextGroupEntries);
                if (startOwnerUid) {
                  rememberOwnedGroupReceipt(startOwnerUid, code, nextGroupMeta);
                }
                recordConfirmedPrimaryGroupSubmission({
                  ownerUid: startOwnerUid,
                  groupCode: code,
                  entryId: finalId,
                  nickname: finalNick,
                  answers,
                  stepTimes: roundedTimes,
                  packVersion: playedPackVersionRef.current,
                });
                setBoardNickname(finalNick);
                boardNicknameRef.current = finalNick;
                setBoardEntryId(finalId);
                boardEntryIdRef.current = finalId;
                setBoardEntryKey(preservedKey);
                boardEntryKeyRef.current = preservedKey;
                const nextJoined =
                  complete.length <= 1
                    ? joinedGroupsRef.current.includes(code)
                      ? joinedGroupsRef.current
                      : [...joinedGroupsRef.current, code]
                    : joinedGroupsRef.current;
                joinedGroupsRef.current = nextJoined;
                setJoinedGroups(nextJoined);
                saveSavedDailySubmission(pack.id, {
                  fingerprint: buildDailySubmissionFingerprint(answers, roundedTimes, playedPackVersionRef.current),
                  groupCode: code,
                  entryId: finalId,
                  nickname: finalNick,
                  ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
                  ownerUid: startOwnerUid ?? null,
                });
                if (finalId) {
                  localInteractionGenRef.current += 1;
                  rememberOwnEntryIds([finalId]);
                  setSavedEntryIds((prev) => ({
                    ...prev,
                    you: finalId,
                    [finalNick.trim().toLowerCase()]: finalId,
                  }));
                  const nextHere = gameRef.current.here.map((p, idx) =>
                    idx === 0 ? { ...p, entryId: finalId } : p,
                  );
                  gameRef.current = { ...gameRef.current, here: nextHere };
                  setGame((g) => ({
                    ...g,
                    here: g.here.map((p, idx) => (idx === 0 ? { ...p, entryId: finalId } : p)),
                  }));
                }
                if (!isLegacyPack && gameRef.current.phase === "results") {
                  saveGame({
                    packId: pack.id,
                    ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
                    groupCode: code,
                    joinedGroups: nextJoined,
                    groupEntries: nextGroupEntries,
                    ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
                    ...(resultOwnerUidRef.current ? { resultOwnerUid: resultOwnerUidRef.current } : {}),
                    boardNickname: finalNick,
                    boardEntryId: finalId,
                    boardEntryKey: preservedKey,
                    linkSenderName,
                    linkSenderEntryId,
                    ...gameRef.current,
                  });
                }
                savedKeysRef.current.add(`${code}:you`);
                savedOk = true;
                break;
              } catch (err) {
                const errOwnerUid = latestAuthRef.current?.isAuthenticated
                  ? (latestAuthRef.current.user?.uid || "signed-in")
                  : null;
                if (
                  reqGen !== submitGenRef.current ||
                  errOwnerUid !== startOwnerUid
                ) {
                  return;
                }
                if (isDailyPackChangedError(err)) {
                  markPackChanged();
                  return;
                }
                if (playerRecoveredByRead("you")) {
                  savedOk = true;
                  break;
                }
                if (err instanceof GuessApiError && err.status === 409 && attempt < 4) {
                  taken.add(candidateNick.toLowerCase());
                  candidateNick = pickAvailableDefaultBoardName(
                    usingInferredSignedInName ? loadOrCreateDeviceDefaultPlayerName() : candidateNick,
                    taken,
                  );
                  usingInferredSignedInName = false;
                  continue;
                }
                setSaveStatus("error");
                setSaveError(readerSafeBoardError(err, "Could not save your finished game right now."));
                return;
              }
            }
            if (!savedOk) {
              setSaveStatus("error");
              setSaveError("Could not save your finished game right now.");
              return;
            }
            continue;
          }

          const isReplacementTarget = Boolean(conflictReplacement && player.name === conflictReplacement.oldName);
          const submittedNick = isReplacementTarget ? conflictReplacement!.newName : player.name;
          const submittedKey = submittedNick.trim().toLowerCase();
          try {
            const resp = await submitGroupEntry(
              code,
              {
                day: pack.id,
                nickname: submittedNick,
                answers,
                step_times: roundedTimes,
                ...(playedPackVersionRef.current ? { pack_version: playedPackVersionRef.current } : {}),
              },
              isPrimarySlot && startOwnerUid ? { getToken: getPrimarySubmitToken } : undefined,
            );
            const completionOwnerUid = latestAuthRef.current?.isAuthenticated
              ? (latestAuthRef.current.user?.uid || "signed-in")
              : null;
            if (
              reqGen !== submitGenRef.current ||
              completionOwnerUid !== startOwnerUid
            ) {
              return;
            }
            if (playerRecoveredByRead(submittedKey)) {
              continue;
            }
            const respVersion = normalizePackVersion(resp.pack_version);
            const matched =
              resp.entries.find((e) => typeof resp.entry_id === "number" && e.entry_id === resp.entry_id) ??
              resp.entries.find((e) => e.nickname.toLowerCase() === submittedKey);
            if (
              packVersionsConflict(playedPackVersionRef.current, respVersion) ||
              (Boolean(playedPackVersionRef.current || respVersion) &&
                matched &&
                boardEntryDisagrees(
                  pack,
                  matched,
                  answers,
                  totalPoints(pack, player),
                  pack.steps.map((_, s) => stepScore(pack, player, s).points),
                ))
            ) {
              markPackChanged({ hideScores: true });
              return;
            }
            applyStoredBoardResponse(resp.entries, resp.pack_version);
            const matchedEntryId =
              matched &&
              typeof matched.entry_id === "number" &&
              matched.entry_id > 0 &&
              Array.isArray(matched.answers) &&
              matched.answers.length === answers.length &&
              matched.answers.every((val, idx) => val === answers[idx])
                ? matched.entry_id
                : null;
            const savedEntryId =
              typeof resp.entry_id === "number" && resp.entry_id > 0 ? resp.entry_id : matchedEntryId;
            if (savedEntryId) {
              const prevMetaForReuse = groupEntriesRef.current[code];
              const existingIdsForCode = prevMetaForReuse?.playerEntryIds ?? {};
              const oldReplaceKey = isReplacementTarget ? player.name.trim().toLowerCase() : "";
              const assignedToOtherSavedKey = Object.entries(existingIdsForCode).some(
                ([existingKey, existingId]) =>
                  existingId === savedEntryId &&
                  existingKey !== submittedKey &&
                  (!oldReplaceKey || existingKey !== oldReplaceKey),
              );
              const assignedToOtherHerePlayer = gameRef.current.here.some((p) => {
                const otherKey = p.name.trim().toLowerCase();
                return (
                  p !== player &&
                  otherKey !== submittedKey &&
                  (!oldReplaceKey || otherKey !== oldReplaceKey) &&
                  p.entryId === savedEntryId
                );
              });
              const returnedDifferentNickname = Boolean(
                matched?.nickname &&
                  matched.nickname.trim().toLowerCase() !== submittedKey,
              );
              const primaryIdCollides =
                !isReplacementTarget &&
                prevMetaForReuse?.entryId === savedEntryId &&
                Boolean(
                  prevMetaForReuse?.nickname &&
                    prevMetaForReuse.nickname.trim().toLowerCase() !== submittedKey,
                );
              const namedIncomingKey =
                typeof resp.entry_key === "string" && resp.entry_key.trim() ? resp.entry_key.trim() : null;
              const namedAlreadyOwnedId = Boolean(
                prevMetaForReuse?.entryId === savedEntryId ||
                  Object.values(existingIdsForCode).includes(savedEntryId) ||
                  (groupCodeRef.current === code && boardEntryIdRef.current === savedEntryId),
              );
              const namedUnverifiedDuplicateReceipt = Boolean(
                !namedIncomingKey && !namedAlreadyOwnedId && !matched,
              );
              if (
                assignedToOtherSavedKey ||
                assignedToOtherHerePlayer ||
                primaryIdCollides ||
                returnedDifferentNickname ||
                namedUnverifiedDuplicateReceipt
              ) {
                setSaveStatus("error");
                setSaveError(
                  "Could not confirm a separate board row for every player with the exact same answers and timing. Try saving again.",
                );
                return;
              }
              saveSavedDailySubmission(pack.id, {
                fingerprint: buildDailySubmissionFingerprint(answers, roundedTimes, playedPackVersionRef.current),
                groupCode: code,
                entryId: savedEntryId,
                nickname: submittedNick,
                ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
                ownerUid: startOwnerUid ?? null,
              });
              rememberOwnEntryIds([savedEntryId]);
              setSavedEntryIds((prev) =>
                prev[submittedKey] === savedEntryId ? prev : { ...prev, [submittedKey]: savedEntryId },
              );
              const prevGroupMeta = groupEntriesRef.current[code];
              const primaryNameKey = gameRef.current.here[0]?.name.trim().toLowerCase() ?? "";
              const isPrimaryPlayer = gameRef.current.here[0]
                ? player === gameRef.current.here[0] ||
                  (primaryNameKey.length > 0 && player.name.trim().toLowerCase() === primaryNameKey)
                : false;
              const nextPlayerEntryIds: Record<string, number> = {
                ...(prevGroupMeta?.playerEntryIds ?? {}),
                [submittedKey]: savedEntryId,
              };
              const nextGroupMeta: SavedGroupBoardEntry = {
                entryId: isPrimaryPlayer ? savedEntryId : (prevGroupMeta?.entryId ?? null),
                entryKey: prevGroupMeta?.entryKey ?? null,
                nickname: isPrimaryPlayer ? submittedNick : (prevGroupMeta?.nickname ?? ""),
                ...(isPrimaryPlayer ? { answers } : prevGroupMeta?.answers ? { answers: prevGroupMeta.answers } : {}),
                playerEntryIds: nextPlayerEntryIds,
                ...(startOwnerUid ? { ownerUid: startOwnerUid } : {}),
              };
              const nextGroupEntries = withSavedGroupBoardEntry(groupEntriesRef.current, code, nextGroupMeta);
              groupEntriesRef.current = nextGroupEntries;
              setGroupEntries(nextGroupEntries);
              if (startOwnerUid) {
                rememberOwnedGroupReceipt(startOwnerUid, code, nextGroupMeta);
              }
              if (isPrimaryPlayer) {
                setBoardEntryId(savedEntryId);
                boardEntryIdRef.current = savedEntryId;
                setBoardNickname(submittedNick);
                boardNicknameRef.current = submittedNick;
                recordConfirmedPrimaryGroupSubmission({
                  ownerUid: startOwnerUid,
                  groupCode: code,
                  entryId: savedEntryId,
                  nickname: submittedNick,
                  answers,
                  stepTimes: roundedTimes,
                  packVersion: playedPackVersionRef.current,
                });
              }
            }
            if (isReplacementTarget) {
              saveLastPlayerName(submittedNick);
              setConflictOldName("");
              setConflictName("");
              setRefusedBoardName(null);
              const oldKey = player.name.trim().toLowerCase();
              setGame((g) => ({
                ...g,
                here: g.here.map((p) =>
                  p.name.trim().toLowerCase() === oldKey
                    ? { ...p, name: submittedNick, entryId: savedEntryId ?? p.entryId }
                    : p,
                ),
              }));
            } else if (savedEntryId) {
              setRefusedBoardName(null);
              const nextHere = gameRef.current.here.map((p) =>
                p.name.trim().toLowerCase() === submittedKey ? { ...p, entryId: savedEntryId } : p,
              );
              gameRef.current = { ...gameRef.current, here: nextHere };
              setGame((g) => ({
                ...g,
                here: g.here.map((p) =>
                  p.name.trim().toLowerCase() === submittedKey ? { ...p, entryId: savedEntryId } : p,
                ),
              }));
            }
            if (savedEntryId && !isLegacyPack && gameRef.current.phase === "results") {
              saveGame({
                packId: pack.id,
                ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
                groupCode: groupCodeRef.current ?? code,
                joinedGroups: joinedGroupsRef.current,
                groupEntries: groupEntriesRef.current,
                ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
                ...(resultOwnerUidRef.current ? { resultOwnerUid: resultOwnerUidRef.current } : {}),
                boardNickname: boardNicknameRef.current,
                boardEntryId: boardEntryIdRef.current,
                boardEntryKey: boardEntryKeyRef.current,
                linkSenderName,
                linkSenderEntryId,
                ...gameRef.current,
              });
            }
            savedKeysRef.current.add(`${code}:${submittedKey}`);
          } catch (err) {
            const errOwnerUid = latestAuthRef.current?.isAuthenticated
              ? (latestAuthRef.current.user?.uid || "signed-in")
              : null;
            if (
              reqGen !== submitGenRef.current ||
              errOwnerUid !== startOwnerUid
            ) {
              return;
            }
            if (isDailyPackChangedError(err)) {
              markPackChanged();
              return;
            }
            if (playerRecoveredByRead(submittedKey)) {
              continue;
            }
            if (err instanceof GuessApiError && (err.status === 409 || (err.status < 500 && err.reason === "nickname_refused"))) {
              clearLastPlayerNameIfMatches(player.name);
              const safeConflictError = readerSafeBoardError(
                err,
                "Pick another name to put this score on the board.",
              );
              const isRefusedPrimary = herePlayers.indexOf(player) === 0;
              const fallbackName =
                !isReplacementTarget &&
                isRefusedPrimary &&
                !gameRef.current.here.some(
                  (p) => p !== player && p.name.trim().toLowerCase() === "you",
                )
                  ? "You"
                  : player.name;
              if (!isReplacementTarget && fallbackName !== player.name) {
                const refusedKey = player.name.trim().toLowerCase();
                const nextHere = gameRef.current.here.map((p) =>
                  p.name.trim().toLowerCase() === refusedKey ? { ...p, name: fallbackName } : p,
                );
                gameRef.current = { ...gameRef.current, here: nextHere };
                setGame((g) => ({
                  ...g,
                  here: g.here.map((p) =>
                    p.name.trim().toLowerCase() === refusedKey ? { ...p, name: fallbackName } : p,
                  ),
                }));
              }
              const refusedPayload: RefusedBoardName = {
                groupCode: code,
                name: fallbackName,
                error: safeConflictError,
                ownerUid: startOwnerUid,
              };
              ownerRefusedBoardNameRef.current[startOwnerUid ?? "__guest__"] = refusedPayload;
              setRefusedBoardName(refusedPayload);
              setSaveStatus("conflict");
              setSaveError(safeConflictError);
              setConflictOldName(fallbackName);
              setConflictName("");
            } else {
              setSaveStatus("error");
              setSaveError(readerSafeBoardError(err, "Could not save your finished game right now."));
            }
            return;
          }
        }
        const finalMeta = groupEntriesRef.current[code];
        const finalIds = finalMeta?.playerEntryIds ?? {};
        const usedFinalIds = new Set<number>();
        let allCompletePlayersConfirmed = true;
        for (let cpIdx = 0; cpIdx < complete.length; cpIdx++) {
          const cp = complete[cpIdx];
          const liveCp = gameRef.current.here[cpIdx];
          const isCpReplaced = Boolean(conflictReplacement && cp.name === conflictReplacement.oldName);
          const cpKey = (isCpReplaced ? conflictReplacement!.newName : cp.name).trim().toLowerCase();
          const cpIsPrimaryUnnamed = !isCpReplaced && cpIdx === 0 && cpKey === "you";
          const cpId =
            (cpIsPrimaryUnnamed
              ? (finalMeta?.entryId ?? finalIds.you ?? boardEntryIdRef.current)
              : finalIds[cpKey]) ??
            (liveCp?.entryId && liveCp.entryId > 0 ? liveCp.entryId : null) ??
            (cp.entryId && cp.entryId > 0 ? cp.entryId : null);
          if (typeof cpId !== "number" || cpId <= 0 || usedFinalIds.has(cpId)) {
            allCompletePlayersConfirmed = false;
            break;
          }
          usedFinalIds.add(cpId);
        }
        if (!allCompletePlayersConfirmed) {
          setSaveStatus("error");
          setSaveError(
            "Could not confirm a separate board row for every player with the exact same answers and timing. Try saving again.",
          );
          return;
        }
        if (!joinedGroupsRef.current.includes(code)) {
          const nextJoined = [...joinedGroupsRef.current, code];
          joinedGroupsRef.current = nextJoined;
          setJoinedGroups(nextJoined);
        }
        if (!isLegacyPack && gameRef.current.phase === "results") {
          saveGame({
            packId: pack.id,
            ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
            groupCode: code,
            joinedGroups: joinedGroupsRef.current,
            groupEntries: groupEntriesRef.current,
            ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
            ...(resultOwnerUidRef.current ? { resultOwnerUid: resultOwnerUidRef.current } : {}),
            boardNickname: boardNicknameRef.current,
            boardEntryId: boardEntryIdRef.current,
            boardEntryKey: boardEntryKeyRef.current,
            linkSenderName,
            linkSenderEntryId,
            ...gameRef.current,
          });
        }
        setPendingJoinBoard(false);
        setSaveStatus("saved");
        if (!isLegacyPack && isTodayRef.current) {
          recordDailyFunnelStep("board_posted", { roundKey: pack.id });
        }
        setPublicRefreshTick((t) => t + 1);
      } finally {
        if (reqGen === submitGenRef.current) {
          saveInFlightRef.current = false;
          inFlightSaveOwnerRef.current = null;
        }
      }
    },
    [pack, storedEntries, game.link, isLegacyPack, linkSenderName, linkSenderEntryId, applyStoredBoardResponse, storedEntryConflictsWithLocal, rememberOwnEntryIds, markPackChanged, isResultOwnerMismatchForCurrentAuth],
  );

  const primaryEntryId = useMemo(() => {
    const firstEntry = game.here[0];
    if (!firstEntry) return null;
    const first = firstEntry.name.trim().toLowerCase();
    if (first === "you" && boardEntryId) return boardEntryId;
    const direct = firstEntry.entryId ?? savedEntryIds[first] ?? null;
    if (direct) return direct;
    const firstMatchedAccountId = accountMatchedOwnServerIds.values().next().value;
    return typeof firstMatchedAccountId === "number" && firstMatchedAccountId > 0
      ? firstMatchedAccountId
      : null;
  }, [game.here, savedEntryIds, boardEntryId, accountMatchedOwnServerIds]);

  const myEntryIds = ownEntryIdSet;

  const currentAuthUidForPublic = auth?.isAuthenticated ? (auth.user?.uid || "signed-in") : null;
  const authIsLoading = Boolean(auth?.isLoading);
  const activeGroupMetaForPublic = groupCode ? groupEntries[groupCode] : undefined;
  const activeGroupReceiptIsForeign = Boolean(
    activeGroupMetaForPublic?.ownerUid &&
      (activeGroupMetaForPublic.ownerUid !== currentAuthUidForPublic ||
        (resultOwnerUidRef.current !== null &&
          activeGroupMetaForPublic.ownerUid !== resultOwnerUidRef.current)),
  );
  const foreignOrPendingJoinedOwner = Boolean(
    (authIsLoading && resultOwnerUid !== null) ||
      (auth?.isAuthenticated &&
        ((resultOwnerUid !== null && resultOwnerUid !== authUserKey) ||
          activeGroupReceiptIsForeign)),
  );
  const publicBoardRequestEntryId =
    game.phase === "results" &&
    !activeGroupReceiptIsForeign &&
    !(authIsLoading && resultOwnerUid !== null) &&
    !(auth?.isAuthenticated && resultOwnerUid !== null && resultOwnerUid !== currentAuthUidForPublic)
      ? (primaryEntryId ?? accountPublicEntryId)
      : null;

  useEffect(() => {
    if (isLegacyPack || packChanged || restoreVersionMismatch || (game.phase !== "results" && !(game.phase === "home" && showStartBoard))) return;
    let cancelled = false;
    const reqOwner = currentAuthUidForPublic;
    const reqResultOwner = resultOwnerUidRef.current;
    const reqEntryId = publicBoardRequestEntryId;
    const prevBoardCtx = publicBoardContextRef.current;
    if (
      prevBoardCtx &&
      (prevBoardCtx.day !== pack.id ||
        prevBoardCtx.authUid !== reqOwner ||
        prevBoardCtx.resultOwnerUid !== reqResultOwner ||
        prevBoardCtx.entryId !== reqEntryId)
    ) {
      publicBoardContextRef.current = null;
      setPublicBoard(null);
    }
    setPublicBoardLoading(true);
    setPublicBoardError(null);
    fetchPublicBoard(pack.id, publicPage, 20, reqEntryId)
      .then((res) => {
        const hasBadEntry =
          Array.isArray(res?.entries) &&
          res.entries.some((entry) => {
            if (!entry || typeof entry !== "object") return true;
            return typeof (entry as { nickname?: unknown }).nickname !== "string";
          });
        const countZeroMismatch =
          publicPage === 1 &&
          typeof res?.total_count === "number" &&
          res.total_count > 0 &&
          Array.isArray(res.entries) &&
          res.entries.length === 0 &&
          !res.pure_luck &&
          !res.me;
        if (
          !res ||
          typeof res.total_count !== "number" ||
          !Array.isArray(res.entries) ||
          hasBadEntry ||
          countZeroMismatch
        ) {
          throw new Error("Unreadable public board response.");
        }
        if (cancelled) return;
        const latestAuth = latestAuthRef.current;
        const currentOwnerForPublic = latestAuth?.isAuthenticated
          ? (latestAuth.user?.uid || "signed-in")
          : null;
        if (
          (latestAuth?.isLoading && (reqOwner !== null || resultOwnerUidRef.current !== null)) ||
          reqOwner !== currentOwnerForPublic ||
          resultOwnerUidRef.current !== reqResultOwner
        ) {
          return;
        }
        const activeCodeForPublic = groupCodeRef.current;
        const activeMetaForPublic = activeCodeForPublic ? groupEntriesRef.current[activeCodeForPublic] : undefined;
        const foreignOrPendingForPublic = Boolean(
          (activeMetaForPublic?.ownerUid &&
            (activeMetaForPublic.ownerUid !== currentOwnerForPublic ||
              (resultOwnerUidRef.current !== null &&
                activeMetaForPublic.ownerUid !== resultOwnerUidRef.current))) ||
            (resultOwnerUidRef.current !== null &&
              currentOwnerForPublic !== null &&
              resultOwnerUidRef.current !== currentOwnerForPublic),
        );
        if (
          !foreignOrPendingForPublic &&
          gameRef.current.phase === "results" &&
          reqEntryId &&
          Boolean(playedPackVersionRef.current || normalizePackVersion(packVersion))
        ) {
          const meRow =
            res.me ?? res.entries.find((e) => e.entry_id === reqEntryId) ?? null;
          const primaryLocal = gameRef.current.here[0];
          if (
            meRow &&
            primaryLocal &&
            primaryLocal.guesses.length === pack.cards.length &&
            primaryLocal.guesses.every((g) => typeof g === "number")
          ) {
            const expectedScore = totalPoints(pack, primaryLocal);
            const expectedSteps = pack.steps.map((_, s) => stepScore(pack, primaryLocal, s).points);
            const stepMismatch =
              !Array.isArray(meRow.step_points) ||
              meRow.step_points.length !== pack.steps.length ||
              meRow.step_points.some(
                (v, idx) => typeof v !== "number" || !Number.isFinite(v) || v !== expectedSteps[idx],
              );
            if (meRow.points !== expectedScore || stepMismatch) {
              markPackChanged();
              return;
            }
          }
        }
        publicBoardContextRef.current = {
          day: pack.id,
          authUid: reqOwner,
          resultOwnerUid: reqResultOwner,
          entryId: reqEntryId,
        };
        setPublicBoard(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setPublicBoardError(describePublicBoardError(err, dayPossessive));
        }
      })
      .finally(() => {
        if (!cancelled) setPublicBoardLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [isLegacyPack, packChanged, restoreVersionMismatch, game.phase, showStartBoard, pack, packVersion, dayPossessive, publicPage, publicBoardRequestEntryId, currentAuthUidForPublic, resultOwnerUid, authIsLoading, publicRefreshTick, markPackChanged]);

  const refreshAdminHidden = useCallback(
    async (token: string) => {
      const resp = await fetchAdminHiddenEntries(pack.id, token, groupCode);
      if (resp.authorized) {
        setHiddenEntries(resp.entries);
      }
    },
    [pack.id, groupCode],
  );

  useEffect(() => {
    if (isLegacyPack || (game.phase !== "results" && !(game.phase === "home" && showStartBoard))) return;
    if (!hasStoredAccountSession(SIGNED_IN_MARKER, BACKEND_AUTH_KEY)) return;
    let cancelled = false;
    (async () => {
      try {
        const token = await (await import("@/lib/firebase")).getIdTokenAfterAuthReady();
        if (!token || cancelled) return;
        const resp = await fetchAdminHiddenEntries(pack.id, token, groupCode);
        if (!cancelled && resp.authorized) {
          setAdminToken(token);
          setHiddenEntries(resp.entries);
        }
      } catch {
        // Non-admin reader or unavailable auth check: stay hidden from readers cleanly.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [isLegacyPack, game.phase, showStartBoard, pack.id, groupCode]);

  const handleConfirmHide = useCallback(async () => {
    if (!adminToken || !pendingHide) return;
    setHideBusy(true);
    setModerationError(null);
    try {
      await adminHideGuessEntry(pendingHide.entryId, adminToken);
      setPendingHide(null);
      if (groupCode) await loadBoard(groupCode);
      setPublicRefreshTick((t) => t + 1);
      await refreshAdminHidden(adminToken);
    } catch (err) {
      setModerationError(readerSafeBoardError(err, "Could not hide that entry right now."));
    } finally {
      setHideBusy(false);
    }
  }, [adminToken, pendingHide, groupCode, loadBoard, refreshAdminHidden]);

  const handleUnhideEntry = useCallback(
    async (entryId: number) => {
      if (!adminToken) return;
      setUnhideBusyId(entryId);
      setModerationError(null);
      try {
        await adminUnhideGuessEntry(entryId, adminToken);
        if (groupCode) await loadBoard(groupCode);
        setPublicRefreshTick((t) => t + 1);
        await refreshAdminHidden(adminToken);
      } catch (err) {
        setModerationError(readerSafeBoardError(err, "Could not put that entry back right now."));
      } finally {
        setUnhideBusyId(null);
      }
    },
    [adminToken, groupCode, loadBoard, refreshAdminHidden],
  );

  useEffect(() => {
    setReportedEntryIds([]);
    setOwnBoardEntryIds(isLegacyPack ? [] : loadOwnBoardEntryIds(pack.id));
    setBlockedNames(isLegacyPack ? [] : loadBlockedBoardNames());
    setPendingReport(null);
    setReportConfirmedBoard(null);
    setReportError(null);
  }, [pack.id, isLegacyPack]);

  const handleBlockName = useCallback(
    (name: string) => {
      if (isLegacyPack) return;
      const updated = addBlockedBoardName(name);
      setBlockedNames(updated);
      const blockedKey = normalizeBlockedBoardName(name);
      if (pendingReport && normalizeBlockedBoardName(pendingReport.nickname) === blockedKey) {
        setPendingReport(null);
        setReportError(null);
      }
    },
    [isLegacyPack, pendingReport],
  );

  const handleUnblockName = useCallback(
    (name: string) => {
      if (isLegacyPack) return;
      setBlockedNames(removeBlockedBoardName(name));
    },
    [isLegacyPack],
  );

  const reportedEntryIdSet = useMemo(() => new Set(reportedEntryIds), [reportedEntryIds]);

  const handleConfirmReport = useCallback(async () => {
    if (!pendingReport) return;
    setReportBusy(true);
    setReportError(null);
    try {
      const target = pendingReport;
      await reportGuessBoardName({
        day: pack.id,
        board: target.board,
        entryId: target.entryId,
        groupCode: target.board === "group" ? groupCode : null,
      });
      setReportedEntryIds((prev) => (prev.includes(target.entryId) ? prev : [...prev, target.entryId]));
      setReportConfirmedBoard(target.board);
      setPendingReport(null);
      setPublicRefreshTick((prev) => prev + 1);
      if (groupCode) {
        void loadBoard(groupCode);
      }
    } catch (err) {
      setReportError(readerSafeBoardError(err, "Could not send that report right now. Try again."));
    } finally {
      setReportBusy(false);
    }
  }, [pendingReport, pack.id, groupCode, loadBoard]);

  // If the stored board already contains this phone's identical answers, no add button is needed.
  useEffect(() => {
    if (isLegacyPack || saveStatus === "conflict" || refusedBoardName || (!pendingJoinBoard && saveStatus !== "error") || !groupCode || storedEntries.length === 0) return;
    if (auth?.isLoading || latestAuthRef.current?.isLoading) return;
    const codeSavedMeta = groupEntries[groupCode];
    const firstPlayer = game.here[0];
    const recoveryOwnerUid = latestAuthRef.current?.isAuthenticated
      ? (latestAuthRef.current.user?.uid || "signed-in")
      : null;
    const savedSub =
      !codeSavedMeta &&
      firstPlayer &&
      firstPlayer.guesses.length === pack.cards.length &&
      firstPlayer.guesses.every((g) => typeof g === "number")
        ? (() => {
            const ans = firstPlayer.guesses.map((g) => (typeof g === "number" ? g : 0));
            const rTimes = pack.steps.map((_, s) =>
              Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(firstPlayer.times[s] ?? 0))),
            );
            const sub = loadSavedDailySubmission(
              pack.id,
              buildDailySubmissionFingerprint(ans, rTimes, playedPackVersionRef.current),
              recoveryOwnerUid,
            );
            return sub?.groupCode === groupCode ? sub : null;
          })()
        : null;
    const matchedEntries: Array<{ local: PlayerEntry; server: PlayerEntry }> = [];
    const usedServerEntryIds = new Set<number>();
    const allStored =
      game.here.length > 0 &&
      game.here.every((p, idx) => {
        const key = p.name.trim().toLowerCase();
        const isUnnamed = key === "you";
        const isPrimary = idx === 0;
        const targetEntryId =
          p.entryId ??
          (isPrimary && isUnnamed
            ? (codeSavedMeta?.entryId ?? savedSub?.entryId ?? boardEntryId)
            : codeSavedMeta?.playerEntryIds?.[key] ?? null);
        const targetNickname =
          isPrimary && isUnnamed
            ? (codeSavedMeta?.nickname ?? savedSub?.nickname ?? boardNickname)
            : isUnnamed
              ? null
              : p.name;
        const match = storedEntries.find((s) => {
          if (typeof s.entryId === "number" && usedServerEntryIds.has(s.entryId)) {
            return false;
          }
          if (targetEntryId) {
            return s.entryId === targetEntryId;
          }
          if (!targetNickname) return false;
          if (s.name.toLowerCase() !== targetNickname.trim().toLowerCase()) return false;
          return pack.steps.every((_, stepIdx) => {
            const localT = Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(p.times[stepIdx] ?? 0)));
            const matchT = Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(s.times[stepIdx] ?? 0)));
            return localT === matchT;
          });
        });
        if (!match || !match.guesses.every((val, gIdx) => val === p.guesses[gIdx])) return false;
        if (storedEntryConflictsWithLocal(match, p)) return false;
        if (typeof match.entryId === "number") {
          usedServerEntryIds.add(match.entryId);
        }
        matchedEntries.push({ local: p, server: match });
        return true;
      });
    if (allStored) {
      const nextPlayerEntryIds: Record<string, number> = {
        ...(codeSavedMeta?.playerEntryIds ?? {}),
      };
      const discoveredIds: number[] = [];
      let nextPrimaryId = codeSavedMeta?.entryId ?? boardEntryIdRef.current ?? null;
      let nextPrimaryNick = codeSavedMeta?.nickname ?? boardNicknameRef.current ?? null;
      const nextHere = gameRef.current.here.map((p, idx) => {
        const found = matchedEntries.find((m) => m.local === p);
        const serverId = found?.server.entryId;
        if (typeof serverId === "number" && Number.isInteger(serverId) && serverId > 0) {
          const pKey = p.name.trim().toLowerCase();
          nextPlayerEntryIds[pKey] = serverId;
          discoveredIds.push(serverId);
          if (idx === 0) {
            nextPrimaryId = serverId;
            if (!nextPrimaryNick && found?.server.name) {
              nextPrimaryNick = found.server.name;
            }
          }
          return { ...p, entryId: serverId };
        }
        return p;
      });
      if (discoveredIds.length > 0) {
        rememberOwnEntryIds(discoveredIds);
        const nextGroupMeta: SavedGroupBoardEntry = {
          entryId: nextPrimaryId,
          entryKey: codeSavedMeta?.entryKey ?? null,
          nickname: nextPrimaryNick,
          ...(codeSavedMeta?.answers ? { answers: codeSavedMeta.answers } : {}),
          ...(Object.keys(nextPlayerEntryIds).length > 0 ? { playerEntryIds: nextPlayerEntryIds } : {}),
          ...(codeSavedMeta?.ownerUid ? { ownerUid: codeSavedMeta.ownerUid } : {}),
        };
        const nextGroupEntries = withSavedGroupBoardEntry(groupEntriesRef.current, groupCode, nextGroupMeta);
        groupEntriesRef.current = nextGroupEntries;
        setGroupEntries(nextGroupEntries);
        if (nextGroupMeta.ownerUid) {
          rememberOwnedGroupReceipt(nextGroupMeta.ownerUid, groupCode, nextGroupMeta);
        }
        if (nextPrimaryId) {
          setBoardEntryId(nextPrimaryId);
          boardEntryIdRef.current = nextPrimaryId;
        }
        if (nextPrimaryNick) {
          setBoardNickname(nextPrimaryNick);
          boardNicknameRef.current = nextPrimaryNick;
        }
        gameRef.current = { ...gameRef.current, here: nextHere };
        setGame((g) => ({ ...g, here: nextHere }));
      }
      const nextJoined = joinedGroupsRef.current.includes(groupCode)
        ? joinedGroupsRef.current
        : [...joinedGroupsRef.current, groupCode];
      joinedGroupsRef.current = nextJoined;
      setJoinedGroups(nextJoined);
      for (const m of matchedEntries) {
        savedKeysRef.current.add(`${groupCode}:${m.local.name.trim().toLowerCase()}`);
      }
      boardRecoveryGenRef.current += 1;
      if (!isLegacyPack && gameRef.current.phase === "results") {
        saveGame({
          packId: pack.id,
          ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
          groupCode,
          joinedGroups: nextJoined,
          groupEntries: groupEntriesRef.current,
          ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
          ...(resultOwnerUidRef.current ? { resultOwnerUid: resultOwnerUidRef.current } : {}),
          boardNickname: boardNicknameRef.current,
          boardEntryId: boardEntryIdRef.current,
          boardEntryKey: boardEntryKeyRef.current,
          linkSenderName,
          linkSenderEntryId,
          ...gameRef.current,
        });
      }
      setSaveError(null);
      setSaveStatus("saved");
      saveStatusRef.current = "saved";
      pendingJoinBoardRef.current = false;
      setPendingJoinBoard(false);
    }
  }, [isLegacyPack, pendingJoinBoard, saveStatus, refusedBoardName, auth?.isLoading, groupCode, groupEntries, boardEntryId, boardNickname, storedEntries, game.here, pack, storedEntryConflictsWithLocal, rememberOwnEntryIds, rememberOwnedGroupReceipt, linkSenderName, linkSenderEntryId]);

  useEffect(() => {
    if (!hydrated || isLegacyPack || !auth || auth.isLoading) return;
    if (!auth.isAuthenticated || !authUserKey) {
      hydratedAuthUserKeyRef.current = null;
      setAccountHydrateDone(false);
      setAccountStreak(0);
      setAccountPublicEntryId(null);
      return;
    }
    let cancelled = false;
    const startInteractionGen = localInteractionGenRef.current;
    const startedOnHome = gameRef.current.phase === "home";
    hydratedAuthUserKeyRef.current = null;
    setAccountHydrateDone(false);
    setAccountSyncError(null);

    const applyAccountDaily = (synced: NonNullable<Awaited<ReturnType<typeof fetchMyGuessGames>>>["daily_game"]) => {
      if (!synced) return;
      const syncedVersion = normalizePackVersion(
        typeof synced.meta_json?.pack_version === "string" ? synced.meta_json.pack_version : null,
      );
      const currentVersion = normalizePackVersion(packVersion);
      if (packVersionsConflict(syncedVersion, currentVersion)) return;
      const hydratedDaily = hydrateDailyFromSyncedGame(pack, synced);
      if (Boolean(syncedVersion || currentVersion)) {
        if (!Array.isArray(synced.answers) || synced.answers.length !== pack.cards.length) {
          return;
        }
        const seenIndices = new Set<number>();
        for (const ans of synced.answers) {
          if (
            !ans ||
            typeof ans.card_index !== "number" ||
            !Number.isInteger(ans.card_index) ||
            ans.card_index < 0 ||
            ans.card_index >= pack.cards.length ||
            seenIndices.has(ans.card_index)
          ) {
            return;
          }
          seenIndices.add(ans.card_index);
          const targetCard = pack.cards[ans.card_index];
          if (!targetCard) return;
          const expectedCardId = (targetCard.id || `card-${ans.card_index}`).trim().slice(0, 80);
          if (typeof ans.card_id === "string" && ans.card_id.trim() && ans.card_id.trim() !== expectedCardId) {
            return;
          }
          const restoredGuess = hydratedDaily.entry.guesses[ans.card_index];
          if (!isValidGuess(targetCard, restoredGuess)) {
            return;
          }
          if (
            typeof ans.points !== "number" ||
            !Number.isFinite(ans.points) ||
            ans.points !== pointsFor(targetCard, restoredGuess)
          ) {
            return;
          }
        }
        if (seenIndices.size !== pack.cards.length) return;
        if (typeof synced.score === "number" && synced.score !== totalPoints(pack, hydratedDaily.entry)) {
          return;
        }
      }
      playedPackVersionRef.current = syncedVersion;
      const activeGroupCode = groupCodeRef.current || initialGroupCodeRef.current || null;
      const accountGroupCode = hydratedDaily.groupCode;
      const accountEntryId = hydratedDaily.boardEntryId;
      const activeCurrentMeta = activeGroupCode ? groupEntriesRef.current[activeGroupCode] : undefined;
      const activeOwnedBackup = activeGroupCode
        ? (ownerGroupEntriesRef.current[authUserKey]?.[activeGroupCode] ?? null)
        : null;
      const existingActiveMeta =
        activeCurrentMeta?.ownerUid === authUserKey
          ? activeCurrentMeta
          : (activeOwnedBackup ?? activeCurrentMeta);
      const sameAccountIndependentReceipt = Boolean(
        activeGroupCode &&
          existingActiveMeta &&
          typeof existingActiveMeta.entryId === "number" &&
          Number.isInteger(existingActiveMeta.entryId) &&
          existingActiveMeta.entryId > 0 &&
          existingActiveMeta.ownerUid &&
          existingActiveMeta.ownerUid === authUserKey,
      );
      const activeGroupAlreadyJoined = Boolean(
        activeGroupCode &&
          ((accountGroupCode !== null &&
            accountGroupCode === activeGroupCode &&
            accountEntryId !== null) ||
            sameAccountIndependentReceipt),
      );
      const needsAddToActiveGroup = Boolean(activeGroupCode && !activeGroupAlreadyJoined);

      if (saveInFlightRef.current && inFlightSaveOwnerRef.current !== authUserKey) {
        submitGenRef.current += 1;
        saveInFlightRef.current = false;
        inFlightSaveOwnerRef.current = null;
      }
      if (
        (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== authUserKey) ||
        (inFlightRenameOwnerRef.current !== null && inFlightRenameOwnerRef.current !== authUserKey)
      ) {
        renameReqGenRef.current += 1;
        inFlightRenameOwnerRef.current = null;
        setRenameBusy(false);
        setRenameError(null);
        setBoardNameDraft("");
        setSendNameDraft("");
        setSendNameError(null);
        setSendNamePromptOpen(false);
      }
      resultOwnerUidRef.current = authUserKey;
      setResultOwnerUid(authUserKey);
      setAccountSyncError(null);
      hydratedFromAccountRef.current = true;
      setHydratedFromAccount(true);
      setSaved(null);
      if (accountGroupCode && accountEntryId !== null) {
        savedKeysRef.current.add(`${accountGroupCode}:you`);
        if (!joinedGroupsRef.current.includes(accountGroupCode)) {
          const nextJoined = [...joinedGroupsRef.current, accountGroupCode];
          joinedGroupsRef.current = nextJoined;
          setJoinedGroups(nextJoined);
        }
        const prevMeta = groupEntriesRef.current[accountGroupCode];
        const ownedBackupMeta = ownerGroupEntriesRef.current[authUserKey]?.[accountGroupCode];
        const sameEntryMeta =
          (prevMeta && prevMeta.entryId === accountEntryId && (!prevMeta.ownerUid || prevMeta.ownerUid === authUserKey) ? prevMeta : undefined) ??
          (ownedBackupMeta && ownedBackupMeta.entryId === accountEntryId ? ownedBackupMeta : undefined);
        const nextMeta: SavedGroupBoardEntry = {
          entryId: accountEntryId,
          entryKey: sameEntryMeta?.entryKey ?? null,
          nickname: sameEntryMeta?.nickname ?? null,
          ...(sameEntryMeta?.answers ? { answers: sameEntryMeta.answers } : {}),
          ...(sameEntryMeta?.playerEntryIds ? { playerEntryIds: sameEntryMeta.playerEntryIds } : {}),
          ownerUid: authUserKey,
        };
        groupEntriesRef.current = { ...groupEntriesRef.current, [accountGroupCode]: nextMeta };
        setGroupEntries((prev) => ({ ...prev, [accountGroupCode]: nextMeta }));
        rememberOwnedGroupReceipt(authUserKey, accountGroupCode, nextMeta);
      }
      if (sameAccountIndependentReceipt && activeGroupCode && existingActiveMeta) {
        groupEntriesRef.current = withSavedGroupBoardEntry(groupEntriesRef.current, activeGroupCode, existingActiveMeta);
        setGroupEntries((prev) => withSavedGroupBoardEntry(prev, activeGroupCode, existingActiveMeta));
        savedKeysRef.current.add(`${activeGroupCode}:you`);
        if (!joinedGroupsRef.current.includes(activeGroupCode)) {
          const nextJoined = [...joinedGroupsRef.current, activeGroupCode];
          joinedGroupsRef.current = nextJoined;
          setJoinedGroups(nextJoined);
        }
      }
      if (accountEntryId) {
        rememberOwnEntryIds([accountEntryId]);
        setAccountPublicEntryId(accountEntryId);
      } else {
        setAccountPublicEntryId(null);
      }

      let hydratedEntry: PlayerEntry;
      let activeGroupEntryId: number | null = null;
      if (needsAddToActiveGroup) {
        if (activeGroupCode) {
          savedKeysRef.current.delete(`${activeGroupCode}:you`);
          if (joinedGroupsRef.current.includes(activeGroupCode)) {
            const prunedJoined = joinedGroupsRef.current.filter((g) => g !== activeGroupCode);
            joinedGroupsRef.current = prunedJoined;
            setJoinedGroups(prunedJoined);
          }
          if (activeGroupCode in groupEntriesRef.current) {
            const doomed = groupEntriesRef.current[activeGroupCode];
            if (doomed?.ownerUid) {
              rememberOwnedGroupReceipt(doomed.ownerUid, activeGroupCode, doomed);
            }
            const prunedEntries = { ...groupEntriesRef.current };
            delete prunedEntries[activeGroupCode];
            groupEntriesRef.current = prunedEntries;
            setGroupEntries(prunedEntries);
          }
        }
        if (refusedBoardNameRef.current) {
          const prevRefused = refusedBoardNameRef.current;
          ownerRefusedBoardNameRef.current[prevRefused.ownerUid ?? "__guest__"] = prevRefused;
          if (prevRefused.ownerUid !== authUserKey) {
            setRefusedBoardName(null);
            setConflictOldName("");
            setConflictName("");
            setSaveError(null);
          }
        }
        pendingJoinBoardRef.current = true;
        setPendingJoinBoard(true);
        setSaveStatus("idle");
        setBoardNickname(null);
        boardNicknameRef.current = null;
        setBoardEntryKey(null);
        boardEntryKeyRef.current = null;
        setBoardEntryId(null);
        boardEntryIdRef.current = null;
        setSavedEntryIds((prev) => {
          if (!("you" in prev)) return prev;
          const next = { ...prev };
          delete next.you;
          return next;
        });
        hydratedEntry = { ...hydratedDaily.entry, entryId: undefined };
      } else {
        const targetCode = activeGroupCode ?? accountGroupCode;
        const existingMeta = targetCode ? groupEntriesRef.current[targetCode] : undefined;
        activeGroupEntryId =
          (!activeGroupCode || accountGroupCode === activeGroupCode ? accountEntryId : null) ??
          existingMeta?.entryId ??
          null;
        pendingJoinBoardRef.current = false;
        setPendingJoinBoard(false);
        setSaveStatus("saved");
        setBoardNickname(existingMeta?.nickname ?? null);
        boardNicknameRef.current = existingMeta?.nickname ?? null;
        setBoardEntryKey(existingMeta?.entryKey ?? null);
        boardEntryKeyRef.current = existingMeta?.entryKey ?? null;
        setBoardEntryId(activeGroupEntryId);
        boardEntryIdRef.current = activeGroupEntryId;
        if (activeGroupEntryId) {
          setSavedEntryIds((prev) => ({ ...prev, you: activeGroupEntryId as number }));
        }
        hydratedEntry = { ...hydratedDaily.entry, entryId: activeGroupEntryId ?? undefined };
      }

      if (
        resultOwnerUidRef.current !== null &&
        resultOwnerUidRef.current !== authUserKey &&
        (gameRef.current.here.length > 1 || refusedBoardNameRef.current !== null)
      ) {
        ownerLocalGameSnapshotRef.current[resultOwnerUidRef.current] = {
          here: gameRef.current.here,
          refusedBoardName: refusedBoardNameRef.current,
          groupCode: groupCodeRef.current,
        };
      }
      const stashedForOwner = ownerLocalGameSnapshotRef.current[authUserKey];
      const restoreExtraHere =
        stashedForOwner &&
        (!activeGroupCode || !stashedForOwner.groupCode || stashedForOwner.groupCode === activeGroupCode) &&
        stashedForOwner.here.length > 1
          ? stashedForOwner.here.slice(1)
          : [];
      const nextGame: Game = {
        phase: "results",
        index: Math.max(0, pack.cards.length - 1),
        turn: 0,
        here: [hydratedEntry, ...restoreExtraHere],
        link: gameRef.current.link,
      };
      gameRef.current = nextGame;
      setGame(nextGame);
      if (
        stashedForOwner?.refusedBoardName &&
        activeGroupCode &&
        stashedForOwner.refusedBoardName.groupCode === activeGroupCode
      ) {
        const restoredRefKey = stashedForOwner.refusedBoardName.name.trim().toLowerCase();
        const stillUnconfirmed = nextGame.here.some(
          (p) =>
            p.name.trim().toLowerCase() === restoredRefKey &&
            !(groupEntriesRef.current[activeGroupCode]?.playerEntryIds?.[restoredRefKey]),
        );
        if (stillUnconfirmed) {
          setRefusedBoardName(stashedForOwner.refusedBoardName);
          setSaveStatus("conflict");
          setConflictOldName(stashedForOwner.refusedBoardName.name);
          setSaveError(
            stashedForOwner.refusedBoardName.error || "Pick another name to put this score on the board.",
          );
        }
      }

      if (
        activeGroupCode &&
        !needsAddToActiveGroup &&
        lastLoadedGroupBoardRef.current?.groupCode === activeGroupCode &&
        hasGroupBoardDisagreement(
          lastLoadedGroupBoardRef.current.entries,
          lastLoadedGroupBoardRef.current.packVersion,
          [hydratedEntry],
          groupEntriesRef.current[activeGroupCode],
          activeGroupEntryId,
        )
      ) {
        markPackChanged({ hideScores: true });
        return;
      }

      if (accountGroupCode && !initialGroupCodeRef.current && !groupCodeRef.current) {
        setGroupCode(accountGroupCode);
        if (accountEntryId !== null) {
          setJoinedGroups((prev) =>
            prev.includes(accountGroupCode) ? prev : [...prev, accountGroupCode],
          );
        }
        replaceGroupShareAddress(accountGroupCode, pack.id, !isTodayRef.current);
        void loadBoard(accountGroupCode);
      }
      setPublicRefreshTick((t) => t + 1);
    };

    (async () => {
      try {
        const pendingDaily = loadPendingGuessSaves(authUserKey).filter(
          (item) => item.game_kind === "daily" && item.day_pt === pack.id,
        );
        if (pendingDaily.length > 0) {
          setDailyAccountSyncPending(true);
          const flushRes = await flushPendingGuessSaves(authUserKey, {
            gameKind: "daily",
            getToken: auth.getToken,
          });
          for (const flushedGame of flushRes.flushed) {
            if (flushedGame.day_pt === pack.id) {
              await replayConfirmedGroupLinkAfterAccountWrite(authUserKey, flushedGame);
            }
          }
          if (!cancelled) {
            const stillPending = flushRes.remaining.some((item) => item.day_pt === pack.id);
            setDailyAccountSyncPending(stillPending);
            if (stillPending) {
              syncedDailyKeyRef.current = `${authUserKey}:${pack.id}:pending`;
            } else if (flushRes.flushed.some((g) => g.day_pt === pack.id)) {
              markCarriedInDay(authUserKey, pack.id);
            }
          }
        }
        let resp = await fetchMyGuessGames(pack.id, {
          includeAnswers: true,
          getToken: auth.getToken,
        });
        if (cancelled) return;
        if (!resp) {
          if (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== authUserKey) {
            setAccountSyncError("Could not load your saved game right now. Please try again.");
          }
          return;
        }
        setAccountStreak(resp.daily_streak ?? 0);
        if (resp.daily_played && resp.daily_game) {
          const sameAccountSaveInFlight =
            saveInFlightRef.current && inFlightSaveOwnerRef.current === authUserKey;
          if (
            sameAccountSaveInFlight ||
            localInteractionGenRef.current !== startInteractionGen ||
            (startedOnHome && gameRef.current.phase !== "home")
          ) {
            return;
          }
          if (hasCompleteDailyGroupLink(resp.daily_game)) {
            clearPendingDailyGroupLink(authUserKey, pack.id);
          } else if (loadPendingDailyGroupLink(authUserKey, pack.id)) {
            await replayConfirmedGroupLinkAfterAccountWrite(authUserKey, resp.daily_game);
            if (cancelled) return;
            const refreshedAfterRepair = await fetchMyGuessGames(pack.id, {
              includeAnswers: true,
              getToken: auth.getToken,
            });
            if (cancelled) return;
            if (refreshedAfterRepair?.daily_played && refreshedAfterRepair.daily_game) {
              resp = refreshedAfterRepair;
            }
          }
          if (!resp.daily_played || !resp.daily_game) return;
          syncedDailyKeyRef.current = `${authUserKey}:${pack.id}:${resp.daily_game.board_entry_id ?? 0}`;
          setDailyAccountSyncPending(false);
          const localMatches =
            gameRef.current.phase === "results" &&
            resp.daily_game.board_entry_id !== null &&
            boardEntryIdRef.current === resp.daily_game.board_entry_id;
          if (!localMatches) {
            applyAccountDaily(resp.daily_game);
          } else if (resultOwnerUidRef.current === null) {
            resultOwnerUidRef.current = authUserKey;
            setResultOwnerUid(authUserKey);
            const matchCode = groupCodeRef.current;
            if (
              matchCode &&
              groupEntriesRef.current[matchCode] &&
              !groupEntriesRef.current[matchCode].ownerUid
            ) {
              const ownedMeta: SavedGroupBoardEntry = {
                ...groupEntriesRef.current[matchCode],
                ownerUid: authUserKey,
              };
              const nextEntries = withSavedGroupBoardEntry(groupEntriesRef.current, matchCode, ownedMeta);
              groupEntriesRef.current = nextEntries;
              setGroupEntries(nextEntries);
              rememberOwnedGroupReceipt(authUserKey, matchCode, ownedMeta);
            }
          }
          return;
        }
        const currentGame = gameRef.current;
        if (
          resultOwnerUidRef.current !== null &&
          resultOwnerUidRef.current !== authUserKey
        ) {
          const freshHome: Game = {
            phase: "home",
            index: 0,
            turn: 0,
            here: [emptyEntry(pack, "You", "here")],
            link: currentGame.link,
          };
          for (const [gCode, entry] of Object.entries(groupEntriesRef.current)) {
            if (entry.ownerUid) {
              rememberOwnedGroupReceipt(entry.ownerUid, gCode, entry);
            }
          }
          groupEntriesRef.current = {};
          setGroupEntries({});
          joinedGroupsRef.current = [];
          setJoinedGroups([]);
          savedKeysRef.current.clear();
          setSavedEntryIds({});
          autoSubmittedRef.current = null;
          resultOwnerUidRef.current = null;
          setResultOwnerUid(null);
          hydratedFromAccountRef.current = false;
          setHydratedFromAccount(false);
          setSaved(null);
          pendingJoinBoardRef.current = false;
          setPendingJoinBoard(false);
          setBoardEntryId(null);
          boardEntryIdRef.current = null;
          setAccountPublicEntryId(null);
          accountPublicEntryIdRef.current = null;
          publicBoardContextRef.current = null;
          setPublicBoard(null);
          setBoardEntryKey(null);
          boardEntryKeyRef.current = null;
          setBoardNickname(null);
          boardNicknameRef.current = null;
          renameReqGenRef.current += 1;
          inFlightRenameOwnerRef.current = null;
          setRenameBusy(false);
          setRenameError(null);
          setBoardNameDraft("");
          setSendNameDraft("");
          setSendNameError(null);
          setSendNamePromptOpen(false);
          setSaveStatus("idle");
          setSaveError(null);
          setAccountSyncError(null);
          gameRef.current = freshHome;
          setGame(freshHome);
          return;
        }
        const primary = currentGame.here[0];
        if (
          currentGame.phase === "results" &&
          primary &&
          !packChangedRef.current &&
          !restoreVersionMismatchRef.current &&
          !(resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== authUserKey) &&
          !hasCarriedInDay(authUserKey, pack.id)
        ) {
          const candidateCarryGroup = pendingJoinBoardRef.current
            ? (joinedGroupsRef.current[0] ?? null)
            : groupCodeRef.current;
          const confirmedCarryGroup =
            candidateCarryGroup &&
            (groupEntriesRef.current[candidateCarryGroup]?.entryId ||
              (!pendingJoinBoardRef.current && boardEntryIdRef.current))
              ? candidateCarryGroup
              : null;
          const payload = buildDailySyncPayload(pack, primary, {
            editionCode: pack.code,
            packVersion: playedPackVersionRef.current,
            boardEntryId: boardEntryIdRef.current,
            groupCode: confirmedCarryGroup,
            source: "device",
          });
          const carryResp = await carryInMyGuessGames([payload], { getToken: auth.getToken });
          if (cancelled || !carryResp) return;
          markCarriedInDay(authUserKey, pack.id);
          syncedDailyKeyRef.current = `${authUserKey}:${pack.id}:${payload.board_entry_id ?? 0}`;
          const item = carryResp.results?.[0];
          if (item?.status === "saved" || item?.status === "already_saved") {
            void replayConfirmedGroupLinkAfterAccountWrite(authUserKey, item.game);
          }
          if (item?.status === "kept_existing_daily") {
            const refreshed = await fetchMyGuessGames(pack.id, {
              includeAnswers: true,
              getToken: auth.getToken,
            });
            if (
              !cancelled &&
              localInteractionGenRef.current === startInteractionGen &&
              refreshed?.daily_played &&
              refreshed.daily_game
            ) {
              setAccountStreak(refreshed.daily_streak ?? 0);
              applyAccountDaily(refreshed.daily_game);
            }
          } else if (item?.status === "saved") {
            if (resultOwnerUidRef.current === null) {
              resultOwnerUidRef.current = authUserKey;
              setResultOwnerUid(authUserKey);
            }
            if (
              confirmedCarryGroup &&
              groupEntriesRef.current[confirmedCarryGroup] &&
              !groupEntriesRef.current[confirmedCarryGroup].ownerUid
            ) {
              const ownedMeta: SavedGroupBoardEntry = {
                ...groupEntriesRef.current[confirmedCarryGroup],
                ownerUid: authUserKey,
              };
              const nextEntries = withSavedGroupBoardEntry(
                groupEntriesRef.current,
                confirmedCarryGroup,
                ownedMeta,
              );
              groupEntriesRef.current = nextEntries;
              setGroupEntries(nextEntries);
              rememberOwnedGroupReceipt(authUserKey, confirmedCarryGroup, ownedMeta);
            }
            void refreshAccountStreak();
            void refreshMyStats();
          }
        }
      } catch {
        // Offline or auth error: local game and board stay playable cleanly.
        if (
          !cancelled &&
          resultOwnerUidRef.current !== null &&
          resultOwnerUidRef.current !== authUserKey
        ) {
          setAccountSyncError("Could not load your saved game right now. Please try again.");
        }
      } finally {
        if (!cancelled) {
          hydratedAuthUserKeyRef.current = authUserKey;
          setAccountHydrateDone(true);
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [hydrated, isLegacyPack, auth, authUserKey, pack, packVersion, loadBoard, refreshAccountStreak, refreshMyStats, rememberOwnEntryIds, rememberOwnedGroupReceipt, hasGroupBoardDisagreement, markPackChanged, accountHydrateTick]);

  useEffect(() => {
    if (isLegacyPack || !auth?.isAuthenticated || !authUserKey) {
      myStatsReqRef.current += 1;
      setMyStats(null);
      setMyStatsLoading(false);
      setMyStatsError(null);
      return;
    }
    if (game.phase !== "results") return;
    void refreshMyStats();
  }, [isLegacyPack, auth?.isAuthenticated, authUserKey, game.phase, refreshMyStats]);

  const flushDailyAndForecastPending = useCallback(async () => {
    if (isLegacyPack || !auth?.isAuthenticated || !authUserKey) return;
    const flushRes = await flushPendingGuessSaves(authUserKey, {
      gameKind: "daily",
      getToken: auth.getToken,
    });
    const stillPending = flushRes.remaining.some((item) => item.day_pt === pack.id);
    setDailyAccountSyncPending(stillPending);
    if (flushRes.flushed.some((g) => g.day_pt === pack.id)) {
      markCarriedInDay(authUserKey, pack.id);
      syncedDailyKeyRef.current = `${authUserKey}:${pack.id}:${boardEntryIdRef.current ?? 0}`;
      for (const flushedGame of flushRes.flushed) {
        if (flushedGame.day_pt === pack.id) {
          await replayConfirmedGroupLinkAfterAccountWrite(authUserKey, flushedGame);
        }
      }
      void refreshAccountStreak();
      void refreshMyStats();
    } else if (loadPendingDailyGroupLink(authUserKey, pack.id)) {
      const check = await fetchMyGuessGames(pack.id, {
        includeAnswers: false,
        getToken: auth.getToken,
      });
      await replayConfirmedGroupLinkAfterAccountWrite(authUserKey, check?.daily_game);
    }
    if (!isToday) return;
    const rfRes = await flushPendingReturnForecastSelection(pack.id, {
      isAuthenticated: true,
      getToken: auth.getToken,
    });
    setReturnForecastSyncPending(rfRes.pending);
  }, [isLegacyPack, isToday, auth, authUserKey, pack.id, refreshAccountStreak, refreshMyStats, replayConfirmedGroupLinkAfterAccountWrite]);

  useEffect(() => {
    if (isLegacyPack || !auth?.isAuthenticated || !authUserKey || typeof window === "undefined") return;
    const onOnline = () => {
      void flushDailyAndForecastPending();
    };
    window.addEventListener("online", onOnline);
    return () => {
      window.removeEventListener("online", onOnline);
    };
  }, [isLegacyPack, auth?.isAuthenticated, authUserKey, flushDailyAndForecastPending]);

  useEffect(() => {
    if (!hydrated || isLegacyPack || !auth || auth.isLoading || !auth.isAuthenticated || !authUserKey) return;
    if (!accountHydrateDone || hydratedAuthUserKeyRef.current !== authUserKey || hydratedFromAccount || game.phase !== "results") return;
    if (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== authUserKey) return;
    const primary = game.here[0];
    if (!primary) return;
    if (
      packChangedRef.current ||
      restoreVersionMismatchRef.current ||
      saveStatus === "saving" ||
      (!pendingJoinBoard && saveStatus !== "saved" && saveStatus !== "error" && saveStatus !== "conflict")
    ) {
      return;
    }
    if (loadPendingGuessSaves(authUserKey).some((item) => item.game_kind === "daily" && item.day_pt === pack.id)) {
      return;
    }
    const syncKey = `${authUserKey}:${pack.id}:${boardEntryId ?? 0}`;
    if (syncedDailyKeyRef.current === syncKey) return;
    syncedDailyKeyRef.current = syncKey;
    const candidateSyncGroup = pendingJoinBoard ? (joinedGroups[0] ?? null) : groupCode;
    const confirmedSyncGroup =
      candidateSyncGroup &&
      (groupEntries[candidateSyncGroup]?.entryId || (!pendingJoinBoard && boardEntryId))
        ? candidateSyncGroup
        : null;
    const payload = buildDailySyncPayload(pack, primary, {
      editionCode: pack.code,
      packVersion: playedPackVersionRef.current,
      boardEntryId,
      groupCode: confirmedSyncGroup,
      source: "live",
    });
    void saveOrQueueGuessGame(authUserKey, payload, { getToken: auth.getToken }).then((res) => {
      if (res.saved) {
        const liveUid = latestAuthRef.current?.isAuthenticated
          ? (latestAuthRef.current.user?.uid || "signed-in")
          : null;
        if (resultOwnerUidRef.current === null && liveUid === authUserKey) {
          resultOwnerUidRef.current = authUserKey;
          setResultOwnerUid(authUserKey);
          if (
            confirmedSyncGroup &&
            groupEntriesRef.current[confirmedSyncGroup] &&
            !groupEntriesRef.current[confirmedSyncGroup].ownerUid
          ) {
            const ownedMeta: SavedGroupBoardEntry = {
              ...groupEntriesRef.current[confirmedSyncGroup],
              ownerUid: authUserKey,
            };
            const nextEntries = withSavedGroupBoardEntry(
              groupEntriesRef.current,
              confirmedSyncGroup,
              ownedMeta,
            );
            groupEntriesRef.current = nextEntries;
            setGroupEntries(nextEntries);
            rememberOwnedGroupReceipt(authUserKey, confirmedSyncGroup, ownedMeta);
          }
        }
        markCarriedInDay(authUserKey, pack.id);
        void replayConfirmedGroupLinkAfterAccountWrite(authUserKey, res.game);
        setDailyAccountSyncPending(false);
        void refreshAccountStreak();
        void refreshMyStats();
      } else {
        setDailyAccountSyncPending(true);
      }
    });
  }, [
    hydrated,
    isLegacyPack,
    auth,
    authUserKey,
    accountHydrateDone,
    refreshAccountStreak,
    refreshMyStats,
    hydratedFromAccount,
    game.phase,
    game.here,
    pendingJoinBoard,
    joinedGroups,
    groupEntries,
    saveStatus,
    pack,
    boardEntryId,
    groupCode,
  ]);

  const persistOddlyFunReminder = useCallback(async (enabled: boolean) => {
    if (!showDailyEmailReminder || reminderBusyRef.current) return;
    reminderBusyRef.current = true;
    setReminderError(null);
    setReminderStatus("saving");
    try {
      const token = (await latestAuthRef.current?.getToken?.()) ?? null;
      const resp = await updateEmailPreferences({ oddly_fun: enabled }, token);
      if (enabled) {
        if (resp?.email_preferences?.oddly_fun === true) {
          setReminderStatus("on");
        } else {
          setReminderStatus("off");
          setReminderError(BACK_TOMORROW_CHECKLIST_COPY.reminder.failedError);
        }
      } else if (resp?.email_preferences?.oddly_fun === false) {
        setReminderStatus("off");
      } else {
        setReminderStatus("on");
        setReminderError(BACK_TOMORROW_CHECKLIST_COPY.reminder.failedError);
      }
    } catch {
      setReminderStatus(enabled ? "off" : "on");
      setReminderError(BACK_TOMORROW_CHECKLIST_COPY.reminder.failedError);
    } finally {
      reminderBusyRef.current = false;
    }
  }, [showDailyEmailReminder]);

  const startReminderSignIn = useCallback(async (provider: "apple" | "google") => {
    const activeAuth = latestAuthRef.current;
    if (!showDailyEmailReminder || !activeAuth || reminderBusyRef.current || pendingRemindOptInRef.current) return;
    setReminderError(null);
    setReminderStatus("saving");
    pendingRemindOptInRef.current = true;
    try {
      await (provider === "apple" ? activeAuth.signInWithApple() : activeAuth.signInWithGoogle());
      await Promise.resolve();
      await Promise.resolve();
      if (pendingRemindOptInRef.current && !latestAuthRef.current?.isAuthenticated) {
        pendingRemindOptInRef.current = false;
        setReminderStatus("off");
        setReminderError(BACK_TOMORROW_CHECKLIST_COPY.reminder.cancelledError);
      }
    } catch {
      pendingRemindOptInRef.current = false;
      setReminderStatus("off");
      setReminderError(BACK_TOMORROW_CHECKLIST_COPY.reminder.cancelledError);
    }
  }, [showDailyEmailReminder]);

  useEffect(() => {
    if (!showDailyEmailReminder || isLegacyPack || game.phase !== "results") return;
    if (!auth?.isAuthenticated) {
      if (!pendingRemindOptInRef.current) {
        setReminderStatus("off");
      }
      return;
    }
    if (pendingRemindOptInRef.current) {
      pendingRemindOptInRef.current = false;
      void persistOddlyFunReminder(true);
      return;
    }
    let cancelled = false;
    fetchUserPreferences()
      .then((prefs) => {
        if (cancelled) return;
        setReminderStatus(prefs?.email_preferences?.oddly_fun === true ? "on" : "off");
      })
      .catch(() => {
        if (!cancelled) {
          setReminderStatus((prev) => (prev === "unknown" ? "off" : prev));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [showDailyEmailReminder, isLegacyPack, game.phase, auth?.isAuthenticated, persistOddlyFunReminder]);

  const activeRefusedBoardName = useMemo(() => {
    if (!groupCode || !refusedBoardName || refusedBoardName.groupCode !== groupCode) {
      return null;
    }
    const ownerMatches =
      refusedBoardName.ownerUid === undefined
        ? resultOwnerUid === currentAuthUidForPublic
        : refusedBoardName.ownerUid === currentAuthUidForPublic;
    if (!ownerMatches) return null;
    const refusedKey = refusedBoardName.name.trim().toLowerCase();
    const refusedEntryId =
      groupEntries[groupCode]?.playerEntryIds?.[refusedKey] ?? savedEntryIds[refusedKey];
    const stillUnconfirmed = game.here.some(
      (p) => p.name.trim().toLowerCase() === refusedKey && !refusedEntryId,
    );
    return stillUnconfirmed ? refusedBoardName : null;
  }, [groupCode, refusedBoardName, resultOwnerUid, currentAuthUidForPublic, groupEntries, savedEntryIds, game.here]);

  // Wait for any initial group board read to settle before picking a default
  // `Player NNNN` nickname, so we avoid collisions with names already on that board.
  useEffect(() => {
    if (isLegacyPack || hydratedFromAccount || game.phase !== "results") return;
    if (packChanged || packChangedRef.current || saveStatusRef.current === "pack_changed") return;
    if (suppressAutoSubmitAfterExit || suppressAutoSubmitAfterExitRef.current) return;
    if (auth?.isLoading || latestAuthRef.current?.isLoading) return;
    if (initialGroupCode && boardLoading) return;
    if (groupCode && joinedGroups.includes(groupCode)) {
      return;
    }
    let code = groupCode;
    const completedPlayers = game.here.filter(
      (p) => p.guesses.length === pack.cards.length && p.guesses.every((g) => typeof g === "number"),
    );
    const firstPlayer = completedPlayers[0];
    if (groupCode && activeRefusedBoardName && activeRefusedBoardName.groupCode === groupCode) {
      const key = `${groupCode}:${game.here.map((p) => p.name).join(",")}`;
      autoSubmittedRef.current = key;
      if (saveStatusRef.current !== "conflict") {
        setSaveStatus("conflict");
        setConflictOldName(activeRefusedBoardName.name);
        setSaveError(activeRefusedBoardName.error || "Pick another name to put this score on the board.");
      }
      return;
    }
    if (firstPlayer) {
      const recoveryAuth = latestAuthRef.current;
      const recoveryOwnerUid = recoveryAuth?.isAuthenticated
        ? (recoveryAuth.user?.uid || "signed-in")
        : null;
      const firstAnswers = firstPlayer.guesses.map((g) => (typeof g === "number" ? g : 0));
      const firstRoundedTimes = pack.steps.map((_, s) =>
        Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(firstPlayer.times[s] ?? 0))),
      );
      const savedSub = loadSavedDailySubmission(
        pack.id,
        buildDailySubmissionFingerprint(firstAnswers, firstRoundedTimes, playedPackVersionRef.current),
        recoveryOwnerUid,
      );
      const existingMetaForCode = code ? groupEntries[code] : undefined;
      const firstPlayerIsUnnamed = firstPlayer.name.trim().toLowerCase() === "you";
      const savedSubMatchesFirst =
        savedSub?.groupCode &&
        (!code || savedSub.groupCode === code) &&
        (firstPlayerIsUnnamed ||
          Boolean(savedSub.nickname && savedSub.nickname.trim().toLowerCase() === firstPlayer.name.trim().toLowerCase()));
      if (savedSubMatchesFirst && savedSub?.groupCode) {
        code = savedSub.groupCode;
        const currentMeta = groupEntriesRef.current[code];
        const nextPlayerEntryIds: Record<string, number> = {
          ...(currentMeta?.playerEntryIds ?? {}),
        };
        const discoveredIds: number[] = [];
        const recoveredKeys: string[] = [];
        const usedConfirmedIds = new Set<number>();
        let primaryEntryId = currentMeta?.entryId ?? savedSub.entryId ?? null;
        let primaryNickname = currentMeta?.nickname ?? savedSub.nickname ?? null;
        let hasUnconfirmedPlayer = false;

        for (let idx = 0; idx < completedPlayers.length; idx += 1) {
          const p = completedPlayers[idx];
          const pKey = p.name.trim().toLowerCase();
          const pIsUnnamed = pKey === "you";
          const pAns = p.guesses.map((g) => (typeof g === "number" ? g : 0));
          const pTimes = pack.steps.map((_, s) =>
            Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(p.times[s] ?? 0))),
          );
          const pSub =
            idx === 0
              ? savedSub
              : loadSavedDailySubmission(
                  pack.id,
                  buildDailySubmissionFingerprint(pAns, pTimes, playedPackVersionRef.current),
                  recoveryOwnerUid,
                );
          const pSubMatchesPlayer =
            pSub?.groupCode === code &&
            (idx === 0 && pIsUnnamed
              ? true
              : Boolean(pSub.nickname && pSub.nickname.trim().toLowerCase() === pKey));
          const confirmedId =
            p.entryId ??
            (pIsUnnamed && idx === 0 ? primaryEntryId : currentMeta?.playerEntryIds?.[pKey]) ??
            (pSubMatchesPlayer ? pSub.entryId : null);
          if (
            typeof confirmedId === "number" &&
            Number.isInteger(confirmedId) &&
            confirmedId > 0 &&
            !usedConfirmedIds.has(confirmedId)
          ) {
            usedConfirmedIds.add(confirmedId);
            nextPlayerEntryIds[pIsUnnamed && idx === 0 ? "you" : pKey] = confirmedId;
            if (pIsUnnamed && idx === 0 && savedSub.nickname) {
              nextPlayerEntryIds[savedSub.nickname.trim().toLowerCase()] = confirmedId;
            }
            discoveredIds.push(confirmedId);
            recoveredKeys.push(`${code}:${pIsUnnamed && idx === 0 ? "you" : pKey}`);
            if (idx === 0) {
              primaryEntryId = confirmedId;
              if (!primaryNickname && pSub?.nickname) primaryNickname = pSub.nickname;
            }
          } else {
            hasUnconfirmedPlayer = true;
          }
        }

        const alreadyRecorded =
          Boolean(existingMetaForCode) &&
          recoveredKeys.every((k) => savedKeysRef.current.has(k));
        if (!alreadyRecorded || !hasUnconfirmedPlayer) {
          const recoveredMeta: SavedGroupBoardEntry = {
            entryId: primaryEntryId,
            entryKey: currentMeta?.entryKey ?? null,
            nickname: primaryNickname,
            answers: currentMeta?.answers ?? firstAnswers,
            ...(Object.keys(nextPlayerEntryIds).length > 0 ? { playerEntryIds: nextPlayerEntryIds } : {}),
            ...(recoveryOwnerUid ? { ownerUid: recoveryOwnerUid } : {}),
          };
          const nextGroupEntries = withSavedGroupBoardEntry(groupEntriesRef.current, code, recoveredMeta);
          groupEntriesRef.current = nextGroupEntries;
          setGroupEntries(nextGroupEntries);
          if (primaryNickname) {
            setBoardNickname(primaryNickname);
            boardNicknameRef.current = primaryNickname;
          }
          if (primaryEntryId) {
            setBoardEntryId(primaryEntryId);
            boardEntryIdRef.current = primaryEntryId;
          }
          if (discoveredIds.length > 0) {
            rememberOwnEntryIds(discoveredIds);
          }
          for (const rk of recoveredKeys) {
            savedKeysRef.current.add(rk);
          }
          boardRecoveryGenRef.current += 1;
          setGroupCode(code);
          groupCodeRef.current = code;
          if (!hasUnconfirmedPlayer) {
            const nextJoined = joinedGroupsRef.current.includes(code)
              ? joinedGroupsRef.current
              : [...joinedGroupsRef.current, code];
            joinedGroupsRef.current = nextJoined;
            setJoinedGroups(nextJoined);
            setSaveError(null);
            setSaveStatus("saved");
            saveStatusRef.current = "saved";
            pendingJoinBoardRef.current = false;
            setPendingJoinBoard(false);
          }
          saveGame({
            packId: pack.id,
            ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
            groupCode: code,
            joinedGroups: joinedGroupsRef.current,
            groupEntries: nextGroupEntries,
            ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
            ...(resultOwnerUidRef.current ? { resultOwnerUid: resultOwnerUidRef.current } : {}),
            boardNickname: boardNicknameRef.current,
            boardEntryId: boardEntryIdRef.current,
            boardEntryKey: boardEntryKeyRef.current,
            linkSenderName,
            linkSenderEntryId,
            ...gameRef.current,
          });
          replaceGroupShareAddress(code, pack.id, !isToday);
          if (!initialGroupCode || storedEntries.length === 0) {
            void loadBoard(code);
          }
        }
        return;
      }
      if (!code && savedSub) {
        return;
      }
      if (groupCode && Boolean(existingMetaForCode)) {
        return;
      }
    }
    if (pendingJoinBoard) return;
    if (!code) {
      code = generateGroupCode();
      setGroupCode(code);
      replaceGroupShareAddress(code, pack.id, !isToday);
    }
    const refusedForGroup =
      refusedBoardName &&
      refusedBoardName.groupCode === code &&
      game.here.some(
        (p) =>
          p.name.trim().toLowerCase() === refusedBoardName.name.trim().toLowerCase() &&
          !savedEntryIds[p.name.trim().toLowerCase()],
      )
        ? refusedBoardName
        : null;
    if (refusedForGroup) {
      const key = `${code}:${game.here.map((p) => p.name).join(",")}`;
      autoSubmittedRef.current = key;
      setSaveStatus("conflict");
      setConflictOldName(refusedForGroup.name);
      setSaveError(refusedForGroup.error || "Pick another name to put this score on the board.");
      return;
    }
    const key = `${code}:${game.here.map((p) => p.name).join(",")}`;
    if (autoSubmittedRef.current === key) return;
    autoSubmittedRef.current = key;
    void submitFinishedPlayers(code, game.here);
  }, [
    isLegacyPack,
    isToday,
    auth?.isLoading,
    hydratedFromAccount,
    packChanged,
    game.phase,
    game.here,
    groupCode,
    suppressAutoSubmitAfterExit,
    joinedGroups,
    groupEntries,
    refusedBoardName,
    savedEntryIds,
    pendingJoinBoard,
    initialGroupCode,
    boardLoading,
    storedEntries.length,
    pack.id,
    submitFinishedPlayers,
  ]);

  const commitUnnamedPlayerName = useCallback(
    async (
      rawName: string,
      options?: { optimisticLocal?: boolean; onError?: (message: string) => void },
    ): Promise<boolean> => {
      if (packChangedRef.current || restoreVersionMismatchRef.current) return false;
      const nextName = cleanDraftName(rawName);
      if (!nextName || nextName.toLowerCase() === "you" || (!isLegacyPack && !isAllowedNicknameChars(rawName))) {
        if (!isLegacyPack && rawName.trim().length > 0 && !isAllowedNicknameChars(rawName)) {
          options?.onError?.("Letters, numbers, spaces, periods, apostrophes, and hyphens only.");
        }
        return false;
      }
      const targetGroup = groupCode;
      const targetEntryId = boardEntryId;
      const targetEntryKey = boardEntryKey;
      const applyLocalName = (finalNick: string, entryIdOverride: number | null) => {
        saveLastPlayerName(finalNick);
        markSendNameAskAnswered();
        setSendNameAsked(true);
        setGame((g) => ({
          ...g,
          here: g.here.map((p, i) =>
            i === 0 ? { ...p, name: finalNick, ...(entryIdOverride ? { entryId: entryIdOverride } : {}) } : p,
          ),
        }));
      };
      if (isLegacyPack || !targetGroup || !targetEntryId || !targetEntryKey) {
        applyLocalName(nextName, null);
        return true;
      }
      if (renameBusy || packChangedRef.current || restoreVersionMismatchRef.current) return false;
      const startSubmitGen = submitGenRef.current;
      const startOwnerUid = latestAuthRef.current?.isAuthenticated
        ? (latestAuthRef.current.user?.uid || "signed-in")
        : null;
      const reqGen = ++renameReqGenRef.current;
      inFlightRenameOwnerRef.current = startOwnerUid;
      if (options?.optimisticLocal) {
        applyLocalName(nextName, targetEntryId);
      }
      setRenameBusy(true);
      try {
        const resp = await renameGroupEntry(targetGroup, targetEntryId, {
          entry_key: targetEntryKey,
          nickname: nextName,
        });
        const completionOwnerUid = latestAuthRef.current?.isAuthenticated
          ? (latestAuthRef.current.user?.uid || "signed-in")
          : null;
        if (
          reqGen !== renameReqGenRef.current ||
          startSubmitGen !== submitGenRef.current ||
          completionOwnerUid !== startOwnerUid ||
          (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== startOwnerUid) ||
          packChangedRef.current ||
          restoreVersionMismatchRef.current
        ) {
          return false;
        }
        const respVersion = normalizePackVersion(resp.pack_version);
        if (packVersionsConflict(playedPackVersionRef.current, respVersion)) {
          markPackChanged({ hideScores: true });
          return false;
        }
        const matchedRow = resp.entries.find((e) => e.entry_id === targetEntryId);
        const primaryLocal = gameRef.current.here[0];
        if (
          Boolean(playedPackVersionRef.current || respVersion) &&
          matchedRow &&
          primaryLocal &&
          primaryLocal.guesses.length === pack.cards.length &&
          primaryLocal.guesses.every((g) => typeof g === "number") &&
          boardEntryDisagrees(
            pack,
            matchedRow,
            primaryLocal.guesses.map((g) => (typeof g === "number" ? g : 0)),
            totalPoints(pack, primaryLocal),
            pack.steps.map((_, s) => stepScore(pack, primaryLocal, s).points),
          )
        ) {
          markPackChanged({ hideScores: true });
          return false;
        }
        const updatedNick = matchedRow?.nickname ?? nextName;
        savedKeysRef.current.delete(`${targetGroup}:you`);
        savedKeysRef.current.add(`${targetGroup}:${updatedNick.toLowerCase()}`);
        autoSubmittedRef.current = `${targetGroup}:${updatedNick}`;
        applyStoredBoardResponse(resp.entries, resp.pack_version);
        const nextGroupEntries = withSavedGroupBoardEntry(groupEntriesRef.current, targetGroup, {
          entryId: targetEntryId,
          entryKey: null,
          nickname: updatedNick,
          ...(startOwnerUid ? { ownerUid: startOwnerUid } : {}),
        });
        groupEntriesRef.current = nextGroupEntries;
        setGroupEntries(nextGroupEntries);
        setBoardNickname(null);
        boardNicknameRef.current = null;
        setBoardEntryId(null);
        boardEntryIdRef.current = null;
        setBoardEntryKey(null);
        boardEntryKeyRef.current = null;
        setBoardNameDraft("");
        setSavedEntryIds((prev) => ({ ...prev, [updatedNick.trim().toLowerCase()]: targetEntryId }));
        applyLocalName(updatedNick, targetEntryId);
        setPublicRefreshTick((t) => t + 1);
        return true;
      } catch (err) {
        const completionOwnerUid = latestAuthRef.current?.isAuthenticated
          ? (latestAuthRef.current.user?.uid || "signed-in")
          : null;
        if (
          reqGen !== renameReqGenRef.current ||
          startSubmitGen !== submitGenRef.current ||
          completionOwnerUid !== startOwnerUid ||
          (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== startOwnerUid)
        ) {
          return false;
        }
        if (isDailyPackChangedError(err)) {
          markPackChanged();
          return false;
        }
        options?.onError?.(readerSafeBoardError(err, "Could not update your name right now."));
        return false;
      } finally {
        if (reqGen === renameReqGenRef.current && startSubmitGen === submitGenRef.current) {
          inFlightRenameOwnerRef.current = null;
          setRenameBusy(false);
        }
      }
    },
    [boardEntryId, boardEntryKey, cleanDraftName, groupCode, isLegacyPack, pack, applyStoredBoardResponse, markPackChanged, renameBusy],
  );

  const renameUnnamedBoardEntry = useCallback(async () => {
    setRenameError(null);
    await commitUnnamedPlayerName(boardNameDraft, {
      onError: (message) => setRenameError(message),
    });
  }, [boardNameDraft, commitUnnamedPlayerName]);

  const renameConflictAndSave = useCallback(() => {
    const nextName = cleanDraftName(conflictName);
    if (!nextName || !conflictOldName || !groupCode || (!isLegacyPack && !isAllowedNicknameChars(conflictName))) return;
    if (saveInFlightRef.current || saveStatusRef.current === "pack_changed") return;
    const taken = new Set(
      [...storedEntries.map((p) => p.name), ...game.link.map((p) => p.name), COIN_NAME, TOGETHER_NAME].map((n) =>
        n.toLowerCase(),
      ),
    );
    const safeName = taken.has(nextName.toLowerCase()) ? uniqueName(nextName, taken) : nextName;
    setPendingJoinBoard(false);
    setSaveError(null);
    void submitFinishedPlayers(groupCode, game.here, {
      oldName: conflictOldName,
      newName: safeName,
    });
  }, [
    cleanDraftName,
    conflictName,
    conflictOldName,
    groupCode,
    isLegacyPack,
    storedEntries,
    game.here,
    game.link,
    submitFinishedPlayers,
  ]);

  const retrySave = useCallback(() => {
    if (!groupCode || saveInFlightRef.current || saveStatusRef.current === "pack_changed") return;
    if (isResultOwnerMismatchForCurrentAuth()) return;
    if (activeRefusedBoardName) {
      // #15642: a refused name is still waiting for the player's own replacement, so ask for
      // it (as reopening the page does) and send nothing. A plain retry would save the score
      // under an automatic "Player NNNN" name. The message on screen stays as it is: the save
      // that just failed was not refused for its name.
      setConflictOldName(activeRefusedBoardName.name);
      setSaveError(
        (shown) => shown || activeRefusedBoardName.error || "Pick another name to put this score on the board.",
      );
      setSaveStatus("conflict");
      return;
    }
    localInteractionGenRef.current += 1;
    autoSubmittedRef.current = null;
    setSaveStatus("idle");
    setSaveError(null);
    void submitFinishedPlayers(groupCode, game.here);
  }, [groupCode, game.here, submitFinishedPlayers, isResultOwnerMismatchForCurrentAuth, activeRefusedBoardName]);

  const voteFun = useCallback((which: number) => {
    setGame((g) => ({ ...g, here: g.here.map((p, i) => (i === 0 ? { ...p, fun: p.fun === which ? 0 : which } : p)) }));
  }, []);

  const shareablePeople = people.filter(
    (p) => p.from === "house" || p.name.trim().toLowerCase() !== "you",
  );
  const hashPart = shareablePeople.some((p) => p.from !== "house" && p.guesses.some((g) => g !== null))
    ? `#${encodeGroup(pack, shareablePeople)}`
    : "";
  const shareCarriesOwnAnswers =
    game.here.some(
      (p) => p.name.trim().toLowerCase() !== "you" && p.guesses.some((g) => g !== null),
    ) ||
    (!isLegacyPack &&
      game.phase === "results" &&
      groupCode !== null &&
      groupCode.length > 0 &&
      !pendingJoinBoard &&
      saveStatus !== "saving" &&
      saveStatus !== "conflict" &&
      saveStatus !== "error" &&
      (joinedGroups.includes(groupCode) ||
        saveStatus === "saved" ||
        myEntryIds.size > 0 ||
        Boolean(boardEntryId)));
  const finishedNamedPlayer =
    game.phase === "results"
      ? game.here.find((p) => {
          const cleaned = cleanDraftName(p.name);
          return cleaned.length > 0 && cleaned.toLowerCase() !== "you";
        }) ?? null
      : null;
  const shareSenderName = finishedNamedPlayer
    ? cleanDraftName(finishedNamedPlayer.name)
    : !isLegacyPack && game.phase === "results" && isUnnamedSolo && boardNickname
      ? boardNickname
      : undefined;
  const shareSenderScorePlayer = finishedNamedPlayer ?? (shareSenderName ? game.here[0] : null);
  const shareSenderEntryId = pendingJoinBoard
    ? null
    : finishedNamedPlayer
      ? (finishedNamedPlayer.entryId ??
        savedEntryIds[cleanDraftName(finishedNamedPlayer.name).toLowerCase()] ??
        null)
      : !isLegacyPack && game.phase === "results" && isUnnamedSolo
        ? boardEntryId
        : null;
  const buildChallengeShareUrl = (senderNameOverride?: string, sharedFrom?: string) => {
    if (typeof window === "undefined") return "";
    const overrideClean = senderNameOverride ? cleanDraftName(senderNameOverride) : "";
    const hasOverride = overrideClean.length > 0 && overrideClean.toLowerCase() !== "you";
    const effectivePeople = hasOverride
      ? people.map((p) => (p.from === "here" && p.name.trim().toLowerCase() === "you" ? { ...p, name: overrideClean } : p))
      : shareablePeople;
    const effectiveHashPart = effectivePeople.some((p) => p.from !== "house" && p.guesses.some((g) => g !== null))
      ? `#${encodeGroup(pack, effectivePeople)}`
      : "";
    return buildOutgoingShareUrl({
      path: "/guess",
      surface: "game",
      contentType: "game",
      itemId: pack.id,
      params: {
        c: "invite",
        group: !isLegacyPack && groupCode ? groupCode : undefined,
        day: !isLegacyPack ? pack.id : undefined,
        n: hasOverride ? overrideClean : shareSenderName,
        e:
          !isLegacyPack && groupCode && typeof shareSenderEntryId === "number" && shareSenderEntryId > 0
            ? String(shareSenderEntryId)
            : undefined,
        s: shareSenderScorePlayer ? String(totalPoints(pack, shareSenderScorePlayer)) : undefined,
        utm_content: sharedFrom,
      },
      hash:
        !isLegacyPack && groupCode && game.phase === "results"
          ? undefined
          : effectiveHashPart || (isLegacyPack ? `#g=${pack.code}` : undefined),
    });
  };
  const url = buildChallengeShareUrl();

  const boardAdminModeration = useMemo<BoardAdminModerationProps | undefined>(
    () =>
      adminToken
        ? {
            confirmTarget: pendingHide,
            busy: hideBusy,
            error: moderationError,
            onRequestHide: (target) => {
              setModerationError(null);
              setPendingHide(target);
            },
            onConfirmHide: () => void handleConfirmHide(),
            onCancelHide: () => {
              setPendingHide(null);
              setModerationError(null);
            },
          }
        : undefined,
    [adminToken, pendingHide, hideBusy, moderationError, handleConfirmHide],
  );

  const boardReport = useMemo<BoardReportProps | undefined>(
    () =>
      !isLegacyPack
        ? {
            reportedEntryIds: reportedEntryIdSet,
            confirmTarget: pendingReport,
            confirmedBoard: reportConfirmedBoard,
            busy: reportBusy,
            error: reportError,
            onRequestReport: (target) => {
              setReportError(null);
              setReportConfirmedBoard(null);
              setPendingReport(target);
            },
            onConfirmReport: () => void handleConfirmReport(),
            onCancelReport: () => {
              setPendingReport(null);
              setReportError(null);
            },
          }
        : undefined,
    [
      isLegacyPack,
      reportedEntryIdSet,
      pendingReport,
      reportConfirmedBoard,
      reportBusy,
      reportError,
      handleConfirmReport,
    ],
  );

  const boardBlock = useMemo<BoardBlockProps | undefined>(
    () =>
      !isLegacyPack
        ? {
            blockedNames,
            blockedKeySet: blockedNameKeySet,
            onBlockName: handleBlockName,
            onUnblockName: handleUnblockName,
          }
        : undefined,
    [isLegacyPack, blockedNames, blockedNameKeySet, handleBlockName, handleUnblockName],
  );

  // What the screens read, in the order it is set up above.
  return {
    pack, isLegacyPack, isToday, autoStartFromDoor, earlierDayNotice, expiredDayNotice, betCheckYesPct,
    examples, showDailyEmailReminder, isDesktop, boardVisibilityNotice, hydrated, game, setGame, saved,
    linkNote, names, setNames, nameDraft, setNameDraft, canShare, groupCode, pendingJoinBoard, boardLoading,
    boardError, saveStatus, packChanged, packChangedRef, restoreVersionMismatch, restoreVersionMismatchRef,
    submitGenRef, renameReqGenRef, localInteractionGenRef, saveError, conflictName, setConflictName,
    boardNameDraft, setBoardNameDraft, boardNickname, boardEntryId, boardEntryKey, linkSenderName,
    linkSenderEntryId, renameBusy, setRenameBusy, renameError, setRenameError, sendNameAsked,
    setSendNameAsked, sendNamePromptOpen, setSendNamePromptOpen, sendNameDraft, setSendNameDraft,
    sendNameError, setSendNameError, sendNameBusyHint, setSendNameBusyHint, publicBoard, publicBoardLoading,
    publicBoardError, setPublicPage, setPublicRefreshTick, showStartBoard, setShowStartBoard,
    inviteSenderFromUrl, adminToken, hiddenEntries, unhideBusyId, moderationError, blockedNames,
    blockedNameKeySet, cardVotes, cardDownReasons, dismissedDownCards, returnSelfForecast, returnAsksAccepted,
    checklistDoneState, setChecklistDoneState, manualChallengeLink, setManualChallengeLink,
    checklistLinkCopied, setChecklistLinkCopied, reminderStatus, reminderError, settledOnHomeThisVisit,
    dayLabel, dayPossessive, cleanDraftName, total, coin, dailyCheckIn, checkInState, notifyChannelState,
    auth, rememberedSignedIn, hydratedFromAccount, accountSyncError, setAccountSyncError,
    setAccountHydrateTick, accountStreak, myStats, myStatsLoading, myStatsError, refreshMyStats,
    dailyAccountSyncPending, returnForecastSyncPending, betCheckUp, adGame, adScoreAfterFive, adFiveCards, adScoreInBar, adScoreBarUp, fiveCardStreak, crowd, bots, nextBots, promisedBots, betCheckAnswer, boardGraphsOpen,
    setBoardGraphsOpen, handleBetCheck, browserSaved, detailsOpen, setDetailsOpen, inlineLeaderboardOpen,
    setInlineLeaderboardOpen, everyoneTodayRef, liveReturnForecast, effectiveReturnStage,
    returnSettlementLine, chooseReturnSelfForecast, retryReturnForecastSync, acceptReturnAsk,
    answerNotifyChannel, answerDailyCheckIn, skipDailyCheckIn, handleGetAppTap, loadBoard, leaveFailedGroup,
    card, step, isUnnamedSolo, accountMatchedOwnNames, ownEntryIdSet, visiblePeople, hiddenGroupBlockedNames,
    coinOn, board, done, dotOf, boardSkills, rows, stepRows, line, draft, setDraft, ready, answersInOneTap,
    answerInOneTap, myChance, addName,
    firstNameSuggestion, acceptFirstNameSuggestion, start, carryOn, startOver, restartAfterPackChange,
    playAgain, lockIn, submitRating, submitDownReason, next, leaveRound, openFiveCardScore, isResultOwnerMismatchForCurrentAuth,
    submitFinishedPlayers, primaryEntryId, myEntryIds, foreignOrPendingJoinedOwner, handleUnhideEntry,
    handleUnblockName, flushDailyAndForecastPending, persistOddlyFunReminder, startReminderSignIn,
    activeRefusedBoardName, commitUnnamedPlayerName, renameUnnamedBoardEntry, renameConflictAndSave,
    retrySave, voteFun, hashPart, shareCarriesOwnAnswers, buildChallengeShareUrl, url, boardAdminModeration,
    boardReport, boardBlock, friendPick, friendGame, kept, pickedInAd, openingOnAdResult,
  };
}

export type Daily = ReturnType<typeof useDailyGame>;
