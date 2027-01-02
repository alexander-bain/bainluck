"use client";

import { FOUR_WAY_POINTS, FULL_POINTS, joinNames, TWO_WAY_POINTS } from "@/lib/guess/engine";
import { DAILY_PACK_CHANGED_COPY, isAllowedNicknameChars } from "@/lib/guess/api";
import { shareMessage } from "@/lib/guess/link";
import { LATEST_PACK } from "@/lib/guess/packs";
import { trackGuessBoardOpen, trackGuessLinkShare } from "@/lib/guess/analytics";
import { recordFunnelStep } from "@/lib/funnelCount";

import { BoardErrorBanner } from "./BoardErrors";
import { AdminHiddenPanel } from "./BoardModeration";
import { EditionNotices } from "./DailyHeader";
import FirstScreenHero, { FIRST_SCREEN_STICKY_CTA_CLASS } from "./FirstScreenHero";
import { PANEL, PRIMARY, QUIET } from "./playStyles";
import { PublicBoardPanel } from "./PublicBoardPanel";
import PureLuckFace from "./PureLuckFace";
import { SendTodaysGame } from "./SharePanel";
import SinceYouPlayed from "./SinceYouPlayed";
import { type Daily, MAX_HERE } from "./useDailyGame";

const EMPTY_ENTRY_IDS = new Set<number>();

/** Before the first card: a name, Start or Carry on, and the day's board. */
export function dailyHome(daily: Daily) {
  const {
    pack, isLegacyPack, isToday, earlierDayNotice, expiredDayNotice, examples, isDesktop,
    boardVisibilityNotice, saved, linkNote, names, setNames, nameDraft, setNameDraft, canShare,
    groupCode, boardLoading, boardError, packChanged, saveError, publicBoard, publicBoardLoading,
    publicBoardError, setPublicPage, setPublicRefreshTick, showStartBoard, setShowStartBoard, adminToken,
    hiddenEntries, unhideBusyId, moderationError, dayLabel, dayPossessive, cleanDraftName, total,
    effectiveReturnStage, returnSettlementLine, loadBoard, leaveFailedGroup, visiblePeople, addName,
    firstNameSuggestion, acceptFirstNameSuggestion, start, carryOn, startOver, restartAfterPackChange,
    handleUnhideEntry, shareCarriesOwnAnswers, url, boardAdminModeration, boardReport, boardBlock,
  } = daily;

  const earlier = visiblePeople.filter((p) => p.from !== "here").map((p) => p.name);
  return (
    <div className="px-1 pb-4 lg:px-6">
      <div
        className="mx-auto flex max-w-md flex-col gap-4 lg:block lg:max-w-[1080px] lg:space-y-6"
        data-testid="guess-home-container"
      >
        <div>
          <FirstScreenHero
            examples={examples}
            taglineTestId="home-tagline"
            notBettingTestId="home-not-betting"
          />
          <p className="mt-1.5 text-center text-sm text-text-secondary">
            {total} cards in {pack.steps.length} steps.
          </p>
        </div>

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

        <EditionNotices
          earlierDayNotice={earlierDayNotice}
          expiredDayNotice={expiredDayNotice}
        />

        {boardLoading && !boardError && (
          <p className={`${PANEL} text-sm text-text-secondary`} data-testid="board-loading">
            Loading this group&apos;s board…
          </p>
        )}

        {isLegacyPack && pack.id !== LATEST_PACK.id && (
          <p className={`${PANEL} text-sm font-semibold text-text-primary`} data-testid="set-note">
            You are playing the set this link was made on, so you can compare with everyone in it.{" "}
            <a href="/guess?from=start" className="font-black text-accent-brand underline">
              Play today&apos;s cards
            </a>
          </p>
        )}
        {linkNote === "other-edition" && (
          <p className={`${PANEL} text-sm font-semibold text-text-primary`} data-testid="link-note">
            That link is from an earlier set of cards. This is the current set, so you start a new group.
          </p>
        )}
        {linkNote === "unreadable" && (
          <p className={`${PANEL} text-sm font-semibold text-text-primary`} data-testid="link-note">
            That link did not come through whole, so nobody else&apos;s guesses are loaded. Ask for it again, or play and send your own.
          </p>
        )}

        {earlier.length > 0 && (
          <div className={PANEL} data-testid="earlier-players">
            <div className="text-sm font-black text-text-primary">
              {joinNames(earlier)} {earlier.length === 1 ? "has" : "have"} already played.
            </div>
            <p className="mt-1 text-sm text-text-secondary">You see their guess on each card after you lock in yours.</p>
          </div>
        )}

        {!isLegacyPack && effectiveReturnStage === "first_return" && returnSettlementLine && (
          <div className={PANEL} data-testid="return-settlement">
            <div className="text-sm font-black text-text-primary">{returnSettlementLine}</div>
          </div>
        )}

        <div className="contents lg:grid lg:grid-cols-12 lg:items-start lg:gap-6">
          <div className="contents lg:block lg:space-y-4 lg:col-span-7">
            {!isLegacyPack && packChanged && (
              <section className={PANEL} data-testid="save-error" role="alert">
                <div className="text-sm font-black text-text-primary">This daily game changed.</div>
                <p className="mt-1 text-sm text-text-secondary">{saveError || DAILY_PACK_CHANGED_COPY}</p>
                <button
                  type="button"
                  onClick={restartAfterPackChange}
                  data-testid="save-pack-changed-restart"
                  className={`${PRIMARY} mt-3`}
                >
                  Start fresh
                </button>
              </section>
            )}

            {!packChanged && saved && (
              <div className="contents lg:block lg:space-y-4" data-testid="saved-game">
                <div className={FIRST_SCREEN_STICKY_CTA_CLASS} data-testid="carry-on-sticky">
                  <p className="mb-1.5 text-center text-sm font-bold text-text-primary" data-testid="saved-game-notice">
                    {saved.here.length === 1 && saved.here[0].name.trim().toLowerCase() === "you"
                      ? isDesktop
                        ? "Your game is waiting in this browser."
                        : "Your game is waiting on this phone."
                      : isDesktop
                        ? `A game for ${joinNames(saved.here.map((p) => p.name))} is waiting in this browser.`
                        : `A game for ${joinNames(saved.here.map((p) => p.name))} is waiting on this phone.`}
                  </p>
                  <button type="button" className={PRIMARY} onClick={carryOn} data-testid="carry-on">
                    Carry on
                  </button>
                </div>
                <div className={PANEL} data-testid="start-over-panel">
                  <button type="button" className={`${QUIET} w-full`} onClick={startOver} data-testid="start-over">
                    Start over
                  </button>
                </div>
              </div>
            )}

            {!packChanged && !saved && (
              <>
                <div className={FIRST_SCREEN_STICKY_CTA_CLASS} data-testid="start-button-sticky">
                  <button
                    type="button"
                    className={PRIMARY}
                    onClick={start}
                    disabled={!isLegacyPack && nameDraft.trim().length > 0 && !isAllowedNicknameChars(nameDraft)}
                    data-testid="start-button"
                  >
                    Start
                  </button>
                </div>
                <div className={PANEL} data-testid="start-panel">
                  <div>
                    <label htmlFor="guess-name" className="block text-sm font-bold text-text-secondary">
                      {!isLegacyPack && groupCode
                        ? "Your name on this group's board (optional)"
                        : "Your name on the board (optional)"}
                    </label>
                  {names.length > 0 && (
                    <ul className="mt-2 flex flex-wrap gap-2">
                      {names.map((n) => (
                        <li key={n} className="flex items-center gap-1 rounded-full bg-surface-elevated py-1 pl-3 pr-1 text-sm font-bold text-text-primary">
                          {n}
                          <button
                            type="button"
                            aria-label={`Remove ${n}`}
                            onClick={() => setNames((all) => all.filter((x) => x !== n))}
                            className="flex h-7 w-7 items-center justify-center rounded-full text-text-secondary"
                          >
                            ✕
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    <input
                      id="guess-name"
                      data-testid="name-input"
                      value={nameDraft}
                      onChange={(e) => setNameDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") addName();
                      }}
                      maxLength={12}
                      autoComplete="given-name"
                      placeholder={names.length === 0 ? "Your first name" : "Add a second player (optional)"}
                      className="min-h-[48px] min-w-[132px] flex-1 rounded-2xl border-2 border-surface-border bg-surface-card px-3 text-base font-bold text-text-primary placeholder:text-sm placeholder:text-text-secondary"
                    />
                    {firstNameSuggestion && (
                      <button
                        type="button"
                        onClick={acceptFirstNameSuggestion}
                        data-testid="name-suggestion-chip"
                        aria-label={`Use ${firstNameSuggestion}`}
                        className="min-h-[44px] shrink-0 rounded-full border-2 border-surface-border bg-surface-elevated px-3.5 text-sm font-bold text-text-primary active:scale-95"
                      >
                        Use {firstNameSuggestion}
                      </button>
                    )}
                    <button type="button" className={QUIET} onClick={addName} disabled={!cleanDraftName(nameDraft) || (!isLegacyPack && !isAllowedNicknameChars(nameDraft)) || names.length >= MAX_HERE} data-testid="add-name-button">
                      Add
                    </button>
                  </div>
                  <p className="mt-2 text-sm text-text-primary" data-testid="name-board-notice">
                    {isLegacyPack
                      ? isDesktop
                        ? "One name to play alone. Add more to take turns."
                        : "One name to play alone. Add more to pass one phone around."
                      : `${groupCode ? "Finishing adds your score to this group's board. " : ""}${
                          boardVisibilityNotice ? `${boardVisibilityNotice} Up to 12 characters.` : "A nickname is fine."
                        } Add more names to ${isDesktop ? "take turns." : "pass one phone around."}`}
                  </p>
                  {!isLegacyPack && nameDraft.trim().length > 0 && !isAllowedNicknameChars(nameDraft) && (
                    <p className="mt-1 text-xs font-semibold text-accent-danger" data-testid="name-char-hint">
                      Letters, numbers, spaces, periods, apostrophes, and hyphens only.
                    </p>
                  )}
                </div>
              </div>
              </>
            )}
          </div>

          <div className="space-y-4 lg:col-span-5">
            <SendTodaysGame
              message={shareMessage([], 0, url)}
              shareUrl={url}
              dayPossessive={dayPossessive}
              shareText={isToday ? "Think you can beat Pure Luck today?" : `Think you can beat Pure Luck on ${dayPossessive} game?`}
              canShare={canShare}
              carriesOwnAnswers={shareCarriesOwnAnswers}
              testId="home-send-game"
              onShared={(method) => {
                recordFunnelStep("G", "invite_sent", { flushImmediately: true });
                trackGuessLinkShare({
                  guess_day: pack.id,
                  share_method: method,
                  share_surface: "home",
                  has_group: Boolean(groupCode),
                  is_legacy_pack: isLegacyPack,
                });
              }}
            />

            {!isLegacyPack && (
              <div className="space-y-3" data-testid="start-board-section">
                <button
                  type="button"
                  className={`${QUIET} w-full`}
                  aria-expanded={showStartBoard}
                  onClick={() => {
                    const opening = !showStartBoard;
                    if (opening) {
                      setPublicPage(1);
                      trackGuessBoardOpen({
                        guess_day: pack.id,
                        board_surface: "start",
                        board_trigger: "toggle",
                        has_group: Boolean(groupCode),
                        is_legacy_pack: isLegacyPack,
                      });
                    }
                    setShowStartBoard(opening);
                  }}
                  data-testid="start-board-toggle"
                >
                  {showStartBoard ? `Hide ${dayPossessive} board` : `See ${dayPossessive} board`}
                </button>
                {showStartBoard && (
                  <>
                    <PublicBoardPanel
                      pack={pack}
                      isToday={isToday}
                      board={publicBoard}
                      loading={publicBoardLoading}
                      error={publicBoardError}
                      myEntryIds={EMPTY_ENTRY_IDS}
                      primaryEntryId={null}
                      herePlayerCount={0}
                      onPageChange={(nextPage) => setPublicPage(nextPage)}
                      onRetry={() => setPublicRefreshTick((t) => t + 1)}
                      adminModeration={boardAdminModeration}
                      boardReport={boardReport}
                      boardBlock={boardBlock}
                    />
                    {adminToken && (
                      <AdminHiddenPanel
                        isToday={isToday}
                        dayLabel={dayLabel}
                        entries={hiddenEntries}
                        busyId={unhideBusyId}
                        error={moderationError}
                        onUnhide={(entryId) => void handleUnhideEntry(entryId)}
                      />
                    )}
                  </>
                )}
              </div>
            )}

            {/* Below the buttons, because it comes up after them and must not move them. */}
            {!isLegacyPack && <SinceYouPlayed />}
          </div>
        </div>

        <ol className="space-y-1.5 lg:grid lg:grid-cols-3 lg:gap-4 lg:space-y-0" data-testid="steps">
          {pack.steps.map((info, i) => (
            <li key={info.name} className="flex items-start gap-3 rounded-2xl border-2 border-surface-border bg-surface-card px-3 py-2 lg:p-4">
              <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-text-primary text-sm font-black text-white">{i + 1}</span>
              <span className="min-w-0 flex-1">
                <span className="block text-sm font-black text-text-primary">{info.name}</span>
                <span className="block text-sm text-text-secondary">{info.how}</span>
              </span>
            </li>
          ))}
        </ol>

        <ul className="space-y-2 text-sm text-text-primary lg:grid lg:grid-cols-3 lg:gap-4 lg:space-y-0" data-testid="home-notes">
          <li className="flex gap-2 lg:rounded-2xl lg:border-2 lg:border-surface-border lg:bg-surface-card lg:p-4">
            <span aria-hidden="true">🎯</span>
            <span>
              A right tap is worth {TWO_WAY_POINTS} when there are two to choose from and {FOUR_WAY_POINTS} when there are four. A slider is worth{" "}
              {FULL_POINTS} for dead on, and less the further off you are.
            </span>
          </li>
          <li className="flex items-start gap-2.5 lg:rounded-2xl lg:border-2 lg:border-surface-border lg:bg-surface-card lg:p-4">
            <PureLuckFace pose="idle" size={40} />
            <span>Pure Luck plays too. It picks at random on every card. Beat it.</span>
          </li>
          <li className="flex gap-2 lg:rounded-2xl lg:border-2 lg:border-surface-border lg:bg-surface-card lg:p-4">
            <span aria-hidden="true">🔗</span>
            <span>
              {names.length > 0
                ? "After any step you can send a link. Whoever opens it plays the same cards against you."
                : isLegacyPack
                  ? "Add your name above, then send a link so whoever opens it plays the same cards against you."
                  : "After you finish you can send a link. Whoever opens it plays the same cards against you."}
            </span>
          </li>
        </ul>
        <p className="pb-6 text-center text-sm text-text-secondary">Numbers as of {pack.asOf}.</p>
      </div>
    </div>
  );
}
