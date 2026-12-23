"use client";

import { useState, useEffect } from "react";
import Link from "next/link";
import {
  buildMarketShareSentence,
  buildOutgoingShareUrl,
  formatOpenShareProbability,
} from "@/lib/share";
import { tournamentEventKey, eventPath } from "@/lib/eventKey";
import { isTournamentDecided } from "@/lib/tournamentLive";
import { formatTournamentTimingLabel } from "@/lib/gameTimeLabel";
import { toAcronymSafeKeepingCase } from "@/lib/titleCase";
import { resolveDiscoverAuxiliaryVisual } from "@/lib/discover/discoverEntityVisual";
import type { FeedTournamentData } from "@/lib/types";
import { AnimatedProbability, DismissBtn, ActionBar, MovementBadge, dismissCornerBadge } from "./shared";
import { HERO_CHIP_ON_DARK } from "./constants";

interface TournamentCardProps {
  data: FeedTournamentData;
  liked: boolean;
  setLiked: (v: boolean) => void;
  onDismiss?: () => void;
  onDetailClick?: () => void;
  onShare?: () => void;
}

export function TournamentCard({ data, liked, setLiked, onDismiss, onDetailClick, onShare }: TournamentCardProps) {
  // UX-P050: the feed derives this name by title-casing a snake_case tournament
  // key, which lowercases every acronym on the way — three of the eight cards on
  // the default landing page read "Golfers To Win A Pga Tour Major …". The
  // acronym-safe caser already existed (`lib/titleCase.ts`, PGA and LPGA already
  // in its allowlist) and no feed card had ever called it; the sixth instance of
  // the #1620 shape on this lane. It repairs the CASE only — the lost apostrophe
  // and duplicated suffix in "Aig Women S Open Womens" are damage baked into the
  // key upstream, and guessing them back client-side is not a display fix.
  // #8286: the name now arrives human-cased from the DataGolf schedule, and
  // re-casing every word broke 31 of 97 served names ("Fedex Open De France",
  // "Rbc Canadian Open"). The caser keeps every character it is given and
  // only shouts a known acronym, so the UX-P050 "Pga" still reads "PGA".
  const title = toAcronymSafeKeepingCase(data.name) || data.name;
  const leader = data.golfers?.[0];
  const [imgErrored, setImgErrored] = useState(false);
  const rawRecord = data as unknown as Record<string, unknown>;
  const rawImg = typeof rawRecord.image_url === "string" ? rawRecord.image_url : null;
  useEffect(() => {
    setImgErrored(false);
  }, [rawImg]);
  const visual = resolveDiscoverAuxiliaryVisual(
    rawRecord,
    leader?.name || title,
    "person",
  );
  const effectiveImageUrl = imgErrored ? null : visual.imageUrl;
  const leaderProbability = formatOpenShareProbability(leader?.probability);
  // L2-159 / #235 Item 4: just-settled marquee tournament (T+36h WHAT-HIT window)
  // leads result-first — the leader is the CHAMPION, live movement is suppressed,
  // settled-means-settled grammar ("cards show results").
  // #14704: a tournament the server has named a champion for is decided too, and
  // its result is that champion, not whoever the last prices put first.
  const whatHit = isTournamentDecided(data);
  const winnerName = data.champion || leader?.name || null;
  const shareText = buildMarketShareSentence({
    name: title,
    leaderName: leader?.name ?? null,
    percent: leaderProbability,
    resolved: whatHit,
    winner: whatHit ? winnerName : null,
  });
  // L2-65: route into the event concept page (/event/[key]) — the richer surface
  // (race chart + leaderboard + matchups) — falling back to the sport page.
  const eventKey = tournamentEventKey(data);
  const href = eventKey ? eventPath(eventKey) : "/sport/golf";
  // UX-P049: this card carried no date in any branch, so a tournament three days
  // out and one that teed off two days ago read identically on the default
  // landing page. Suppressed ("") for a timestamp too stale to be a start date —
  // see the module for why that window exists. A settled marquee already leads
  // with its champion, so it does not also need a start date.
  //
  // UX-P050: and when there is no honest START date, the card falls back to when
  // the question is DECIDED. Three of the eight cards on the landing page said
  // nothing at all, two of them season-long markets resolving in Dec 2026 and
  // Jul 2030 — `resolution_date` was on the wire on 8 of 8 and read in no branch.
  //
  // UX-P267 (#2549): and `start_date` was on the wire too, unread, while this
  // card printed "Started Mon, Aug 31" over a payload that said
  // `start_date: 2026-09-03` and `schedule_status: "upcoming"`. The schedule now
  // leads; `commence_time` and its trust windows stay exactly as they were, for
  // the cards that have no schedule. See the module for the expired premise.
  const whenLabel = whatHit
    ? ""
    : formatTournamentTimingLabel(
        data.start_date,
        data.commence_time,
        data.resolution_date,
      );
  return (
    <div className="relative rounded-2xl overflow-hidden border border-surface-border bg-surface-card shadow-lg hover:shadow-xl transition-shadow">
      <DismissBtn onDismiss={onDismiss} />
      <div className="relative h-44 flex flex-col items-center justify-center overflow-hidden" style={{ background: "linear-gradient(135deg, #14532d, #166534)" }}>
        {effectiveImageUrl && (
          <img
            src={effectiveImageUrl}
            alt=""
            aria-hidden="true"
            loading="lazy"
            decoding="async"
            onError={() => setImgErrored(true)}
            className="absolute right-2 bottom-0 h-36 w-36 object-contain object-bottom opacity-90 pointer-events-none select-none drop-shadow-lg"
            data-testid="tournament-hero-image"
          />
        )}
        {/* #8436 — the on-dark skin: `bg-lime-600/15 text-lime-700` was the white-card
            golf chip, and on this hero it read as dark lime on dark green. */}
        <div className={`absolute top-3 left-3 ${HERO_CHIP_ON_DARK} text-[10px] font-bold uppercase tracking-wider px-2.5 py-1 rounded-full`}>⛳ Golf</div>
        {/* #3777: this pill and `DismissBtn` both claimed `top-3 right-3`, and
            the button wins on `z-10`. Same 48px line as `TrendBadge`. */}
        {whatHit && (
          <div className={`absolute top-3 ${dismissCornerBadge(onDismiss)} bg-white/20 text-white text-[10px] font-bold uppercase tracking-wider px-2.5 py-1 rounded-full`}>🏁 Final</div>
        )}
        {(leader || (whatHit && winnerName)) && (
          <>
            {whatHit || !leader ? (
              <>
                <div className="text-white text-2xl font-black tracking-tight drop-shadow-lg text-center px-4">{winnerName}</div>
                <div className="mt-1.5 bg-white/20 text-white text-[11px] font-bold uppercase tracking-wider px-3 py-1 rounded-full">Champion · Won</div>
              </>
            ) : (
              <>
                <AnimatedProbability value={leader.rendered_percent ?? Math.round((leader.probability ?? 0) * 100)} probability={leader.probability} className="text-5xl font-black text-white tabular-nums drop-shadow-lg" />
                <div className="text-white/70 text-sm mt-1">{leader.name}</div>
                {/* #7226 — this badge's own accessible label is "Up N points in
                    the last 24h", so it may only render when the server says
                    the move IS a dated 24h move. `movement_24h` is two
                    different measurements in one field (a 23-25h snapshot
                    subtraction, or the per-write `probability_change_24h`
                    fallback); `movement_is_dated` is which one arrived.

                    `=== true` is the gate, not truthiness: a payload built
                    before the producer shipped carries no key at all, and an
                    old base cannot be asked what it measured. Absent refuses,
                    exactly as the server's `reason` gate refuses, so the two
                    surfaces on this card can no longer disagree. Expect the
                    badge to go quiet for up to one precompute cadence after a
                    deploy — that is the fix failing closed, not a regression.

                    Selection and ranking still read `movement_24h` untouched
                    (#7179): this narrows what the card may SAY, never which
                    tournaments a reader is shown. */}
                {leader.movement_is_dated === true && (
                  <MovementBadge m={leader.movement_24h} onDark unit="points" />
                )}
              </>
            )}
          </>
        )}
      </div>
      <div className="p-4">
        <Link href={href} onClick={onDetailClick} className="block group">
          <h3 className="font-bold text-lg leading-tight mb-1 group-hover:text-accent-brand transition-colors">{title}</h3>
        </Link>
        {data.venue && <p className="text-sm text-text-secondary">{data.venue}</p>}
        {whenLabel && <p className="text-xs text-text-muted mt-0.5">{whenLabel}</p>}
        <ActionBar
          liked={liked}
          setLiked={setLiked}
          shareUrl={buildOutgoingShareUrl({ path: href, surface: "card", contentType: "grid", itemId: title })}
          shareTitle={title}
          shareText={shareText}
          contentType="grid"
          // Deliberately the RAW name: `itemId` is the analytics identity for this
          // card, and re-casing it would silently split every existing GA4 series
          // on these tournaments in two. Display is repaired; identity is not.
          itemId={data.name}
          onShare={onShare}
        />
      </div>
    </div>
  );
}
