"use client";

// Two five-card scores side by side (#15273). A friend sends theirs back from the end of their first
// five cards, and whoever opens it sees both, from the game kept in their own browser.

import { useEffect, useState } from "react";

import { trackGuessLinkShare } from "@/lib/guess/analytics";
import { compareScores, fiveCardScore, scoreBackText, scoreBackUrl } from "@/lib/guess/scoreBack";
import { GUESS_STORAGE_CHANGED_EVENT, loadGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";
import { recordFunnelStep } from "@/lib/funnelCount";

import { AskAFriend } from "./OneQuestion";

export function SendScoreBack({ pack, score, label }: { pack: GamePack; score: number | null; label: string }) {
  if (score === null) return null;
  return (
    <AskAFriend
      label={label}
      text={scoreBackText(score, pack.perRound)}
      url={scoreBackUrl(pack, score)}
      onSent={(method) => {
        recordFunnelStep("G", "invite_sent", { flushImmediately: true });
        trackGuessLinkShare({
          guess_day: pack.id,
          share_method: method,
          share_surface: "one_question",
          has_group: false,
          is_legacy_pack: false,
        });
      }}
    />
  );
}

const LOOK_AGAIN_MS = 1_500;

/**
 * This browser's own score on that day's first five, as its saved game stands now. Null for several
 * people on one phone, who have no single score, and for a game played on other cards than these.
 */
function ownScore(pack: GamePack, packVersion: string | null): number | null {
  const saved = loadGame(pack);
  if (!saved || saved.here.length !== 1 || saved.packChanged) return null;
  if (saved.packVersion && packVersion && saved.packVersion !== packVersion) return null;
  return fiveCardScore(pack, saved.here[0]);
}

export function TwoScores({
  pack,
  packVersion,
  theirs,
  isToday,
}: {
  pack: GamePack;
  packVersion: string | null;
  theirs: number;
  isToday: boolean;
}) {
  const [mine, setMine] = useState(() => ownScore(pack, packVersion));
  // The game goes on under this, in the same page: they can finish the five, or start over. A save
  // that this browser refused says nothing, so it is also looked at again now and then.
  useEffect(() => {
    const look = () => setMine(ownScore(pack, packVersion));
    look();
    window.addEventListener(GUESS_STORAGE_CHANGED_EVENT, look);
    const timer = setInterval(look, LOOK_AGAIN_MS);
    return () => {
      window.removeEventListener(GUESS_STORAGE_CHANGED_EVENT, look);
      clearInterval(timer);
    };
  }, [pack, packVersion]);
  return (
    <section
      className="mx-auto mb-4 max-w-md rounded-3xl border-2 border-surface-border bg-surface-card p-4 text-center"
      data-testid="two-scores"
    >
      {mine === null ? (
        <>
          <p className="text-lg font-black text-text-primary">
            Your friend got {theirs} of {pack.perRound}.
          </p>
          <p className="mt-1 text-sm text-text-primary">Play the first {pack.perRound} cards to see who wins.</p>
        </>
      ) : (
        <>
          <p className="text-2xl font-black text-text-primary" role="status">
            You {mine}, your friend {theirs}
          </p>
          <p className="mt-1 text-sm text-text-primary">
            {compareScores(mine, theirs)}{" "}
            {isToday ? "New cards tomorrow. That's the rematch." : "Today's cards are the rematch."}
          </p>
          <div className="mt-2">
            {/* Another score is another message, so "Sent" never stands beside one that wasn't. */}
            <SendScoreBack key={mine} pack={pack} score={mine} label="Send them your score" />
          </div>
        </>
      )}
    </section>
  );
}
