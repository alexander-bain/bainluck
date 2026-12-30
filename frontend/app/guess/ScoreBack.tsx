"use client";

// Two five-card scores side by side (#15273). A friend sends theirs back from the end of their first
// five cards, and whoever opens it sees both, from the game kept in their own browser.

import { useEffect, useState } from "react";

import { trackGuessLinkShare } from "@/lib/guess/analytics";
import { compareScores, fiveCardScore, scoreBackText, scoreBackUrl } from "@/lib/guess/scoreBack";
import { loadGame } from "@/lib/guess/storage";
import type { GamePack, PlayerEntry } from "@/lib/guess/types";
import { recordFunnelStep } from "@/lib/funnelCount";

import { AskAFriend } from "./OneQuestion";

export function SendScoreBack({ pack, player, label }: { pack: GamePack; player: PlayerEntry; label: string }) {
  const score = fiveCardScore(pack, player);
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

/** This browser's own player on that day's cards. Several people on one phone have no single score. */
function soloPlayer(pack: GamePack): PlayerEntry | undefined {
  const saved = loadGame(pack);
  return saved?.here.length === 1 ? saved.here[0] : undefined;
}

export function TwoScores({
  pack,
  theirs,
  isToday,
}: {
  pack: GamePack;
  theirs: number;
  isToday: boolean;
}) {
  const [player, setPlayer] = useState(() => soloPlayer(pack));
  const mine = fiveCardScore(pack, player);
  // Someone still on their first five finishes them under this, in the same page.
  useEffect(() => {
    if (mine !== null) return;
    const timer = setInterval(() => setPlayer(soloPlayer(pack)), LOOK_AGAIN_MS);
    return () => clearInterval(timer);
  }, [mine, pack]);
  return (
    <section
      className="mx-auto mb-4 max-w-md rounded-3xl border-2 border-surface-border bg-surface-card p-4 text-center"
      data-testid="two-scores"
    >
      {mine === null || !player ? (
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
            <SendScoreBack pack={pack} player={player} label="Send them your score" />
          </div>
        </>
      )}
    </section>
  );
}
